from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from datetime import date as _date
from pathlib import Path
from typing import Annotated, Any, AsyncIterator

from fastapi import (
    FastAPI,
    Header,
    HTTPException,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, BeforeValidator, Field, ValidationError, field_validator
from starlette.middleware.gzip import GZipMiddleware

from xionghan_chess import __version__
from xionghan_chess.core import daily as daily_quiz
from xionghan_chess.core.ai import Difficulty, as_public_difficulty
from xionghan_chess.core.analysis import ANALYSIS_PLY_CAP, analyze_game
from xionghan_chess.core.avatars import normalize_avatar
from xionghan_chess.core.game import DEFAULT_INITIAL_MINUTES, GameError
from xionghan_chess.core.model import Color, PieceType, Position
from xionghan_chess.core.preferences import sanitize_preferences
from xionghan_chess.core.profiles import (
    NEGATED_OPTIONS,
    PROFILES,
    RULE_VERSION,
    action_requirements,
    option_dependencies,
    piece_option_groups,
)
from xionghan_chess.core.protocol import Envelope, MessageType
from xionghan_chess.core.puzzles import load_puzzles, puzzle_by_id
from xionghan_chess.core.rules import archer_star_points
from xionghan_chess.core.setup import FirstMove, profile_slots
from xionghan_chess.core.storage import game_from_content, game_from_document
from xionghan_chess.i18n import normalize_language

from .accounts import Account, AccountError, AccountStore
from .http_policy import MAX_REQUEST_BYTES, BodySizeLimitMiddleware, SecurityHeadersMiddleware
from .ratelimit import LIMITER, PUZZLE_LIMITER, RateLimitMiddleware, client_key, configured_puzzle_limit
from .rooms import CLIENT_RULE_VERSION_ABSENT, Room, RoomManager, RuleVersionMismatch

manager = RoomManager()
accounts = AccountStore()
WEB_DIR = Path(__file__).resolve().parents[3] / "web"
LOCALES_DIR = Path(__file__).resolve().parents[3] / "locales"
LOGGER = logging.getLogger(__name__)
MAINTENANCE_INTERVAL_SECONDS = 5


async def maintain_room(room: Room) -> None:
    """Advance one room and push its snapshot, isolating failures to that room.

    A raising room must never abort the maintenance loop: otherwise every other
    room silently stops ticking (clocks freeze) and stops broadcasting.
    """
    try:
        await manager.tick(room)
        await manager.broadcast(room)
    except asyncio.CancelledError:
        raise
    except Exception:
        LOGGER.exception("maintenance failed for room %s", room.id)


async def maintenance() -> None:
    while True:
        await asyncio.sleep(MAINTENANCE_INTERVAL_SECONDS)
        # Snapshot the rooms: cleanup() below may drop entries, and a raising
        # room must not prevent the remaining rooms from being serviced.
        for room in list(manager.rooms.values()):
            await maintain_room(room)
        try:
            await manager.cleanup()
        except asyncio.CancelledError:
            raise
        except Exception:
            LOGGER.exception("maintenance cleanup failed")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(maintenance())
    # 启动时把题库预加载进内存缓存（失败不阻塞启动，首个请求会重试并记录错误）。
    try:
        await asyncio.to_thread(load_puzzles)
    except Exception:
        LOGGER.exception("puzzle preload failed")
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(title="匈汉象棋 API", version=__version__, lifespan=lifespan)

# P0-1：按 IP 的滑动窗口限流（`XH_RATE_LIMIT_PER_MINUTE`，**默认 0 = 关闭**）。
# 这条曾存在于 1.6.0（台账 `AUDIT_v1.6.0_reaudit.md:156`），在 1.7.x 重构中被整段
# 删除，于是 `/api/auth/*` 与 `/api/rooms` 又变成可无限刷的匿名写端点。
# 必须挂在**应用构建期**（import 时）——`add_middleware` 在中间件栈建好之后再调用会抛
# `RuntimeError`，而栈在首个请求/启动时就固化了。
# 语义、取舍与已知风险见 `service/ratelimit.py` 顶部说明。
app.add_middleware(RateLimitMiddleware, limiter=LIMITER)
# 后添加的包在外层：SecurityHeaders → BodySizeLimit → GZip → RateLimit → 路由。
# 这样 413（请求体过大）与 429（限流）也会带安全头；GZip 在限流内侧压缩正常响应。
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(BodySizeLimitMiddleware, max_bytes=MAX_REQUEST_BYTES)
app.add_middleware(SecurityHeadersMiddleware)


@app.exception_handler(RequestValidationError)
async def _validation_as_400(request: Request, exc: RequestValidationError) -> JSONResponse:
    """请求体校验失败统一回 **400**（而不是 FastAPI 默认的 422），并给一句人话。

    为什么改：422 是个协议细节，客户端只看到"unprocessable"；而这里最常见的失败是
    **玩家名超长**（曾有人用 1MB 的名字让快照涨到 1.01MB）。要让人一眼知道改了哪里。
    顺带也避免"静默截断"——截断会让两个不同的名字撞成一个。
    """
    details = []
    for item in exc.errors():
        field = ".".join(str(part) for part in item.get("loc", ()) if part != "body")
        # pydantic v2 会把自定义 ValueError 的 msg 前缀成 "Value error, "；
        # 对客户端来说那是实现细节，去掉后才是人话。
        message = str(item.get("msg", "无效")).removeprefix("Value error, ")
        details.append(f"{field or '请求体'}：{message}")
    return JSONResponse(status_code=400, content={"detail": "；".join(details) or "请求参数无效"})


# 玩家名上限（**按码点**，pydantic 的 max_length 就是字符数）：
# 1MB 的名字曾让一次快照从 13KB 涨到 1.01MB，而它是**每 5 秒广播**的。
# 超长要 400 而不是截断 —— 截断会让两个不同的名字变成同一个。
MAX_PLAYER_NAME = 24

# 单帧上限（B-05）：正常消息都在 1 KB 量级，64 KB 留两个数量级余量。
MAX_FRAME_BYTES = 64 * 1024

# 对外档位：只接受 beginner / medium / hard（旧名 easy/expert/master 按别名归一）。
# 三个请求模型共用同一个类型 —— 否则"只改了其中一个模型、另一条路径仍能存 expert"
# 正是这次 D-2 要堵的漏洞。
PublicDifficulty = Annotated[Difficulty, BeforeValidator(as_public_difficulty)]


class CreateRoomRequest(BaseModel):
    profile_id: str = Field("web", alias="profileId")
    mode: str = "online"
    player_name: str = Field("玩家", alias="playerName", max_length=MAX_PLAYER_NAME)
    avatar_url: str = Field("", alias="avatarUrl", max_length=500)
    player_color: Color = Field(Color.RED, alias="playerColor")
    difficulty: PublicDifficulty = Difficulty(os.getenv("AI_DEFAULT_DIFFICULTY", "medium"))
    options: dict[str, object] = Field(default_factory=dict)
    initial_minutes: int = Field(DEFAULT_INITIAL_MINUTES, ge=1, le=180, alias="initialMinutes")
    language: str = "zh-CN"
    first_move: FirstMove = Field(FirstMove.RED, alias="firstMove")
    red_slots: list[str] | None = Field(None, alias="redSlots")
    black_slots: list[str] | None = Field(None, alias="blackSlots")
    taunts_enabled: bool = Field(True, alias="tauntsEnabled")
    # 走法语义版本（见 core/profiles.RULE_VERSION）。**必须声明**：缺省按 1 处理
    # （2.0.0 之前的所有构建都是 1），与服务器不一致就拒绝建房 —— 旧缓存网页
    # 正好走"没有这个字段"这条路，它必须被拦下，而不是开着房再在第三手报非法走棋。
    rule_version: int = Field(CLIENT_RULE_VERSION_ABSENT, alias="ruleVersion")
    model_config = {"populate_by_name": True}


class JoinRoomRequest(BaseModel):
    player_name: str = Field("玩家", alias="playerName", max_length=MAX_PLAYER_NAME)
    avatar_url: str = Field("", alias="avatarUrl", max_length=500)
    language: str = "zh-CN"
    rule_version: int = Field(CLIENT_RULE_VERSION_ABSENT, alias="ruleVersion")
    model_config = {"populate_by_name": True}


class ImportGameRequest(BaseModel):
    document: dict[str, Any]
    mode: str = "local"
    player_name: str = Field("玩家", alias="playerName", max_length=MAX_PLAYER_NAME)
    player_color: Color = Field(Color.RED, alias="playerColor")
    difficulty: PublicDifficulty = Difficulty.MEDIUM
    language: str = "zh-CN"
    model_config = {"populate_by_name": True}


MAX_CLOUD_TITLE = 80
MAX_ACCOUNT_DISPLAY_NAME = 32
MAX_PASSWORD_LENGTH = 256


class CredentialsRequest(BaseModel):
    username: str = Field(max_length=MAX_ACCOUNT_DISPLAY_NAME)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH)
    display_name: str = Field("", alias="displayName", max_length=MAX_ACCOUNT_DISPLAY_NAME)
    model_config = {"populate_by_name": True}


class PreferencesRequest(BaseModel):
    preferences: dict[str, object] = Field(default_factory=dict)

    @field_validator("preferences")
    @classmethod
    def _validate_preferences(cls, value: dict[str, object]) -> dict[str, object]:
        return sanitize_preferences(value, strict=True)


class ProfileRequest(BaseModel):
    display_name: str = Field(alias="displayName", min_length=1, max_length=32)
    avatar_url: str = Field("", alias="avatarUrl", max_length=500)
    model_config = {"populate_by_name": True}


class CloudGameRequest(BaseModel):
    document: dict[str, Any]
    title: str = Field("", max_length=MAX_CLOUD_TITLE)
    game_id: int | None = Field(None, alias="gameId")
    model_config = {"populate_by_name": True}


class FavoriteRequest(BaseModel):
    favorite: bool = True


class SpectateRequest(BaseModel):
    display_name: str = Field("观众", alias="displayName", max_length=MAX_PLAYER_NAME)
    model_config = {"populate_by_name": True}


class AnalyzeRequest(BaseModel):
    document: dict[str, Any]
    difficulty: PublicDifficulty = Difficulty.BEGINNER


SESSION_COOKIE = "xh_session"
SESSION_MAX_AGE = 30 * 24 * 3600


def bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "请先登录")
    return authorization[7:].strip()


def current_account(request: Request, authorization: str | None = None) -> tuple[Account, str]:
    """从 Bearer 头或旧 Web 的 HttpOnly 会话 Cookie 认证账号。

    桌面端/脚本继续用 ``Authorization: Bearer``；旧 Web 不再把令牌放进
    ``localStorage``（XSS 可直接读走），而是由浏览器自动携带 HttpOnly Cookie。
    同时提供时 Bearer 优先，避免旧客户端行为变化。
    """
    token = bearer_token(authorization) if authorization else request.cookies.get(SESSION_COOKIE, "")
    if not token:
        raise HTTPException(401, "请先登录")
    try:
        return accounts.authenticate(token), token
    except AccountError as exc:
        raise HTTPException(401, str(exc)) from exc


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "rooms": len(manager.rooms), "version": app.version}


@app.get("/api/profiles")
async def profiles() -> list[dict[str, Any]]:
    return [
        {
            "id": p.id,
            "title": p.title,
            "rows": p.rows,
            "cols": p.cols,
            "pieceTypes": sorted(t.value for t in p.enabled_piece_types),
            "pieceSlots": profile_slots(p, p.options),
            "archerStarPoints": [
                {"row": point.row, "col": point.col}
                for point in sorted(archer_star_points(p), key=lambda item: (item.row, item.col))
            ],
            # Mirrors Game.resurrect_pawn, which reads its home squares off
            # `profile.pieces` instead of a hard coded rank.
            "pawnHomeSquares": [{"row": spec.row, "col": spec.col} for spec in p.pieces if spec.type is PieceType.PAWN],
            "options": asdict(p.options),
            # 规则依赖：子键要成立必须先开启的上游键。三端 UI 用它把"上游关掉后
            # 必然无意义"的开关置灰，避免用户以为设了有用（引擎侧本来就有 and 守卫）。
            "optionDependencies": option_dependencies(),
            # 棋子 → 规则开关分组：三端设置页的分组都来自 core 这一份。
            # 与 optionDependencies 同层下发；老客户端忽略多出来的键即可。
            "pieceOptionGroups": piece_option_groups(),
            # 反向呈现的开关（存储 True = 削弱）：前端勾选状态要取反，
            # 保证"勾选 = 增强"这条约定在三端一致。
            "negatedOptions": sorted(NEGATED_OPTIONS),
            # 按钮**可达性**表（动作 → 必须开启的选项键）。与 optionDependencies
            # 同构但用途不同：那张管开关置灰，这张管按钮显隐（规则里没有就不出现）。
            "actionRequirements": action_requirements(),
            # 走法语义版本：前端建房/加入时**回传**同一个数，服务端不一致即拒
            # （见 rooms.py::_check_rule_version）。前端没有第二份常量可写错。
            "ruleVersion": RULE_VERSION,
        }
        for p in PROFILES.values()
    ]


def validate_rule_options(values: dict[str, object]) -> dict[str, object]:
    """兼容旧调用点的入口；唯一实现已上移到 ``core.profiles.validate_rule_options``。"""
    from xionghan_chess.core.profiles import validate_rule_options as _validate

    return _validate(values)


@app.post("/api/rooms")
async def create_room(request: CreateRoomRequest) -> dict[str, Any]:
    if request.mode not in {"online", "ai", "local"}:
        raise HTTPException(400, "mode must be online, ai or local")
    try:
        language = normalize_language(request.language)
        avatar_url = normalize_avatar(request.avatar_url)
        room, seat = await manager.create(
            request.profile_id,
            request.mode,
            request.player_name,
            request.player_color,
            request.difficulty,
            validate_rule_options(request.options),
            request.initial_minutes,
            language,
            {
                "firstMove": request.first_move.value,
                "redSlots": request.red_slots,
                "blackSlots": request.black_slots,
            },
            avatar_url,
            request.taunts_enabled,
            rule_version=request.rule_version,
        )
        if request.mode == "ai" and room.game.state.turn is not seat.color:
            await manager._play_ai(room)
        return {
            "roomId": room.id,
            "token": seat.token,
            "color": seat.color.value,
            "ruleVersion": RULE_VERSION,
            "snapshot": room.snapshot(seat.token),
        }
    except RuleVersionMismatch as exc:
        # 专用错误码：409（冲突）+ 明确的 `code`，让前端能把"版本不一致"
        # 和"参数写错了"分开处理（后者是 400）。
        raise HTTPException(
            409, {"code": "rule_version_mismatch", "message": str(exc), "serverRuleVersion": RULE_VERSION}
        ) from exc
    except (GameError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/rooms/import")
async def import_room(request: ImportGameRequest) -> dict[str, Any]:
    if request.mode not in {"ai", "local"}:
        raise HTTPException(400, "imported games support ai or local mode")
    try:
        language = normalize_language(request.language)
        game = game_from_content(request.document)
        room, seat = await manager.create_from_game(
            game,
            request.mode,
            request.player_name,
            request.player_color,
            request.difficulty,
            language,
        )
        if request.mode == "ai" and not room.game.state.finished and room.game.state.turn is not seat.color:
            await manager._play_ai(room)
        return {
            "roomId": room.id,
            "token": seat.token,
            "color": seat.color.value,
            "snapshot": room.snapshot(seat.token),
        }
    except (GameError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/rooms/{room_id}/join")
async def join_room(room_id: str, request: JoinRoomRequest) -> dict[str, Any]:
    try:
        room, seat = await manager.join(
            room_id.upper(),
            request.player_name,
            normalize_avatar(request.avatar_url),
            rule_version=request.rule_version,
        )
        async with room.lock:
            room.language = normalize_language(request.language)
            room.game.language = room.language
        await manager.broadcast(room)
        return {
            "roomId": room.id,
            "token": seat.token,
            "color": seat.color.value,
            "snapshot": room.snapshot(seat.token),
        }
    except RuleVersionMismatch as exc:
        raise HTTPException(
            409, {"code": "rule_version_mismatch", "message": str(exc), "serverRuleVersion": RULE_VERSION}
        ) from exc
    except GameError as exc:
        raise HTTPException(400, str(exc)) from exc


def _reject_query_token(request: Request) -> None:
    """query 里的 token 一律拒绝 —— 它会进访问日志、浏览器历史、Referer。

    不做兼容期：留一条兼容路径，等于把泄露渠道留着。
    """
    if request.query_params.get("token"):
        raise HTTPException(400, "token 请放请求头 X-Room-Token，不要放在 query string")


@app.get("/api/rooms/{room_id}")
async def room_state(
    room_id: str, request: Request, token: str | None = Header(None, alias="X-Room-Token")
) -> dict[str, Any]:
    _reject_query_token(request)
    try:
        return manager.require(room_id).snapshot(token)
    except GameError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/rooms/{room_id}/spectate")
async def spectate_room(room_id: str, request: SpectateRequest) -> dict[str, Any]:
    try:
        room, spectator = await manager.add_spectator(room_id.upper(), request.display_name)
        return {"roomId": room.id, "token": spectator.token, "snapshot": room.snapshot(spectator.token)}
    except GameError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/rooms/{room_id}/legal")
async def legal_moves(
    room_id: str, request: Request, row: int, col: int, token: str = Header(..., alias="X-Room-Token")
) -> dict[str, Any]:
    _reject_query_token(request)
    try:
        room = manager.require(room_id)
        seat = manager.seat_for(room, token)
        source = Position(row, col)
        piece = room.game.state.piece_at(source)
        controlled_color = room.game.state.turn if room.mode == "local" else seat.color
        if (
            room.game.state.paused
            or not piece
            or piece.color is not controlled_color
            or room.game.state.turn is not controlled_color
        ):
            return {"revision": room.revision, "moves": []}
        moves = [m for m in room.game.rules.legal_moves(room.game.state) if m.source == source]
        captures = {
            captured.position for move in moves for captured in room.game.rules.captured_by_move(room.game.state, move)
        }
        # 「落点可吃」与「这一步会吃掉某个子」是两件事，必须分开下发。
        # `captured_by_move` 给的是后者：三连吃子吃的是落点所在直线上的另一枚子
        # （away-from-target），那枚子不在任何落点上。前端若把整个 `captures`
        # 都画成"往这儿走就能吃"，红叉就落在棋子根本去不了的格子上 —— 用户报的
        # 「落点被标可吃、实际不许吃」正是这个。
        # `captures` 原样保留（棋子图谱等消费者按"受害者格"语义读它）。
        on_landing = {
            captured.position
            for move in moves
            for captured in room.game.rules.captured_by_move(room.game.state, move)
            if captured.position == move.target
        }
        return {
            "revision": room.revision,
            "moves": [{"row": m.target.row, "col": m.target.col} for m in moves],
            "captures": [{"row": pos.row, "col": pos.col} for pos in sorted(captures)],
            "capturesOnLanding": [{"row": pos.row, "col": pos.col} for pos in sorted(on_landing)],
            "capturesAway": [{"row": pos.row, "col": pos.col} for pos in sorted(captures - on_landing)],
        }
    except GameError as exc:
        raise HTTPException(403, str(exc)) from exc


AUTH_TIMEOUT_SECONDS = 5.0


async def _await_auth_token(websocket: WebSocket) -> str:
    """accept 之后读**首帧** `{"type": "auth", "token": ...}`，返回 token。

    为什么不把 token 放 query：它会进访问日志 / 浏览器历史 / Referer。
    为什么不放 `Sec-WebSocket-Protocol`：部分代理会剥掉该头，且浏览器兼容参差。
    首帧方案两端（web / Android WebView / 桌面）都是同一套代码。

    首帧非法、类型不对、或 5 秒内没来 → 直接 close(4401)，**不留半连接**。
    """
    await websocket.accept()
    try:
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=AUTH_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        await websocket.close(code=4401, reason="认证超时：首帧必须是 {type:auth, token:...}")
        raise WebSocketDisconnect(code=4401)
    except Exception:  # noqa: BLE001 - 对端直接断开
        raise WebSocketDisconnect(code=1006) from None
    try:
        message = json.loads(raw)
    except json.JSONDecodeError:
        await websocket.close(code=4401, reason="首帧不是合法 JSON")
        raise WebSocketDisconnect(code=4401)
    token = message.get("token") if isinstance(message, dict) else None
    if not isinstance(token, str) or not token:
        await websocket.close(code=4401, reason="首帧必须是 {type:auth, token:...}")
        raise WebSocketDisconnect(code=4401)
    return token


@app.websocket("/ws/{room_id}")
async def websocket_room(websocket: WebSocket, room_id: str) -> None:
    if websocket.query_params.get("token"):
        await websocket.accept()
        await websocket.close(code=4401, reason="token 请放在首帧 auth，不要放 query string")
        return
    token: str | None = None
    try:
        room = manager.require(room_id)
        token = await _await_auth_token(websocket)
        seat = await manager.connect(room, token, websocket, accepted=True)
        await manager.broadcast(room)
        while True:
            envelope = await receive_envelope(websocket)
            try:
                await manager.handle(room, seat, envelope)
            except (GameError, KeyError, TypeError, ValueError) as exc:
                await websocket.send_json(
                    Envelope(
                        type=MessageType.ERROR,
                        requestId=envelope.request_id,
                        revision=room.revision,
                        payload={"message": str(exc), "state": room.snapshot(token)},
                    ).wire()
                )
    except WebSocketDisconnect:
        if "room" in locals() and token:
            await manager.disconnect(room, token, websocket)
    except GameError as exc:
        await websocket.close(code=4403, reason=str(exc))


@app.websocket("/ws/{room_id}/spectate")
async def websocket_spectator(websocket: WebSocket, room_id: str) -> None:
    if websocket.query_params.get("token"):
        await websocket.accept()
        await websocket.close(code=4401, reason="token 请放在首帧 auth，不要放 query string")
        return
    token: str | None = None
    try:
        room = manager.require(room_id)
        token = await _await_auth_token(websocket)
        spectator = await manager.connect_spectator(room, token, websocket, accepted=True)
        while True:
            envelope = await receive_envelope(websocket)
            if envelope.type is not MessageType.CHAT:
                await websocket.send_json(
                    Envelope(
                        type=MessageType.ERROR,
                        requestId=envelope.request_id,
                        revision=room.revision,
                        payload={"message": "观战通道仅允许聊天"},
                    ).wire()
                )
                continue
            try:
                await manager.spectator_chat(room, spectator, str(envelope.payload.get("text", "")))
            except GameError as exc:
                await websocket.send_json(
                    Envelope(type=MessageType.ERROR, revision=room.revision, payload={"message": str(exc)}).wire()
                )
    except WebSocketDisconnect:
        if "room" in locals() and token:
            await manager.disconnect_spectator(room, token, websocket)
    except GameError as exc:
        await websocket.close(code=4403, reason=str(exc))


async def _reject_protocol(websocket: WebSocket, reason: str) -> None:
    """回一条协议错误帧，再关闭连接。

    "发得出去就发"：对端已经断掉时 `send_json` 会抛，这里吞掉——**关闭与清理不能因为
    发不出错误帧就跳过**（那正是审计里"连接断了但座位不清理"的成因）。
    """
    try:
        await websocket.send_json(Envelope(type=MessageType.ERROR, payload={"message": reason}).wire())
    except Exception:  # noqa: BLE001 - 对端已断属正常分支
        pass
    await websocket.close(code=1002, reason="Unsupported or invalid protocol message")


async def receive_envelope(websocket: WebSocket) -> Envelope:
    # `receive_json()` 对**非法 JSON** 抛的是 `json.JSONDecodeError`，不是 pydantic 的
    # `ValidationError` —— 以前它直接穿透出去，既不回错误帧，也不进 `except WebSocketDisconnect`
    # 的 `manager.disconnect()`，于是"连接断了但座位仍显示在线"。
    # 单帧体积上限：先收文本再判长，因为 `receive_json()` 不暴露原始长度。
    # 64 KB 的依据：正常消息（着法/聊天/心跳）都在 1 KB 量级，64 KB 留了两个数量级的余量，
    # 又足以在有人用 1 MB 帧打 DoS 时立刻断开。做成常量而不是配置项：
    # 这不是可调业务参数，调大只会放大风险。
    try:
        text = await websocket.receive_text()
    except Exception:  # noqa: BLE001 - 对端直接断开
        raise WebSocketDisconnect(code=1002) from None
    if len(text.encode("utf-8")) > MAX_FRAME_BYTES:
        await _reject_protocol(websocket, f"消息过大（上限 {MAX_FRAME_BYTES // 1024} KB）")
        raise WebSocketDisconnect(code=1002)
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        await _reject_protocol(websocket, "消息不是合法 JSON")
        raise WebSocketDisconnect(code=1002) from exc
    try:
        return Envelope.model_validate(raw)
    except ValidationError as exc:
        await _reject_protocol(websocket, "不支持的协议消息")
        raise WebSocketDisconnect(code=1002) from exc


@app.post("/api/auth/register")
async def register(credentials: CredentialsRequest, request: Request, response: Response) -> dict[str, Any]:
    try:
        account, token = await asyncio.to_thread(
            accounts.register, credentials.username, credentials.password, credentials.display_name
        )
        _set_session_cookie(response, request, token)
        return {"account": account.public(), "token": token, "preferences": accounts.preferences(account.id)}
    except AccountError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/auth/login")
async def login(credentials: CredentialsRequest, request: Request, response: Response) -> dict[str, Any]:
    try:
        account, token = await asyncio.to_thread(accounts.login, credentials.username, credentials.password)
        _set_session_cookie(response, request, token)
        return {"account": account.public(), "token": token, "preferences": accounts.preferences(account.id)}
    except AccountError as exc:
        raise HTTPException(401, str(exc)) from exc


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response, authorization: str | None = Header(None)) -> dict[str, Any]:
    _, token = current_account(request, authorization)
    await asyncio.to_thread(accounts.logout, token)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/me")
async def me(request: Request, authorization: str | None = Header(None)) -> dict[str, Any]:
    account, _ = current_account(request, authorization)
    return {"account": account.public(), "preferences": accounts.preferences(account.id)}


@app.put("/api/me/preferences")
async def save_cloud_preferences(
    payload: PreferencesRequest, request: Request, authorization: str | None = Header(None)
) -> dict[str, Any]:
    account, _ = current_account(request, authorization)
    try:
        return {"preferences": await asyncio.to_thread(accounts.save_preferences, account.id, payload.preferences)}
    except AccountError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.put("/api/me/profile")
async def save_profile(
    payload: ProfileRequest, request: Request, authorization: str | None = Header(None)
) -> dict[str, Any]:
    account, _ = current_account(request, authorization)
    try:
        updated = await asyncio.to_thread(accounts.update_profile, account.id, payload.display_name, payload.avatar_url)
        return {"account": updated.public()}
    except AccountError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/me/games")
async def cloud_games(
    request: Request, favorite: bool | None = None, authorization: str | None = Header(None)
) -> list[dict[str, Any]]:
    account, _ = current_account(request, authorization)
    return await asyncio.to_thread(accounts.list_games, account.id, favorite)


@app.post("/api/me/games")
async def save_cloud_game(
    payload: CloudGameRequest, request: Request, authorization: str | None = Header(None)
) -> dict[str, Any]:
    account, _ = current_account(request, authorization)
    try:
        game_from_document(payload.document)
        return await asyncio.to_thread(accounts.save_game, account.id, payload.document, payload.title, payload.game_id)
    except (AccountError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/me/games/{game_id}")
async def cloud_game(game_id: int, request: Request, authorization: str | None = Header(None)) -> dict[str, Any]:
    account, _ = current_account(request, authorization)
    try:
        return await asyncio.to_thread(accounts.get_game, account.id, game_id)
    except AccountError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.put("/api/me/games/{game_id}/favorite")
async def favorite_cloud_game(
    game_id: int, payload: FavoriteRequest, request: Request, authorization: str | None = Header(None)
) -> dict[str, Any]:
    account, _ = current_account(request, authorization)
    try:
        return await asyncio.to_thread(accounts.favorite_game, account.id, game_id, payload.favorite)
    except AccountError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.delete("/api/me/games/{game_id}")
async def delete_cloud_game(game_id: int, request: Request, authorization: str | None = Header(None)) -> dict[str, Any]:
    account, _ = current_account(request, authorization)
    await asyncio.to_thread(accounts.delete_game, account.id, game_id)
    return {"ok": True}


@app.post("/api/analysis")
async def analysis(request: AnalyzeRequest) -> dict[str, Any]:
    try:
        game = game_from_document(request.document)
        return await asyncio.to_thread(analyze_game, game, request.difficulty, ANALYSIS_PLY_CAP)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _check_puzzle_read_limit(request: Request) -> None:
    """题库只读接口的独立限流（审计 Q-06；env 可调，0 关闭）。"""
    limit = configured_puzzle_limit()
    if limit <= 0:
        return
    retry_after = PUZZLE_LIMITER.hit(f"puzzles:{client_key(request.scope)}", limit)
    if not retry_after:
        return
    raise HTTPException(
        status_code=429,
        detail=f"请求过于频繁（上限 {limit} 次/分钟），请 {retry_after} 秒后重试",
        headers={"Retry-After": str(retry_after)},
    )


@app.get("/api/daily")
async def daily_puzzle(request: Request, day: str | None = None) -> dict[str, Any]:
    """每日一题：**选题在服务端算**，前端只负责记"今天做没做"。

    为什么不在前端算：星期配方、基准日、桶内指针三件事必须与桌面端逐字一致，
    两处实现必然漂。`?day=` 只为测试与"补做昨天"留口子，正常调用不带。
    """
    _check_puzzle_read_limit(request)
    try:
        today = _date.fromisoformat(day) if day else _date.today()
    except ValueError as exc:
        raise HTTPException(400, "day 必须是 YYYY-MM-DD") from exc
    puzzle = daily_quiz.pick_daily(await asyncio.to_thread(load_puzzles), today)
    if puzzle is None:
        raise HTTPException(404, "题库为空")
    return {"day": today.isoformat(), "puzzle": puzzle.payload(reveal=True)}


@app.get("/api/version")
async def version() -> dict[str, Any]:
    """版本号给前端显示用 —— 页面里不再写死，免得升版本时只改了一半。"""
    return {"version": __version__}


@app.get("/api/puzzles")
async def puzzles(request: Request, difficulty: str | None = None) -> list[dict[str, Any]]:
    _check_puzzle_read_limit(request)
    items = await asyncio.to_thread(load_puzzles)
    if difficulty:
        items = [item for item in items if item.difficulty == difficulty]
    return [item.summary() for item in items]


@app.get("/api/puzzles/{puzzle_id}")
async def puzzle(puzzle_id: str, request: Request, reveal: bool = False) -> dict[str, Any]:
    _check_puzzle_read_limit(request)
    try:
        item = await asyncio.to_thread(puzzle_by_id, puzzle_id)
        return item.payload(reveal)
    except KeyError as exc:
        raise HTTPException(404, "习题不存在") from exc


if WEB_DIR.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")
    app.mount("/css", StaticFiles(directory=WEB_DIR / "css"), name="css")
    app.mount("/js", StaticFiles(directory=WEB_DIR / "js"), name="js")
    if LOCALES_DIR.exists():
        app.mount("/locales", StaticFiles(directory=LOCALES_DIR), name="locales")

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")


def _selector_loop_factory() -> asyncio.AbstractEventLoop:
    """Windows 下用 Selector 事件循环跑 uvicorn。

    不能靠 `asyncio.set_event_loop_policy()`：uvicorn 0.36+ 改为由
    `Server.run()` 显式传 `loop_factory` 给 `asyncio.Runner`，Runner 拿到显式
    factory 后不再查询全局 policy（见 uvicorn/_compat.py）。因此必须在
    `uvicorn.run(loop=...)` 这一层传，而不是设全局。
    """
    return asyncio.SelectorEventLoop()


def run() -> None:
    import uvicorn

    # 只为消掉 `_ProactorBasePipeTransport._call_connection_lost` +
    # `ConnectionResetError [WinError 10054]` 这类**连接清理回调**噪声：
    # Proactor 在连接被对端重置时会把清理异常抛进事件循环的异常处理器，
    # 但它不是业务错误。`service/` 内没有 create_subprocess*（Selector 不支持它），
    # 所以安全。
    # `loop` 不在内置 LOOP_FACTORIES 表里时，`Config.get_loop_factory()` 会
    # `import_from_string` 后**直接**当 factory 用（不传 `use_subprocess`），
    # 因此签名必须是 `() -> AbstractEventLoop`。
    uvicorn.run(
        "xionghan_chess.service.app:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        reload=False,
        loop="xionghan_chess.service.app:_selector_loop_factory",
    )


if __name__ == "__main__":
    run()
