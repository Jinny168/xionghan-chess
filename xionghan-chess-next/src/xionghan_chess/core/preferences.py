"""云端偏好的共享白名单与值校验（服务端 + 桌面端共用）。

审计 Q-05/Q-07：`/api/me/preferences` 过去接受任意 JSON 对象并原样入库，
桌面登录又把云端偏好直接写进本地配置（包括未映射的 `rule_options`）。
这里把允许同步的键、类型、枚举与范围集中成一份，避免服务端与桌面各写一张表。
"""

from __future__ import annotations

import json
from typing import Any

MAX_PREFERENCE_KEYS = 32
MAX_PREFERENCE_STRING = 64
MAX_PREFERENCES_BYTES = 4096

# 字段规格：
#   ("bool",)              只接受 bool
#   ("int", low, high)     只接受 int（排除 bool）且范围闭区间
#   ("enum", (...))        只接受列出的字符串
#   ("str", max_length)    只接受字符串且长度受限
PREFERENCE_SPECS: dict[str, tuple[Any, ...]] = {
    "systemTheme": ("enum", ("light", "dark", "auto")),
    "font": ("enum", ("system", "kaiti", "songti", "serif", "fangsong")),
    "boardTheme": ("enum", ("classic", "green", "blue", "purple", "dark")),
    "pageBackground": ("str", MAX_PREFERENCE_STRING),
    "boardBackground": ("str", MAX_PREFERENCE_STRING),
    "pieceStyle": ("enum", ("traditional", "modern", "cartoon", "glyph")),
    "musicStyle": ("enum", ("fc", "qq")),
    "volume": ("int", 0, 100),
    "initialMinutes": ("int", 1, 180),
    "countdownSeconds": ("int", 0, 600),
    "language": ("enum", ("zh-CN", "en")),
    # 旧 Web / 桌面历史键（测试与老客户端仍可能上传）。
    "theme": ("enum", ("classic", "green", "blue", "purple", "dark", "light")),
    "background": ("str", MAX_PREFERENCE_STRING),
    "difficulty": ("enum", ("beginner", "medium", "hard", "easy", "expert", "master")),
    "animation": ("bool",),
    "selection": ("bool",),
    "legalTargets": ("bool",),
    "captureHints": ("bool",),
    "highContrastPieces": ("bool",),
    "pieceBadges": ("bool",),
    "starHints": ("bool",),
    "taunts": ("bool",),
    "autosave": ("bool",),
    "flipped": ("bool",),
}

# 桌面端 `account_sync` 使用的云端 → 本地键映射；保持与现有云同步范围一致。
CLOUD_TO_DESKTOP_KEYS: dict[str, str] = {
    "boardTheme": "theme",
    "pageBackground": "background",
    "pieceStyle": "piece_style",
    "font": "font",
    "language": "language",
    "flipped": "flipped",
    "musicStyle": "music_style",
    "volume": "sound_volume",
    "animation": "animations",
    "selection": "selection_highlight",
    "legalTargets": "legal_targets",
    "captureHints": "capture_hints",
    "autosave": "autosave",
    "initialMinutes": "initial_minutes",
    "countdownSeconds": "countdown_seconds",
}


class PreferenceError(ValueError):
    pass


def _check_value(key: str, value: object) -> bool:
    spec = PREFERENCE_SPECS[key]
    kind = spec[0]
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool) and spec[1] <= value <= spec[2]
    if kind == "enum":
        return isinstance(value, str) and value in spec[1]
    if kind == "str":
        return isinstance(value, str) and len(value) <= spec[1] and not any(ord(ch) < 32 for ch in value)
    return False


def sanitize_preferences(values: object, *, strict: bool = True) -> dict[str, Any]:
    """按白名单收敛云端偏好。

    strict=True：未知键/坏类型/超限直接抛 ``PreferenceError``（API 与存储入口）；
    strict=False：静默丢弃未知/坏值（读取历史记录与桌面合并时使用，避免旧脏数据
    把整个账号卡死）。
    """
    if values is None:
        return {}
    if not isinstance(values, dict):
        if strict:
            raise PreferenceError("偏好设置必须是对象")
        return {}
    if len(values) > MAX_PREFERENCE_KEYS:
        if strict:
            raise PreferenceError(f"偏好项过多（最多 {MAX_PREFERENCE_KEYS} 项）")
        values = dict(list(values.items())[:MAX_PREFERENCE_KEYS])
    cleaned: dict[str, Any] = {}
    for key, value in values.items():
        if not isinstance(key, str) or key not in PREFERENCE_SPECS:
            if strict:
                raise PreferenceError(f"不支持的偏好项：{key}")
            continue
        if not _check_value(key, value):
            if strict:
                raise PreferenceError(f"偏好项 {key} 的值无效：{value!r}")
            continue
        cleaned[key] = value
    if strict:
        encoded = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_PREFERENCES_BYTES:
            raise PreferenceError(f"偏好设置过大（上限 {MAX_PREFERENCES_BYTES} 字节）")
    return cleaned


def validate_cloud_preferences_for_desktop(values: object) -> dict[str, Any]:
    """只返回桌面端可写入本地配置的短白名单键（已校验值与范围）。"""
    return {
        key: value
        for key, value in sanitize_preferences(values, strict=False).items()
        if key in CLOUD_TO_DESKTOP_KEYS
    }
