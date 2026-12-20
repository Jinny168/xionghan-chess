from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from xionghan_chess.core.game import Game
from xionghan_chess.core.storage import (
    game_document,
    game_from_content,
)
from xionghan_chess.core.storage import (
    # game_from_document 是**有意再导出**（tests/test_desktop_storage.py 从这里
    # import）；「显式 as 再导出」是 ruff F401 认可的唯一写法（S2-3）。
    game_from_document as game_from_document,
)

from .atomic import atomic_write_text, backup_path, read_json_with_backup
from .config import data_dir, games_dir
from .texts import dlf

LOGGER = logging.getLogger(__name__)


def save_game(game: Game, path: str | Path) -> Path:
    target = Path(path)
    atomic_write_text(target, json.dumps(game_document(game), ensure_ascii=False, indent=2))
    return target


def load_game(path: str | Path) -> Game:
    target = Path(path)
    try:
        return game_from_content(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError) as primary_error:
        backup = backup_path(target)
        if backup.is_file():
            try:
                content = backup.read_text(encoding="utf-8")
                game = game_from_content(content)
            except (OSError, ValueError, KeyError, TypeError):
                pass
            else:
                LOGGER.warning(dlf("棋谱文件损坏，已从备份恢复：{path}", path=target))
                try:
                    atomic_write_text(target, content, backup=False)
                except OSError:
                    pass
                return game
        raise primary_error


def autosave_game(game: Game) -> Path:
    folder = games_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return save_game(game, folder / f"xionghan_{stamp}.xhgame")


def statistics_path() -> Path:
    return data_dir() / "statistics.json"


def _statistics_defaults() -> dict[str, Any]:
    return {
        "games": 0,
        "wins": 0,
        "losses": 0,
        "draws": 0,
        "moves": 0,
        "totalTimeMs": 0,
        "fastestWinMs": 0,
        "winStreak": {"current": 0, "max": 0},
        "perColor": {
            "red": {"games": 0, "wins": 0},
            "black": {"games": 0, "wins": 0},
        },
    }


def load_statistics() -> dict[str, Any]:
    defaults = _statistics_defaults()
    path = statistics_path()
    try:
        data, recovered = read_json_with_backup(path)
        if recovered:
            LOGGER.warning(dlf("统计文件损坏，已从备份恢复：{path}", path=path))
            try:
                atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2), backup=False)
            except OSError:
                pass
        if not isinstance(data, dict):
            return defaults
        result = defaults | {
            key: int(data.get(key, defaults[key]))
            for key in ("games", "wins", "losses", "draws", "moves", "totalTimeMs", "fastestWinMs")
        }
        streak = data.get("winStreak", {})
        if isinstance(streak, dict):
            result["winStreak"] = {
                "current": int(streak.get("current", 0)),
                "max": int(streak.get("max", 0)),
            }
        per_color = data.get("perColor", {})
        if isinstance(per_color, dict):
            for color in ("red", "black"):
                values = per_color.get(color, {})
                if isinstance(values, dict):
                    result["perColor"][color] = {
                        "games": int(values.get("games", 0)),
                        "wins": int(values.get("wins", 0)),
                    }
        return result
    except (OSError, ValueError, TypeError) as exc:
        LOGGER.warning(dlf("统计文件读取失败，使用默认统计：{path} ({detail})", path=path, detail=exc))
        return defaults


def record_result(game: Game, human_color: str) -> dict[str, Any]:
    stats = load_statistics()
    duration_ms = sum(max(0, record.elapsed_ms) for record in game.state.history)
    won = bool(game.state.winner and game.state.winner.value == human_color)
    stats["games"] += 1
    stats["moves"] += len(game.state.history)
    stats["totalTimeMs"] += duration_ms
    color_stats = stats["perColor"].setdefault(human_color, {"games": 0, "wins": 0})
    color_stats["games"] += 1
    if game.state.draw:
        stats["draws"] += 1
        stats["winStreak"]["current"] = 0
    elif won:
        stats["wins"] += 1
        color_stats["wins"] += 1
        stats["winStreak"]["current"] += 1
        stats["winStreak"]["max"] = max(stats["winStreak"]["max"], stats["winStreak"]["current"])
        if duration_ms and (not stats["fastestWinMs"] or duration_ms < stats["fastestWinMs"]):
            stats["fastestWinMs"] = duration_ms
    else:
        stats["losses"] += 1
        stats["winStreak"]["current"] = 0
    atomic_write_text(statistics_path(), json.dumps(stats, ensure_ascii=False, indent=2))
    return stats


def reset_statistics() -> None:
    atomic_write_text(statistics_path(), json.dumps(_statistics_defaults(), ensure_ascii=False, indent=2))
