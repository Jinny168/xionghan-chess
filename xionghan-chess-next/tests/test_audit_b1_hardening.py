"""2.4.0 B1 边界与可靠性加固回归（Q-04 ～ Q-10）。"""

from __future__ import annotations

import copy
import json
import shutil
import uuid
import xml.etree.ElementTree as ET
from dataclasses import asdict
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from xionghan_chess.core import puzzles as puzzles_module
from xionghan_chess.core.game import Game
from xionghan_chess.core.model import UnsupportedSaveError
from xionghan_chess.core.preferences import PreferenceError, sanitize_preferences
from xionghan_chess.core.profiles import RULE_VERSION
from xionghan_chess.core.puzzles import clear_puzzle_cache, load_puzzles, puzzle_by_id
from xionghan_chess.core.storage import game_document, game_from_document
from xionghan_chess.desktop import config as desktop_config
from xionghan_chess.desktop import puzzle_store
from xionghan_chess.desktop import storage as desktop_storage
from xionghan_chess.desktop.atomic import atomic_write_text, backup_path
from xionghan_chess.service import app as service_app
from xionghan_chess.service.accounts import AccountError, AccountStore
from xionghan_chess.service.ratelimit import (
    ENV_VAR_PUZZLE,
    PUZZLE_LIMITER,
    configured_puzzle_limit,
)

ROOT = Path(__file__).resolve().parents[1]


# ── Q-04 存档结构完整性 ─────────────────────────────────────────────────────


def _valid_document() -> dict:
    game = Game("traditional")
    game.move(game.rules.legal_moves(game.state)[0])
    return game_document(game)


def test_document_rejects_missing_king_and_overlapping_pieces() -> None:
    doc = _valid_document()
    no_king = copy.deepcopy(doc)
    no_king["state"]["pieces"] = [p for p in no_king["state"]["pieces"] if p["type"] != "king" or p["color"] != "red"]
    with pytest.raises(UnsupportedSaveError, match="恰好包含一枚红方王"):
        game_from_document(no_king)

    overlap = copy.deepcopy(doc)
    kings = [p for p in overlap["state"]["pieces"] if p["type"] == "king"]
    kings[1]["row"], kings[1]["col"] = kings[0]["row"], kings[0]["col"]
    with pytest.raises(UnsupportedSaveError, match="重叠棋子"):
        game_from_document(overlap)


def test_document_rejects_duplicate_ids_and_oversized_pieces() -> None:
    doc = _valid_document()
    duplicate = copy.deepcopy(doc)
    duplicate["state"]["pieces"][1]["id"] = duplicate["state"]["pieces"][0]["id"]
    with pytest.raises(UnsupportedSaveError, match="棋子标识重复"):
        game_from_document(duplicate)

    huge = copy.deepcopy(doc)
    huge["state"]["pieces"] = huge["state"]["pieces"] + [copy.deepcopy(huge["state"]["pieces"][0]) for _ in range(40)]
    with pytest.raises(UnsupportedSaveError, match="棋子数量超出上限"):
        game_from_document(huge)


def test_document_rejects_oversized_history_notation_and_snapshots() -> None:
    doc = _valid_document()
    long_note = copy.deepcopy(doc)
    long_note["state"]["history"][0]["notation"] = "x" * 501
    with pytest.raises(UnsupportedSaveError, match="记谱无效或过长"):
        game_from_document(long_note)

    too_many = copy.deepcopy(doc)
    too_many["state"]["history"] = []
    too_many["snapshots"] = [copy.deepcopy(doc["state"]) for _ in range(513)]
    with pytest.raises(UnsupportedSaveError, match="复盘数据超出上限"):
        game_from_document(too_many)


def test_document_options_are_validated_and_legacy_aliases_normalized() -> None:
    doc = _valid_document()
    bad = copy.deepcopy(doc)
    bad["options"] = {"pawn_promotion": "false"}
    with pytest.raises(UnsupportedSaveError, match="规则选项无效"):
        game_from_document(bad)

    alias = copy.deepcopy(doc)
    alias["options"] = {"pawn_promotion_enabled": False, "obsolete_unknown_option": True}
    restored = game_from_document(alias)
    assert restored.options.pawn_promotion is False
    assert "obsolete_unknown_option" not in asdict(restored.options)
    assert restored.profile.id == "traditional"


def test_document_rejects_malformed_nested_state_fields() -> None:
    doc = _valid_document()
    doc["state"]["pieces"] = "not-a-list"
    with pytest.raises(UnsupportedSaveError, match="结构无效"):
        game_from_document(doc)


# ── Q-05 API 字段长度与偏好白名单 ─────────────────────────────────────────


def test_api_request_fields_reject_oversized_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service_app, "accounts", AccountStore(tmp_path / "api.db"))
    with TestClient(service_app.app) as client:
        too_long_name = client.post(
            "/api/auth/register",
            json={"username": "u" * 33, "password": "password123", "displayName": "名"},
        )
        assert too_long_name.status_code == 400
        too_long_password = client.post(
            "/api/auth/register",
            json={"username": "valid_name", "password": "p" * 257, "displayName": "名"},
        )
        assert too_long_password.status_code == 400
        too_long_display = client.post(
            "/api/auth/register",
            json={"username": "valid_name", "password": "password123", "displayName": "名" * 33},
        )
        assert too_long_display.status_code == 400

        username = f"user_{uuid.uuid4().hex[:8]}"
        registered = client.post(
            "/api/auth/register",
            json={"username": username, "password": "password123", "displayName": "棋手"},
        )
        assert registered.status_code == 200
        headers = {"Authorization": f"Bearer {registered.json()['token']}"}

        bad_pref_cases = [
            {"unknownPreference": True},
            {"volume": 101},
            {"volume": True},
            {"pieceStyle": "unknown-style"},
            {"pageBackground": "x" * 65},
            {f"k{i}": i for i in range(33)},
        ]
        assert client.put(
            "/api/me/preferences", headers=headers, json={"preferences": {"boardTheme": "purple"}}
        ).status_code == 200
        for bad in bad_pref_cases:
            response = client.put("/api/me/preferences", headers=headers, json={"preferences": bad})
            assert response.status_code == 400, (bad, response.text)
        assert client.get("/api/me", headers=headers).json()["preferences"] == {"boardTheme": "purple"}

        doc = _valid_document()
        too_long_title = client.post(
            "/api/me/games", headers=headers, json={"document": doc, "title": "题" * 81}
        )
        assert too_long_title.status_code == 400
        assert client.post(
            "/api/me/games", headers=headers, json={"document": doc, "title": "正常标题"}
        ).status_code == 200

        room = client.post(
            "/api/rooms",
            json={"profileId": "traditional", "mode": "local", "playerName": "房主", "ruleVersion": RULE_VERSION},
        ).json()
        too_long_spectator = client.post(
            f"/api/rooms/{room['roomId']}/spectate", json={"displayName": "观" * 25}
        )
        assert too_long_spectator.status_code == 400


def test_account_store_defensive_validation(tmp_path: Path) -> None:
    store = AccountStore(tmp_path / "cloud.db")
    with pytest.raises(AccountError, match="显示名称"):
        store.register("valid_user", "password123", "名" * 33)
    account, _ = store.register("valid_user", "password123", "棋手")
    with pytest.raises(AccountError, match="不支持的偏好项"):
        store.save_preferences(account.id, {"evil": "x"})
    with pytest.raises(AccountError, match="标题"):
        store.save_game(account.id, {"formatVersion": 1}, "题" * 81)
    with pytest.raises(PreferenceError):
        sanitize_preferences({"volume": "70"})


# ── Q-06 题库缓存、线程卸载与只读限流 ──────────────────────────────────────


def test_puzzle_cache_reuses_and_invalidates_on_file_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "puzzles.json"
    shutil.copy2(ROOT / "src/xionghan_chess/core/data/puzzles.json", source)
    clear_puzzle_cache()
    original = puzzles_module._load_puzzles_uncached
    calls = 0

    def counted(path: Path):
        nonlocal calls
        calls += 1
        return original(path)

    monkeypatch.setattr(puzzles_module, "_load_puzzles_uncached", counted)
    first = load_puzzles(source)
    second = load_puzzles(source)
    by_id = puzzle_by_id(first[0].id, source)
    assert len(first) == len(second) and by_id.id == first[0].id
    assert calls == 1
    source.write_text(source.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    load_puzzles(source)
    assert calls == 2
    clear_puzzle_cache()


def test_puzzle_routes_offload_and_use_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    app_source = (ROOT / "src/xionghan_chess/service/app.py").read_text(encoding="utf-8")
    assert "await asyncio.to_thread(load_puzzles)" in app_source
    assert "await asyncio.to_thread(puzzle_by_id, puzzle_id)" in app_source
    assert "daily_quiz.pick_daily(await asyncio.to_thread(load_puzzles), today)" in app_source


def test_puzzle_read_limit_is_independent_and_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_VAR_PUZZLE, "1")
    PUZZLE_LIMITER.reset()
    try:
        assert configured_puzzle_limit() == 1
        with TestClient(service_app.app) as client:
            assert client.get("/api/puzzles").status_code == 200
            limited = client.get("/api/puzzles")
            assert limited.status_code == 429
            assert "频繁" in limited.json()["detail"]
            assert limited.headers.get("Retry-After")
            # `/api/health` 等其它 GET 不受题库独立限流影响。
            assert client.get("/api/health").status_code == 200
    finally:
        PUZZLE_LIMITER.reset()
        monkeypatch.delenv(ENV_VAR_PUZZLE, raising=False)


# ── Q-07 桌面 rule_options 与云偏好收敛 ────────────────────────────────────


def _isolate_appdata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def test_load_config_sanitizes_bad_rule_options_without_crashing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate_appdata(tmp_path, monkeypatch)
    path = desktop_config.config_path()
    path.write_text(
        json.dumps(
            {
                "schema_version": desktop_config.CONFIG_VERSION,
                "rule_options": {
                    "pawn_promotion": "false",
                    "no_progress_draw_plies": "oops",
                    "pawn_charge": True,
                    "unknown_key": 1,
                },
            }
        ),
        encoding="utf-8",
    )
    loaded = desktop_config.load_config()
    assert loaded["rule_options"] == {"pawn_charge": True}
    game = Game("desktop_complete", option_overrides=loaded["rule_options"])
    assert game.options.pawn_charge is True
    assert game.options.pawn_promotion is True


def test_desktop_cloud_preferences_do_not_accept_arbitrary_keys() -> None:
    source = (ROOT / "src/xionghan_chess/desktop/app.py").read_text(encoding="utf-8")
    assert "sanitize_preferences(data.get(\"preferences\", {}), strict=False)" in source
    assert "cloud_to_desktop.get(cloud_key, cloud_key)" not in source
    # 共享白名单与桌面映射一致（云端键范围）。
    from xionghan_chess.core.preferences import CLOUD_TO_DESKTOP_KEYS

    assert "rule_options" not in CLOUD_TO_DESKTOP_KEYS
    assert "training" not in CLOUD_TO_DESKTOP_KEYS
    assert sanitize_preferences({"rule_options": {"pawn_promotion": False}}, strict=False) == {}


# ── Q-08 原子写盘与备份恢复 ────────────────────────────────────────────────


def test_atomic_write_cleans_temp_and_keeps_original_on_replace_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "data.json"
    target.write_text("original", encoding="utf-8")

    def fail_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr("xionghan_chess.desktop.atomic.os.replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        atomic_write_text(target, "new content")
    assert target.read_text(encoding="utf-8") == "original"
    leftovers = list(tmp_path.glob(".data.json.*.tmp"))
    assert leftovers == [], leftovers


def test_atomic_write_creates_backup_and_config_recovers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate_appdata(tmp_path, monkeypatch)
    path = desktop_config.config_path()
    desktop_config.save_config(dict(desktop_config.DEFAULTS, theme="dark"))
    desktop_config.save_config(dict(desktop_config.DEFAULTS, theme="purple"))
    bak = backup_path(path)
    assert bak.is_file()
    path.write_text("{broken", encoding="utf-8")
    loaded = desktop_config.load_config()
    assert loaded["theme"] == "dark"
    # 恢复后主文件被修复，备份仍保留。
    assert json.loads(path.read_text(encoding="utf-8"))["theme"] == "dark"
    assert json.loads(bak.read_text(encoding="utf-8"))["theme"] == "dark"


def test_game_statistics_and_user_puzzle_backup_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate_appdata(tmp_path, monkeypatch)
    game_path = tmp_path / "record.xhgame"
    game = Game("traditional")
    desktop_storage.save_game(game, game_path)
    valid_game = game_path.read_text(encoding="utf-8")
    backup_path(game_path).write_text(valid_game, encoding="utf-8")
    game_path.write_text("{broken", encoding="utf-8")
    restored = desktop_storage.load_game(game_path)
    assert restored.profile.id == "traditional"
    assert json.loads(game_path.read_text(encoding="utf-8"))["profileId"] == "traditional"

    stats_path = tmp_path / "statistics.json"
    monkeypatch.setattr(desktop_storage, "statistics_path", lambda: stats_path)
    stats_path.write_text("{broken", encoding="utf-8")
    backup_path(stats_path).write_text(json.dumps({"games": 4, "wins": 2}), encoding="utf-8")
    stats = desktop_storage.load_statistics()
    assert stats["games"] == 4 and stats["wins"] == 2

    from xionghan_chess.core.puzzles import load_puzzles as core_load

    target = tmp_path / "puzzles.json"
    target.write_text("{broken", encoding="utf-8")
    backup_path(target).write_text(json.dumps([puzzle_store._entry(core_load()[0])], ensure_ascii=False), encoding="utf-8")
    user, warning = puzzle_store.load_user_puzzles(target)
    assert len(user) == 1 and "备份" in warning


# ── Q-09 Android WebView 加固 ─────────────────────────────────────────────


def test_android_manifest_and_network_config_are_hardened() -> None:
    ns = "{http://schemas.android.com/apk/res/android}"
    manifest = ET.parse(ROOT / "android/AndroidManifest.xml").getroot()
    application = manifest.find("application")
    assert application is not None
    assert application.get(ns + "allowBackup") == "false"
    assert application.get(ns + "usesCleartextTraffic") == "false"
    assert application.get(ns + "networkSecurityConfig") == "@xml/network_security_config"

    config = ET.parse(ROOT / "android/Resources/xml/network_security_config.xml").getroot()
    base = config.find("base-config")
    assert base is not None and base.get("cleartextTrafficPermitted") == "false"
    domains = {node.text for node in config.findall("domain-config/domain")}
    assert {"10.0.2.2", "127.0.0.1", "localhost"} <= domains


def test_android_main_activity_hardening_guards() -> None:
    source = (ROOT / "android/MainActivity.cs").read_text(encoding="utf-8")
    assert "MixedContentHandling.NeverAllow" in source
    assert "MixedContentHandling.CompatibilityMode" not in source
    assert "webView.Settings.AllowFileAccess = false;" in source
    assert "webView.Settings.AllowContentAccess = false;" in source
    assert "webView.Settings.AllowFileAccessFromFileURLs = false;" in source
    assert "webView.Settings.AllowUniversalAccessFromFileURLs = false;" in source
    assert source.count('AddJavascriptInterface(gameBridge, "XionghanAndroid")') == 1
    assert "if (trusted && !bridgeAttached)" in source
    assert "ShouldOverrideUrlLoading" in source
    assert "activity.IsCurrentPageTrusted()" in source
    assert "IsAllowedServerUrl" in source
    assert "http://10.0.2.2:8000/" in source  # 仅保留本地模拟器默认地址
    assert "IsCurrentPageTrusted() => currentPageTrusted" in source
