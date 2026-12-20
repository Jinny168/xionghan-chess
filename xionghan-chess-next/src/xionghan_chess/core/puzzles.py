from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .game import Game
from .model import Move, Position
from .rules import CaptureKind
from .storage import game_document, game_from_document

# 战役章节（A2）。顺序即推荐推进顺序：先一子杀，再两步、三步、四步。
# 空串表示"不入章"（走法练习），列表里单独归档在后面。
CHAPTERS: tuple[str, ...] = ("揭竿", "破釜", "逐鹿", "垓下", "定鼎")

# 训练主题筛选用的受控题库标签。
# 这些字符串要**逐字**匹配题库 JSON 的 tags 字段（历史数据里就是中文棋子名/规则名），
# 属于数据键而不是界面文案：任何语言下都不能跟着界面翻译，也不走 dl()。
# 桌面 UI 只读这张表，不再自带一份中文字面量。
PUZZLE_THEME_TAGS: dict[str, tuple[str, ...]] = {
    "archer": ("射",),
    "theme_pawn_resurrection": ("兵复活",),
    "palace_rush": ("入宫速胜", "入宫"),
    "triple_capture": ("三连吃",),
}


def chapter_order(name: str) -> int:
    """排序用：已知章节按 CHAPTERS 顺序，未知/空串排在最后。"""
    return CHAPTERS.index(name) if name in CHAPTERS else len(CHAPTERS)


@dataclass(frozen=True, slots=True)
class Puzzle:
    id: str
    title: str
    difficulty: str
    description: str
    document: dict[str, Any]
    solution: tuple[Move, ...]
    hints: tuple[str, ...]
    tags: tuple[str, ...] = ()
    # 战役章节（A2）。空串 = 不入章（走法练习），列表里单独归档。
    chapter: str = ""

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "difficulty": self.difficulty,
            "description": self.description,
            "tags": list(self.tags),
            "chapter": self.chapter,
            "steps": len(self.solution),
        }

    def payload(self, reveal: bool = False) -> dict[str, Any]:
        data = self.summary() | {"document": self.document, "hints": list(self.hints)}
        if reveal:
            data["solution"] = [move_to_dict(move) for move in self.solution]
        return data

    def exercise(self) -> tuple[frozenset[str], frozenset[str]]:
        """这道题**实际**练到哪些子力、触发哪些吃法。

        从解法反推，不看题目自带的任何声明字段 —— 题面里摆了甲但解法根本不动它，
        对玩家来说等于没覆盖。P1-M 的原始症状正是「标题写着残局训练，实际全是
        开局第一步」，所以判据必须是「解法里出现的子力」，而不是「题面里有这个子」。
        """
        game = game_from_document(self.document)
        pieces: set[str] = set()
        kinds: set[str] = set()
        for step in self.solution:
            mover = game.rules.get(game.state, step.source)
            if mover is not None:
                pieces.add(mover.type.value)
            for victim in game.rules.captured_by_move(game.state, step):
                pieces.add(victim.type.value)
            origin = (step.source.row, step.source.col)
            for spec in game.rules.capturable_squares(game.state, game.state.turn).values():
                for removal in spec.removals:
                    if (removal.origin.row, removal.origin.col) == origin:
                        kinds.add(removal.kind.value)
            # `direct` 只认落点原本站着敌子（同 scripts/build_puzzles.py 的口径）。
            landing = game.rules.get(game.state, step.target)
            if landing is not None and landing.color is not game.state.turn:
                kinds.add(CaptureKind.DIRECT.value)
            # 不再单独调 `is_legal`：`Game.move()` 本身就会校验，重复调一次等于把
            # 将军/终局判定跑两遍（实测 16 题多花 ~15 秒）。非法步在这里停下即可。
            try:
                game.move(step)
            except ValueError:
                break
        return frozenset(pieces), frozenset(kinds)


def move_to_dict(move: Move) -> dict[str, Any]:
    return {
        "from": {"row": move.source.row, "col": move.source.col},
        "to": {"row": move.target.row, "col": move.target.col},
    }


def _move(data: dict[str, Any]) -> Move:
    return Move(Position(**data["from"]), Position(**data["to"]))


def _validate_solution(puzzle: "Puzzle") -> None:
    """加载期校验：解法必须**一步步都能走**。

    原来的写法是在 `exercise()` 里 `except ValueError: break` —— 题目照常进列表，
    但永远解不掉，而且没有任何信号。内置题库是**随代码发布的产物**，
    坏题属于构建期缺陷，所以这里**直接抛**（启动即失败），而不是跳过。
    """
    game = game_from_document(puzzle.document)
    for index, step in enumerate(puzzle.solution, 1):
        try:
            game.move(step)
        except Exception as exc:  # noqa: BLE001 - 任何解不出的原因都要点名
            raise ValueError(f"题目 {puzzle.id}《{puzzle.title}》第 {index} 步无法走：{step.key()}（{exc}）") from exc


def piece_type_at(puzzle: Puzzle, position: Position) -> str | None:
    """题面上某一格是哪种子力（给"先指子"这一步提示用）。

    直接读 `document`，不重建 Game —— 提示要秒回，而重放一遍题面只为拿个类型不值。
    """
    pieces = puzzle.document.get("state", {}).get("pieces", [])
    for piece in pieces:
        if piece.get("row") == position.row and piece.get("col") == position.col:
            kind = piece.get("type")
            return kind if isinstance(kind, str) else None
    return None


@dataclass(frozen=True, slots=True)
class _LoadedPuzzles:
    stamp: tuple[int, int]
    puzzles: tuple["Puzzle", ...]
    by_id: dict[str, "Puzzle"]


# 审计 Q-06：题库每次请求都读取 346 KB JSON 并重放全部 48 题解法（~56-86 ms）。
# 按「解析后的绝对路径 + mtime_ns + size」缓存不可变元组，服务端路由再用
# asyncio.to_thread 读取，避免阻塞事件循环；文件变更（测试临时题库/构建更新）自动失效。
_PUZZLE_CACHE_LOCK = threading.RLock()
_PUZZLE_CACHE: dict[str, _LoadedPuzzles] = {}
_PUZZLE_CACHE_LIMIT = 8


def _puzzle_source(path: str | Path | None) -> Path:
    return Path(path) if path else Path(__file__).with_name("data") / "puzzles.json"


def _load_puzzles_uncached(source: Path) -> tuple[Puzzle, ...]:
    raw = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("puzzle collection must be a list")
    puzzles: list[Puzzle] = []
    seen: set[str] = set()
    for item in raw:
        puzzle_id = str(item["id"])
        if puzzle_id in seen:
            raise ValueError(f"duplicate puzzle id: {puzzle_id}")
        seen.add(puzzle_id)
        if "document" in item:
            document = dict(item["document"])
        else:
            game = Game(str(item.get("profileId", "desktop_complete")))
            for raw_move in item.get("positionMoves", []):
                game.move(_move(raw_move))
            document = game_document(game)
        puzzle = Puzzle(
            puzzle_id,
            str(item["title"]),
            str(item["difficulty"]),
            str(item.get("description", "")),
            document,
            tuple(_move(move) for move in item["solution"]),
            tuple(str(hint) for hint in item.get("hints", [])),
            tuple(str(tag) for tag in item.get("tags", [])),
            str(item.get("chapter", "")),
        )
        _validate_solution(puzzle)
        puzzles.append(puzzle)
    return tuple(puzzles)


def _loaded_puzzles(path: str | Path | None = None) -> _LoadedPuzzles:
    source = _puzzle_source(path)
    key = str(source.resolve())
    stat = source.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    with _PUZZLE_CACHE_LOCK:
        cached = _PUZZLE_CACHE.get(key)
        if cached is not None and cached.stamp == stamp:
            return cached
        puzzles = _load_puzzles_uncached(source)
        entry = _LoadedPuzzles(stamp, puzzles, {puzzle.id: puzzle for puzzle in puzzles})
        _PUZZLE_CACHE[key] = entry
        while len(_PUZZLE_CACHE) > _PUZZLE_CACHE_LIMIT:
            oldest = next(iter(_PUZZLE_CACHE))
            if oldest == key:
                break
            del _PUZZLE_CACHE[oldest]
        return entry


def load_puzzles(path: str | Path | None = None) -> list[Puzzle]:
    return list(_loaded_puzzles(path).puzzles)


def puzzle_by_id(puzzle_id: str, path: str | Path | None = None) -> Puzzle:
    try:
        return _loaded_puzzles(path).by_id[puzzle_id]
    except KeyError:
        raise KeyError(puzzle_id) from None


def clear_puzzle_cache() -> None:
    """清空题库缓存（测试与热重载用；文件 mtime/size 变化已会自动失效）。"""
    with _PUZZLE_CACHE_LOCK:
        _PUZZLE_CACHE.clear()
