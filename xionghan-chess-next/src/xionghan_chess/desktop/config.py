from __future__ import annotations

import json
import logging
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ..core.game import DEFAULT_INITIAL_MINUTES
from ..core.profiles import OPTION_ALIASES, RuleOptions, validate_rule_options
from .atomic import atomic_write_text, read_json_with_backup
from .texts import dlf

LOGGER = logging.getLogger(__name__)


def config_root(platform: str | None = None, environ: Mapping[str, str] | None = None) -> Path:
    """各平台的用户配置目录（P1-F）。

    此前只有 Windows 的 `%APPDATA%` 约定，macOS/Linux 会退化成
    `~/XionghanChess` —— 既不符合平台规范，也和系统备份/清理工具对不上。

    三个平台各自的惯例：
      Windows  `%APPDATA%\\XionghanChess`
      macOS    `~/Library/Application Support/XionghanChess`
      Linux    `$XDG_CONFIG_HOME/xionghan-chess`（缺省 `~/.config/...`）

    参数可注入是有意的：这样路径规则能用普通单测覆盖，不必真的切换到某个系统。
    Windows 分支保持**逐字节不变** —— 已有用户的配置/棋谱目录不能因为这次改动搬家。
    """
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    home = environ.get("HOME") or str(Path.home())
    if platform.startswith("win"):
        return Path(environ.get("APPDATA") or home) / "XionghanChess"
    if platform == "darwin":
        return Path(home) / "Library" / "Application Support" / "XionghanChess"
    base = environ.get("XDG_CONFIG_HOME") or str(Path(home) / ".config")
    return Path(base) / "xionghan-chess"


def config_path() -> Path:
    root = config_root()
    root.mkdir(parents=True, exist_ok=True)
    return root / "settings.json"


def data_dir() -> Path:
    """用户数据目录（settings.json / games / statistics.json 都在这里）。

    阶段1 S1-1：此前 app.py 里有 3 处写 `config_path().parent / "games"`，
    storage.py 里还有 3 处 —— 同一件事两种拼法。集中到此函数。
    """
    return config_path().parent


def games_dir() -> Path:
    """棋谱目录（导入/导出/自动保存的默认位置），保证存在。"""
    folder = data_dir() / "games"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def puzzles_file() -> Path:
    """用户导入的题库（P1-K）。随包题库是只读的，导入的题目落在这里。

    不自动创建文件：没有导入过就该「没有这个文件」，而不是留一个空 JSON
    让加载逻辑去处理空列表。
    """
    return data_dir() / "puzzles.json"


DEFAULT_SERVER_URL = "http://127.0.0.1:8000"

# P1-R：配置文件的 schema 版本。加这个字段不是因为现在需要迁移，而是因为
# **没有它就无法安全地迁移**：`{**DEFAULTS, **data}` 是浅合并，删键或改类型
# 之后旧文件里的值会原样留在内存里，只能靠每个调用点自己兜底。
# 有了版本号，迁移就集中在一处、只跑一次，并且可以被单测覆盖。
#
# 2（2.0.0）：清掉已删除的规则开关 + `pawn_backward_at_base` 存量键。见 `_migrate_v1`。
CONFIG_VERSION = 2

DEFAULTS: dict[str, Any] = {
    "schema_version": CONFIG_VERSION,
    "profile": "desktop_light",
    "language": "zh-CN",
    "game_mode": "ai",
    "difficulty": "medium",
    "human_color": "red",
    "sound": True,
    "music": False,
    "music_style": "fc",
    "sound_volume": 70,
    "sound_pack": "classic",
    "music_volume": 40,
    "theme": "classic",
    "font": "system",
    "background": "1",
    "piece_style": "glyph",
    # 棋子画法：`glyph` = 1.7.0 的字形棋子（默认，界面逐像素不变）；`image` = 三风格美术图。
    # 新增键不 bump CONFIG_VERSION：`{**DEFAULTS, **data}` 会自动给旧配置补上默认值。
    "piece_render": "glyph",
    "flipped": False,
    "first_move": "red",
    "setup_slots": {},
    "account_token": "",
    "account_display_name": "",
    "account_avatar_url": "",
    "animations": True,
    "selection_highlight": True,
    "legal_targets": True,
    "capture_hints": True,
    # 高对比棋子组（E1）：默认关闭。开启后只对既有令牌做程序化派生以提升对比，
    # 不改已选主题/棋子风格；纯新增键，不 bump schema_version，不进云同步映射。
    "high_contrast_pieces": False,
    # 特色子形状徽记（VA-14）：默认关闭。棋子本身有文字称呼，不再用图形重复标识；
    # 开启能力保留（用户可自行打开）。纯新增键，不 bump schema_version，不进云同步映射。
    "piece_badges": False,
    # P1-7：选中经典档「射」时显示到星位锚点的放射线。纯新增键，不 bump
    # 配置文件 schema 版本（旧配置由 `{**DEFAULTS, **data}` 补默认值）；也不进云同步映射。
    "archer_star_hints": False,
    # P0-4：首次选中「射」时**自动开一次**星轨提示的引导是否已经看过。纯新增键，
    # 不 bump schema_version；不进云同步映射（本地一次性引导，不该跨设备同步）。
    "archer_star_intro_shown": False,
    "taunts": True,
    "countdown_seconds": 30,
    "autosave": True,
    # B2：每方时限默认 20 → 10 分钟（一盘完整对局在 13×13 上 20 分钟常打到读秒）。
    # **只改默认值**：老配置里的既有数字原样保留（见 `_migrate_v0` 只在坏值时才落回默认）。
    # 数值本身不在这里写死 —— 与 Game / 服务端共用 `DEFAULT_INITIAL_MINUTES` 一处来源。
    "initial_minutes": DEFAULT_INITIAL_MINUTES,
    "rule_options": {},
    # S1-1 修复：`server_url` 此前被 app.py 读 3 次、被 SettingsDialog.value()
    # 回填，却**不在 DEFAULTS 里** —— 首次运行完全依赖调用点的
    # `config.get("server_url", "http://127.0.0.1:8000")` 硬编码兜底。
    # 现声明为默认值，兜底字符串只在 DEFAULT_SERVER_URL 一处。
    "server_url": DEFAULT_SERVER_URL,
    # 每日一题的记录（单键覆盖）：`{day,id,done,streak,best}`。
    # 纯新增键，**不 bump schema_version** —— `{**DEFAULTS, **data}` 会给旧配置补上。
    "daily": {},
    # 批次 A：训练进度单键分区（stars/unlocked/streak.best/storm.best）。
    # 纯新增键，不 bump schema_version；不在云同步 allowlist 里，零采集。
    # 具体结构由 desktop/training_store.py 归一，这里给空壳即可。
    "training": {},
    # 首跑引导是否已看过（D4）。纯新增键，不 bump schema_version。
    "onboarded": False,
    # 2.2.0 新增「轻量模式」预设：老用户的 profile **不自动迁移**，只在启动时提示一次。
    # 纯新增键，不 bump schema_version；不进云同步映射（本地一次性提示）。
    "light_profile_intro_shown": False,
}

# S1-9：这些键改变「规则 / 对局结构」，改了就必然要重开一局。
# 其余键（主题 / 字体 / 语言 / 音量 / 翻转 / 辅助提示…）只是界面差异，应保留当前对局。
# 放在 config.py 而不是 MainWindow 里：它是**配置语义**，UI 与测试都应引用同一份。
GAME_BREAKING_KEYS: tuple[str, ...] = ("profile", "rule_options", "initial_minutes")


def settings_differ_in_game_breaking_keys(old: dict[str, Any], new: dict[str, Any]) -> bool:
    """两次配置之间是否发生了「必须重开对局」的变更（S1-9 的判定，可单测）。

    `rule_options` 单独走**生效值**比较（`effective_rule_options`），不按键比：
    设置窗口保存的是**全量键**（`SettingsDialog.value()`），而迁移后的老配置可能**缺几个键**
    （`_migrate_v1` 就删过键）。按键比会把"缺键"和"显式默认值"判成不同 ——
    老用户升级后第一次点「确定」就被判"改了规则"，正在下的一局当场被吞掉。
    """
    for key in GAME_BREAKING_KEYS:
        if key == "rule_options":
            if not _same_effective_rule_options(old.get(key), new.get(key)):
                return True
            continue
        if old.get(key) != new.get(key):
            return True
    return False


def effective_rule_options(values: object) -> dict[str, Any]:
    """`rule_options` 的**生效值**：全键 + 默认值兜底 + 丢弃引擎不认的键。

    判据统一走 `RuleOptions.merged()`（引擎自己那一份白名单/别名表），
    这样"哪个键还算数"只有一处定义，不会在 config 里长出第二份。
    """
    if not isinstance(values, dict):
        return asdict(RuleOptions())
    return asdict(RuleOptions().merged(values))


def _same_effective_rule_options(old_value: object, new_value: object) -> bool:
    if isinstance(old_value, dict) and isinstance(new_value, dict):
        return effective_rule_options(old_value) == effective_rule_options(new_value)
    return old_value == new_value


def sanitize_rule_options(values: object) -> dict[str, Any]:
    """按统一规则校验逐项收敛 `rule_options`（审计 Q-03/Q-07）。

    非 dict → `{}`；未知/已删除键丢弃；已知键必须通过 `validate_rule_options`
    的类型与范围校验（``"false"``、``"oops"`` 等坏值丢弃而不是延迟到走子时崩溃）。
    旧别名（如 `pawn_promotion_enabled`）翻译成当前字段名后同样校验。
    """
    if not isinstance(values, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for raw_key, raw_value in values.items():
        if not isinstance(raw_key, str):
            continue
        if raw_key in {"archer_weak_mode", "sheWeakMode", "she_weak_mode"}:
            if "archer_enhanced_mode" not in values and isinstance(raw_value, bool):
                cleaned["archer_enhanced_mode"] = not raw_value
            continue
        key = OPTION_ALIASES.get(raw_key, raw_key)
        try:
            validated = validate_rule_options({key: raw_value}, reject_unknown=True)
        except ValueError:
            continue
        cleaned.update(validated)
    return cleaned


def _as_int(value: Any, default: int, low: int, high: int) -> int:
    """转成整数并夹到范围内；转不了就用默认值。

    旧版配置或手改文件里 `"sound_volume": "70"`、`"initial_minutes": 0` 这类值
    都会在播放/开局时变成难查的异常，收敛一次比在每个调用点判断便宜。
    """
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _coerce_numeric(data: dict[str, Any]) -> dict[str, Any]:
    """把数值型配置键收敛到合法类型与范围（幂等，只碰数值键）。

    原先是 `_migrate_v0` 的一次性动作。但 `migrate()` 对 `schema_version == CONFIG_VERSION`
    的配置根本不进迁移循环 —— 手改坏的 v2 文件里 `"sound_volume": "loud"` 会原样进内存，
    `audio.py` 的 `int(...)` 在 `MainWindow.__init__` 抛 ValueError，表现为**启动期崩溃**。
    所以同一个收敛也要在 `load_config()` 末尾无条件再跑一次。

    刻意只处理数值键：字符串 / 布尔键（`theme` / `language` / `sound` …）的语义由各自
    的归一逻辑负责，不能在这里被顺手改写。
    """
    result = dict(data)
    result["initial_minutes"] = _as_int(result.get("initial_minutes"), DEFAULTS["initial_minutes"], 1, 180)
    result["sound_volume"] = _as_int(result.get("sound_volume"), 70, 0, 100)
    result["music_volume"] = _as_int(result.get("music_volume"), 40, 0, 100)
    result["countdown_seconds"] = _as_int(result.get("countdown_seconds"), 30, 0, 600)
    return result


def _migrate_v0(data: dict[str, Any]) -> dict[str, Any]:
    """0 -> 1：把「没版本号时代」的配置收敛到合法类型与范围。

    刻意**不删除未知键**：它们可能是更新版本写入的字段，也可能是用户自己加的
    备注，静默丢弃数据比留着更糟。

    （v1 -> v2 是这条原则的**有意例外**，理由见 `_migrate_v1` —— 那里删的是
    「对应选项已被产品删除」和「当年默认值被写进配置」两类键，不是用户的数据。）
    """
    result = _coerce_numeric(data)
    for key in ("rule_options", "setup_slots"):
        if not isinstance(result.get(key), dict):
            result[key] = {}
    if result.get("language") not in ("zh-CN", "en"):
        result["language"] = DEFAULTS["language"]
    return result


def _migrate_v1(data: dict[str, Any]) -> dict[str, Any]:
    """1 -> 2：让 2.0.0 的兵规则默认值对**老用户**真正生效。

    只动 `rule_options` 里的两类键，其余键、其余配置项原样保留：

    1. **已删除选项的残键**（`pawn_full_movement_at_base` 等）：丢弃。判据是
       `sanitize_rule_options`（去掉后生效值不变 = 垃圾键）。
    2. **`pawn_backward_at_base`**：删除。它当年是**默认值被写进配置**，不是用户的选择 ——
       `SettingsDialog.value()` 返回的是全量键，所以每个老用户配置里都显式存着 `true`。
       不删的话 `RuleOptions.merged()` 会用这个存量 `true` 覆盖 2.0.0 的新默认值 `False`，
       也就是**"改默认值"对老用户完全无效**。这是本轮最容易白干的地方。

    sanitize **只在这里做，不在 `load_config()` 每次读盘时做**：
    `migrate()` 对"版本比当前更新"的配置按原样返回，那是有意的降级保护 ——
    每次 load 都 sanitize 会把新版本写入的键吃掉。

    幂等由 `migrate()` 保证（`raw_version == CONFIG_VERSION` 时不进循环、`changed=False`），
    所以这里**不写**"键已不存在就跳过"的分支 —— 那种分支反而可能让 `changed` 变真、
    产生无谓写盘，甚至把用户手改的值覆盖回去。
    """
    result = dict(data)
    options = result.get("rule_options")
    if isinstance(options, dict):
        cleaned = sanitize_rule_options(options)
        cleaned.pop("pawn_backward_at_base", None)
        result["rule_options"] = cleaned
    return result


# 键是「来源版本号」。每加一版就在这里登记一步，`migrate()` 会顺序执行。
_MIGRATIONS: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = {
    0: _migrate_v0,
    1: _migrate_v1,
}


def _schema_version(data: dict[str, Any]) -> int:
    """读取 `schema_version`；缺失或坏值一律按 0（「没版本号时代」）处理。"""
    try:
        return int(data.get("schema_version", 0))
    except (TypeError, ValueError):
        return 0


def migrate(data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """按 `schema_version` 顺序迁移，返回 (结果, 是否改动过)。

    比当前版本**更新**的配置按原样返回：说明用户用新版本写过文件，
    旧版本不该自作主张改它（读到的未知键会在合并时保留）。
    """
    raw_version = data.get("schema_version", 0)
    version = _schema_version(data)
    if version > CONFIG_VERSION:
        return dict(data), False

    result = dict(data)
    while version < CONFIG_VERSION:
        step = _MIGRATIONS.get(version)
        if step is not None:
            result = step(result)
        version += 1
    result["schema_version"] = CONFIG_VERSION
    return result, raw_version != CONFIG_VERSION


# 棋子画法的**唯一**枚举：字形 + 三套美术。`piece_render` 只是它的派生字段
# （`glyph` → "glyph"，其余 → "image"），老配置由 `_normalize_piece_style` 迁移。
PIECE_STYLES: tuple[str, ...] = ("glyph", "traditional", "modern", "cartoon")


def _normalize_piece_style(style: object, render: object) -> tuple[str, str]:
    """把 `(piece_style, piece_render)` 收敛成 4 个 style 值 + 派生 render。

    - 新配置：`piece_style` 已是四值之一，render 由它决定；
    - 老配置：`piece_render == "glyph"` 一律视为 `style == "glyph"`（1.7.0 观感）；
    - 其它未知值：回落 traditional（与 `piece_assets.normalize_style` 同口径）。
    """
    # **老配置优先**：`piece_render == "glyph"` 时必须回到字形（哪怕当时还存着
    # `piece_style="cartoon"` 的美术偏好 —— 那只是"下次再选图片风格时"的记忆位）。
    if render == "glyph":
        return "glyph", "glyph"
    if isinstance(style, str) and style in PIECE_STYLES and style != "glyph":
        return style, "image"
    return "traditional", "image"


def _normalize_background(value: object) -> str:
    """背景图只有 1–5 五张；老配置里的 `"none"`（已下线的「原色」项）一律落到 `"1"`。"""
    if value in ("1", "2", "3", "4", "5"):
        return str(value)
    return "1"


def load_config() -> dict[str, Any]:
    path = config_path()
    try:
        raw, recovered = read_json_with_backup(path)
    except (OSError, ValueError, TypeError) as exc:
        LOGGER.warning(dlf("配置文件读取失败，使用默认配置：{path} ({detail})", path=path, detail=exc))
        return dict(DEFAULTS)
    if not isinstance(raw, dict):
        LOGGER.warning(dlf("配置文件不是 JSON 对象，使用默认配置：{path}", path=path))
        return dict(DEFAULTS)
    if recovered:
        LOGGER.warning(dlf("配置文件损坏，已从备份恢复：{path}", path=path))
        try:
            atomic_write_text(path, json.dumps(raw, ensure_ascii=False, indent=2), backup=False)
        except OSError:
            pass
    migrated, changed = migrate(raw)
    merged = {**DEFAULTS, **migrated}
    # 数值键的收敛必须**在迁移之后**再无条件跑一次：v2 配置不进迁移循环，坏值会原样
    # 进内存（`audio.py` 的 `int(config["sound_volume"])` 直接抛 ValueError，启动期崩溃）。
    # 但更高版本的配置仍按原样放行（降级保护），且收敛不置 `changed` ——
    # 读盘不该因为「值被夹紧」而写盘。
    if _schema_version(raw) <= CONFIG_VERSION:
        merged = _coerce_numeric(merged)
        merged["rule_options"] = sanitize_rule_options(merged.get("rule_options"))
        if not isinstance(merged.get("setup_slots"), dict):
            merged["setup_slots"] = {}

    # B 项（棋子美术偏好）纠错：1.6.x 的 `piece_render` 是 1.7.0 新增键，由 :362 的
    # `{**DEFAULTS, **migrated}` 程序补出 `"glyph"` —— 那不是用户的选择；而当时的
    # `piece_style` 是真实生效、被持久化且被云同步的可见选择（三套美术之一）。
    # 判据必须看**原始 raw**：merged 在 :362 已把键补全，用 merged 判「键缺失」
    # 会把全体 2.x 用户都卷进纠错分支。
    # 高版本放行沿用 :367 / migrate():313 同一判据：未来 schema 写过的文件不许旧版本纠错并回写。
    if (
        _schema_version(raw) <= CONFIG_VERSION
        and "piece_render" not in raw
        and raw.get("piece_style") in ("traditional", "modern", "cartoon")
    ):
        merged["piece_style"] = raw["piece_style"]  # 原样保留用户显式选择
        merged["piece_render"] = "image"  # 派生：三套美术都走 image（不留 style=cartoon/render=glyph 中间态）
        # 改的是程序自己补错的派生字段，写回让纠错一次性、下次启动走 2.x 现状路径。
        # changed 独立置真，不依赖 migrate() 的「版本未变则不写盘」返回值。
        changed = True
    elif _schema_version(raw) <= CONFIG_VERSION:
        # 2.x 配置（含「先选美术、再主动切回字形」的四值互斥用户）：原逻辑一字不改。
        # 这里同样要放行高版本：否则 :340 会把高版本里的美术偏好当成老配置改写并回写。
        style, render = _normalize_piece_style(merged.get("piece_style"), merged.get("piece_render"))
        if (merged.get("piece_style"), merged.get("piece_render")) != (style, render):
            merged["piece_style"], merged["piece_render"] = style, render
            changed = True
    background = _normalize_background(merged.get("background"))
    if merged.get("background") != background:
        merged["background"] = background
        changed = True
    if changed:
        # 迁移结果回写一次，之后每次启动都是「已是最新版本」，不再重复跑。
        try:
            save_config(merged)
        except OSError:
            # 只读目录/磁盘满：迁移已在内存里生效，没必要让启动失败。
            pass
    return merged


def save_config(data: dict[str, Any]) -> None:
    atomic_write_text(config_path(), json.dumps(data, ensure_ascii=False, indent=2))
