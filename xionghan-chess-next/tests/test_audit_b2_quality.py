"""2.4.0 B2 质量债回归（Q-11 ～ Q-14）与 webapp 联机客户端运行时探针。"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from _node_guard import require_node

from xionghan_chess import __version__

ROOT = Path(__file__).resolve().parents[1]


def test_sync_version_check_passes_and_covers_all_surfaces() -> None:
    completed = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "sync_version.py"), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert __version__ == "2.4.0"

    index = (ROOT / "web/index.html").read_text(encoding="utf-8")
    assert set(re.findall(r"\?v=([\"'])", index)) == set()
    versions = set(re.findall(r"\?v=([^\"']+)", index))
    assert versions == {__version__}, versions
    assert f"大厅 · v{__version__}" in (ROOT / "android/Resources/assets/offline/welcome.html").read_text(encoding="utf-8")
    assert f"const CACHE = 'xh-web-{__version__}'" in (ROOT / "webapp/sw.js").read_text(encoding="utf-8")
    assert f"filevers=({__version__.replace('.', ', ')}, 0)" in (ROOT / "packaging/version_info.txt").read_text(encoding="utf-8")


def test_dead_helpers_removed_and_benchmark_hotspot_split() -> None:
    daily = (ROOT / "src/xionghan_chess/core/daily.py").read_text(encoding="utf-8")
    assets = (ROOT / "src/xionghan_chess/desktop/ui/piece_assets.py").read_text(encoding="utf-8")
    assert "def yesterday_of(" not in daily
    assert "def disk_radius(" not in assets
    assert "def cached_count(" not in assets

    tree = ast.parse((ROOT / "src/xionghan_chess/core/benchmark.py").read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert "benchmark_match" in functions
    assert {"_play_benchmark_game", "_summarize_benchmark"} <= functions.keys()
    match_fn = functions["benchmark_match"]
    lines = match_fn.end_lineno - match_fn.lineno + 1
    branches = sum(isinstance(node, (ast.If, ast.For, ast.While, ast.Try)) for node in ast.walk(match_fn))
    # 审计 Q-11 基线：295 行 / 47 个控制流节点；拆分后应显著下降，防止再长回去。
    assert lines < 120, f"benchmark_match 又长回去了：{lines} 行"
    assert branches < 12, f"benchmark_match 控制流节点过多：{branches}"


def test_docs_drift_items_are_closed() -> None:
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "v1.5.0" not in requirements
    assert "__init__.py" in requirements

    known = (ROOT / "docs/KNOWN_ISSUES.md").read_text(encoding="utf-8")
    assert "已闭环" not in known
    assert "## 6." not in known
    assert (ROOT / "docs/archive/KNOWN_ISSUES_CLOSED_2026-12-20.md").is_file()

    dist = ROOT / "webapp/dist/index.html"
    if dist.is_file():
        readme = (ROOT / "webapp/README.md").read_text(encoding="utf-8")
        assert f"{dist.stat().st_size:,} 字节" in readme
        assert "约 267 KB" not in readme


def test_webapp_net_client_sends_seat_token_without_color(tmp_path: Path) -> None:
    require_node()
    shutil.copy2(ROOT / "webapp/js/net.js", tmp_path / "net.js")
    (tmp_path / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    probe = tmp_path / "probe.mjs"
    probe.write_text(
        """
globalThis.location = { search: '' };
const calls = [];
globalThis.fetch = async (url, init) => {
  calls.push({ url, method: init.method, headers: init.headers, body: init.body });
  return { ok: true, status: 200, json: async () => ({ ok: true }) };
};
const net = await import('./net.js');
await net.createRoom('traditional');
await net.fetchState('ABCD', 3, 'tok-red');
await net.sendMove('ABCD', 'tok-red', { source: { row: 0, col: 0 }, target: { row: 1, col: 0 } });
await net.sendResign('ABCD', 'tok-red');
console.log(JSON.stringify(calls));
""",
        encoding="utf-8",
    )
    completed = subprocess.run(
        ["node", str(probe)], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert completed.returncode == 0, completed.stderr
    calls = json.loads(completed.stdout)
    assert calls[0]["url"] == "/api/room" and calls[0]["method"] == "POST"
    assert json.loads(calls[0]["body"]) == {"profileId": "traditional"}
    assert calls[1]["url"] == "/api/state?code=ABCD&since=3"
    assert calls[1]["headers"]["x-seat-token"] == "tok-red"
    move_body = json.loads(calls[2]["body"])
    assert calls[2]["headers"]["x-seat-token"] == "tok-red"
    assert "color" not in move_body
    assert move_body["move"]["from"] == {"row": 0, "col": 0}
    assert json.loads(calls[3]["body"]) == {"code": "ABCD"}
    assert calls[3]["headers"]["x-seat-token"] == "tok-red"
