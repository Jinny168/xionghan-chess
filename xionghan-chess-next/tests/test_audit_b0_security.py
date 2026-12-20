"""2.4.0 安全审计 B0 回归测试。

覆盖：
- 旧 Web 的 DOM 输出编码（Node 探针真实执行 renderAnalysis + esc）；
- 旧 Web 不再把账号令牌写进 localStorage，服务端同时支持 HttpOnly Cookie；
- 房间重开（RESTART / RESTART_RESPONSE）严格校验 options，坏值不改变房间状态；
- online/server.mjs 真实进程集成测试：座位 token、越权走子/认输、房码/房间上限、等待者清理、CORS。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest
from _node_guard import require_node
from fastapi.testclient import TestClient

from xionghan_chess.core.profiles import RULE_VERSION, validate_rule_options
from xionghan_chess.service import app as service_app
from xionghan_chess.service.accounts import AccountStore

ROOT = Path(__file__).resolve().parents[1]

# ── 旧 Web DOM 输出编码与令牌 ────────────────────────────────────────────────


def test_legacy_web_escapes_untrusted_html_and_has_no_token_storage() -> None:
    source = (ROOT / "web/js/app.js").read_text(encoding="utf-8")
    assert "authToken" not in source
    assert not re.search(r"localStorage\.(?:getItem|setItem)\(\s*['\"]xh-auth-token", source)
    assert "Authorization" not in source
    assert "credentials:'same-origin'" in source
    # 所有来自棋谱/云端/题库的插值点都必须经过 esc()。
    for pattern in (
        r"function esc\(value\)",
        r"<li data-index=\"\$\{i\}\">\$\{esc\(h\.notation\)\}</li>",
        r"<span>\$\{esc\(item\.ply\)\}\. \$\{esc\(item\.notation\)\}</span>",
        r"\$\{esc\(game\.title\)\}",
        r"<h3>\$\{esc\(app\.selectedPuzzle\.title\)\}</h3>",
        r"data-puzzle-id=\"\$\{esc\(item\.id\)\}\"",
    ):
        assert re.search(pattern, source), f"旧 Web 缺少安全输出模式: {pattern}"
    assert "renderHandicap" in source


def _run_web_dom_probe(tmp_path: Path) -> str:
    require_node()
    probe = r"""
import { readFileSync } from 'node:fs';
const root = process.argv[2];
const src = readFileSync(`${root}/web/js/app.js`, 'utf8');
function extract(name) {
  const start = src.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`missing ${name}`);
  const brace = src.indexOf('{', start);
  let depth = 0;
  for (let i = brace; i < src.length; i += 1) {
    if (src[i] === '{') depth += 1;
    else if (src[i] === '}') {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`unbalanced ${name}`);
}
const nodes = {
  '#analysisLoading': { hidden: false },
  '#analysisContent': { hidden: true },
  '#analysisMoveList': { innerHTML: '' },
  '#analysisCapped': { hidden: true, textContent: '' },
};
const $ = (selector) => nodes[selector] ?? null;
const t = (key) => ({ best: 'Best', good: 'Good', inaccuracy: 'Inaccuracy', mistake: 'Mistake', blunder: 'Blunder' }[key.split('.')[1]] || key);
const app = { state: { history: [1] }, lastAnalysisResult: null };
const esc = new Function(`${extract('esc')}; return esc;`)();
const renderAnalysis = new Function('$', 't', 'app', `${extract('renderAnalysis')}\nreturn renderAnalysis;`)($, t, app);
renderAnalysis({
  analyzedPlies: 1,
  moves: [{
    ply: 1,
    notation: '<img src=x onerror=alert(1)>',
    quality: 'best" onclick="alert(1)',
  }],
});
const html = nodes['#analysisMoveList'].innerHTML;
console.log(JSON.stringify({
  esc: esc(`<&>"'`),
  html,
}));
"""
    probe_path = tmp_path / "web_dom_probe.mjs"
    probe_path.write_text(probe, encoding="utf-8")
    completed = subprocess.run(
        ["node", str(probe_path), str(ROOT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def test_legacy_web_render_analysis_neutralizes_malicious_notation(tmp_path: Path) -> None:
    data = json.loads(_run_web_dom_probe(tmp_path))
    assert data["esc"] == "&lt;&amp;&gt;&quot;&#39;"
    html = data["html"]
    assert "<img" not in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html
    assert "onclick=\"alert(1)\"" not in html
    assert "quality-inaccuracy" in html


def test_http_only_cookie_session_works_for_legacy_web_without_local_storage_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service_app, "accounts", AccountStore(tmp_path / "cookie.db"))
    username = f"web_{uuid.uuid4().hex[:8]}"
    with TestClient(service_app.app) as client:
        registered = client.post(
            "/api/auth/register",
            json={"username": username, "password": "password123", "displayName": "旧网页"},
        )
        assert registered.status_code == 200
        cookie = registered.headers.get("set-cookie", "")
        assert "xh_session=" in cookie
        assert "httponly" in cookie.lower()
        assert "samesite=lax" in cookie.lower()
        # TestClient 已保存 Cookie；不手工加 Authorization 也能访问 /api/me。
        assert client.get("/api/me").json()["account"]["username"] == username
        # Bearer 仍对桌面端/脚本兼容。
        token = registered.json()["token"]
        assert client.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        # 退出登录后 Cookie 被清、会话失效。
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/me").status_code == 401


# ── 房间重开 options 严格校验 ────────────────────────────────────────────────


def test_validate_rule_options_rejects_bad_types_and_unknown_keys() -> None:
    assert validate_rule_options({}) == {}
    assert validate_rule_options(None) == {}
    assert validate_rule_options({"pawn_promotion": False, "no_progress_draw_plies": 60}) == {
        "pawn_promotion": False,
        "no_progress_draw_plies": 60,
    }
    with pytest.raises(ValueError, match="规则开关必须是对象"):
        validate_rule_options([])
    with pytest.raises(ValueError, match="未知规则开关"):
        validate_rule_options({"made_up_rule": True})
    with pytest.raises(ValueError, match="需要布尔值"):
        validate_rule_options({"pawn_promotion": "false"})
    with pytest.raises(ValueError, match="需要整数"):
        validate_rule_options({"no_progress_draw_plies": "oops"})
    with pytest.raises(ValueError, match="超出合理范围"):
        validate_rule_options({"no_progress_draw_plies": 5})


def _room_payload(profile: str = "traditional", mode: str = "local") -> dict:
    return {
        "ruleVersion": RULE_VERSION,
        "profileId": profile,
        "mode": mode,
        "playerName": "红方",
        "playerColor": "red",
    }


def test_local_room_restart_with_bad_options_keeps_room_unchanged() -> None:
    with TestClient(service_app.app) as client:
        created = client.post("/api/rooms", json=_room_payload()).json()
        room_id, token = created["roomId"], created["token"]
        with client.websocket_connect(f"/ws/{room_id}") as socket:
            socket.send_json({"type": "auth", "token": token})
            snapshot = socket.receive_json()["payload"]
            before = snapshot["game"]
            revision = snapshot["revision"]
            socket.send_json(
                {
                    "type": "restart",
                    "roomId": room_id,
                    "revision": revision,
                    "protocolVersion": 1,
                    "payload": {"options": {"pawn_promotion": "false"}},
                }
            )
            error = socket.receive_json()
            assert error["type"] == "error"
            assert "需要布尔值" in error["payload"]["message"]
            assert error["payload"]["state"]["revision"] == revision
            assert error["payload"]["state"]["game"]["pieces"] == before["pieces"]
            # 房间仍可正常继续（未替换成坏 Game）。
            assert client.get(f"/api/rooms/{room_id}", headers={"X-Room-Token": token}).status_code == 200


def test_online_restart_response_bad_options_does_not_consume_pending() -> None:
    with TestClient(service_app.app) as client:
        red = client.post("/api/rooms", json=_room_payload(mode="online")).json()
        room_id = red["roomId"]
        black = client.post(f"/api/rooms/{room_id}/join", json={"playerName": "黑方", "ruleVersion": RULE_VERSION}).json()
        with client.websocket_connect(f"/ws/{room_id}") as red_socket:
            red_socket.send_json({"type": "auth", "token": red["token"]})
            red_socket.receive_json()
            with client.websocket_connect(f"/ws/{room_id}") as black_socket:
                black_socket.send_json({"type": "auth", "token": black["token"]})
                black_state = black_socket.receive_json()["payload"]
                red_socket.receive_json()
                red_socket.send_json(
                    {
                        "type": "restart_request",
                        "revision": black_state["revision"],
                        "protocolVersion": 1,
                        "payload": {},
                    }
                )
                requested = red_socket.receive_json()["payload"]
                black_requested = black_socket.receive_json()["payload"]
                assert requested["game"]["pendingRestartOffer"] == "red"
                black_socket.send_json(
                    {
                        "type": "restart_response",
                        "revision": black_requested["revision"],
                        "protocolVersion": 1,
                        "payload": {
                            "accept": True,
                            "options": {"no_progress_draw_plies": "oops"},
                        },
                    }
                )
                error = black_socket.receive_json()
                assert error["type"] == "error"
                assert "需要整数" in error["payload"]["message"]
                state = error["payload"]["state"]
                assert state["revision"] == black_requested["revision"]
                # pending 未被消费，房间不会卡在半更新状态；可以重新合法应答。
                assert state["game"]["pendingRestartOffer"] == "red"
                black_socket.send_json(
                    {
                        "type": "restart_response",
                        "revision": state["revision"],
                        "protocolVersion": 1,
                        "payload": {"accept": True},
                    }
                )
                restarted = black_socket.receive_json()["payload"]
                assert restarted["game"]["pendingRestartOffer"] is None
                assert restarted["game"]["history"] == []


# ── online/server.mjs 真实进程集成测试 ───────────────────────────────────────


def _http(base: str, method: str, path: str, body: object | None = None, headers: dict | None = None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={"content-type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            raw = response.read()
            return response.status, dict(response.headers), json.loads(raw or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, dict(exc.headers), json.loads(raw or b"{}")


@pytest.fixture()
def online_server(tmp_path: Path):
    require_node()
    online_dir = tmp_path / "online"
    online_dir.mkdir()
    shutil.copy2(ROOT / "online" / "server.mjs", online_dir / "server.mjs")
    shutil.copy2(ROOT / "online" / "package.json", online_dir / "package.json")
    shutil.copytree(ROOT / "webapp" / "js" / "core", online_dir / "core")
    public = online_dir / "public"
    public.mkdir()
    (public / "index.html").write_text("<!doctype html><html><head></head><body>ok</body></html>", encoding="utf-8")
    env = os.environ.copy()
    env.update(
        {
            "PORT": "0",
            "HOST": "127.0.0.1",
            "ONLINE_MAX_ROOMS": "3",
            "ONLINE_CREATE_LIMIT_PER_MINUTE": "20",
            "ONLINE_POLL_TIMEOUT_MS": "120",
            "ONLINE_ALLOWED_ORIGINS": "http://allowed.test",
        }
    )
    proc = subprocess.Popen(
        ["node", str(online_dir / "server.mjs")],
        cwd=online_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        line = proc.stdout.readline() if proc.stdout else ""
        match = re.search(r"listening on [^:]+:(\d+)", line)
        assert match, f"online server did not start: {line!r} stderr={proc.stderr.read() if proc.stderr else ''}"
        yield f"http://127.0.0.1:{match.group(1)}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()


def test_online_server_requires_seat_token_for_state_move_and_resign(online_server: str) -> None:
    base = online_server
    status, _, red = _http(base, "POST", "/api/room", {"profileId": "traditional"})
    assert status == 200
    assert red["color"] == "red"
    assert red["seatToken"]
    assert len(red["code"]) == 4
    code, red_token = red["code"], red["seatToken"]

    status, _, black = _http(base, "POST", "/api/join", {"code": code})
    assert status == 200 and black["color"] == "black"
    black_token = black["seatToken"]
    assert black_token != red_token

    # 房间满员
    status, _, full = _http(base, "POST", "/api/join", {"code": code})
    assert status == 409 and full["error"] == "room-full"

    # 没有 token / 错误 token 都拿不到状态
    assert _http(base, "GET", f"/api/state?code={code}&since=-1")[0] == 401
    assert _http(base, "GET", f"/api/state?code={code}&since=-1", headers={"x-seat-token": "wrong"})[0] == 401
    status, _, state = _http(base, "GET", f"/api/state?code={code}&since=-1", headers={"x-seat-token": red_token})
    assert status == 200 and state["ply"] == 0

    # 不带 token / 用黑方 token 在红方回合走子：必须被拒，且不能信任 body.color
    status, _, body = _http(base, "POST", "/api/move", {"code": code, "color": "red", "move": {"from": {"row": 0, "col": 0}, "to": {"row": 1, "col": 0}}})
    assert status == 401 and body["error"] == "unauthorized"
    status, _, body = _http(
        base,
        "POST",
        "/api/move",
        {"code": code, "color": "red", "move": {"from": {"row": 0, "col": 0}, "to": {"row": 1, "col": 0}}},
        headers={"x-seat-token": black_token},
    )
    assert status == 409 and body["error"] == "not-your-turn"

    # 黑方认输只能代表黑方：winner 必须是 red；请求体里的 color 被忽略
    status, _, after = _http(
        base,
        "POST",
        "/api/resign",
        {"code": code, "color": "red"},
        headers={"x-seat-token": black_token},
    )
    assert status == 200 and after["finished"] is True and after["winner"] == "red"
    assert _http(base, "POST", "/api/resign", {"code": code, "color": "black"}, headers={"x-seat-token": red_token})[0] == 200


def test_online_server_limits_rooms_cleans_waiters_and_restricts_cors(online_server: str) -> None:
    base = online_server
    created = []
    for _ in range(3):
        status, _, room = _http(base, "POST", "/api/room", {"profileId": "traditional"})
        assert status == 200
        created.append(room)
    status, _, body = _http(base, "POST", "/api/room", {"profileId": "traditional"})
    assert status == 503 and body["error"] == "server-busy"

    room = created[0]
    _, _, joined = _http(base, "POST", "/api/join", {"code": room["code"]})
    token = room["seatToken"]
    # 长轮询等待超时后，等待者必须自己从队列移除（health 暴露 waiters 数量）。
    status, _, state = _http(base, "GET", f"/api/state?code={room['code']}&since=0", headers={"x-seat-token": token})
    assert status == 200 and state["ply"] == 0
    deadline = time.time() + 2
    while time.time() < deadline:
        _, _, health = _http(base, "GET", "/api/health")
        if health.get("waiters") == 0:
            break
        time.sleep(0.03)
    assert health.get("waiters") == 0

    # CORS：只放行白名单 Origin；非法 Origin 的预检直接 403。
    status, _, _ = _http(base, "OPTIONS", "/api/room", headers={"origin": "http://evil.test"})
    assert status == 403
    status, headers, _ = _http(base, "OPTIONS", "/api/room", headers={"origin": "http://allowed.test"})
    assert status == 204
    assert headers.get("access-control-allow-origin") == "http://allowed.test"
    assert "x-seat-token" in headers.get("access-control-allow-headers", "")

    # 非法 JSON 不再静默当成 {} 成功建/操作，而是 400。
    request = urllib.request.Request(
        base + "/api/room",
        data=b"{not-json",
        method="POST",
        headers={"content-type": "application/json"},
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(request, timeout=5)
    assert exc.value.code == 400
    assert json.loads(exc.value.read())["error"] == "invalid-json"
