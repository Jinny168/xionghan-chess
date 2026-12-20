from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from xionghan_chess.core.avatars import normalize_avatar
from xionghan_chess.core.preferences import PreferenceError, sanitize_preferences


class AccountError(ValueError):
    pass


MAX_PASSWORD_LENGTH = 256
MAX_CLOUD_TITLE_LENGTH = 80


@dataclass(frozen=True, slots=True)
class Account:
    id: int
    username: str
    display_name: str
    avatar_url: str
    created_at: int

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "username": self.username,
            "displayName": self.display_name,
            "avatarUrl": self.avatar_url,
            "createdAt": self.created_at,
        }


class AccountStore:
    def __init__(self, path: str | Path | None = None):
        default_root = Path(os.getenv("XIONGHAN_DATA_DIR", Path.home() / ".xionghan-chess"))
        self.path = Path(path) if path else default_root / "cloud.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    preferences TEXT NOT NULL DEFAULT '{}',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions(
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cloud_games(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    document TEXT NOT NULL,
                    favorite INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cloud_games_user_updated
                    ON cloud_games(user_id, updated_at DESC);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(users)")}
            if "avatar_url" not in columns:
                db.execute("ALTER TABLE users ADD COLUMN avatar_url TEXT NOT NULL DEFAULT ''")

    def register(self, username: str, password: str, display_name: str = "") -> tuple[Account, str]:
        username = username.strip()
        if not (3 <= len(username) <= 32) or not all(ch.isalnum() or ch in "_-" for ch in username):
            raise AccountError("用户名须为 3-32 位字母、数字、下划线或连字符")
        if len(password) < 8:
            raise AccountError("密码至少需要 8 个字符")
        if len(password) > MAX_PASSWORD_LENGTH:
            raise AccountError(f"密码不能超过 {MAX_PASSWORD_LENGTH} 个字符")
        display_name = display_name.strip() or username
        if len(display_name) > 32:
            raise AccountError("显示名称须为 1-32 个字符")
        salt = secrets.token_hex(16)
        password_hash = self._password_hash(password, salt)
        now = int(time.time())
        try:
            with self._lock, self.connect() as db:
                cursor = db.execute(
                    "INSERT INTO users(username,display_name,password_hash,salt,created_at) VALUES(?,?,?,?,?)",
                    (username, display_name, password_hash, salt, now),
                )
                # 不变式：sqlite3 的 `lastrowid` 标注是 `int | None`（对非 INSERT 语句
                # 才可能是 None），这条 INSERT 成功返回时必有自增主键。用 assert 表达，
                # 而不是 `or 0` —— 真的拿到 None 时应当立刻炸，不该静默写出 id=0 的账号。
                row_id = cursor.lastrowid
                assert row_id is not None, "INSERT users 未返回自增主键"
                account = Account(int(row_id), username, display_name, "", now)
        except sqlite3.IntegrityError as exc:
            raise AccountError("用户名已存在") from exc
        return account, self._create_session(account.id)

    def login(self, username: str, password: str) -> tuple[Account, str]:
        if len(password) > MAX_PASSWORD_LENGTH:
            raise AccountError("用户名或密码错误")
        with self.connect() as db:
            row = db.execute("SELECT * FROM users WHERE username=?", (username.strip(),)).fetchone()
        if row is None or not hmac.compare_digest(row["password_hash"], self._password_hash(password, row["salt"])):
            raise AccountError("用户名或密码错误")
        account = self._account(row)
        return account, self._create_session(account.id)

    def authenticate(self, token: str) -> Account:
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self.connect() as db:
            row = db.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?",
                (digest, int(time.time())),
            ).fetchone()
        if row is None:
            raise AccountError("登录已过期，请重新登录")
        return self._account(row)

    def logout(self, token: str) -> None:
        with self._lock, self.connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    def preferences(self, user_id: int) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT preferences FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            return {}
        try:
            raw = json.loads(row[0])
        except (TypeError, json.JSONDecodeError):
            return {}
        # 旧库可能存过任意 JSON：读出时同样按白名单收敛，避免脏键流向客户端。
        return sanitize_preferences(raw, strict=False)

    def save_preferences(self, user_id: int, preferences: dict[str, Any]) -> dict[str, Any]:
        # 存储入口再做一次校验：不只是 HTTP 层，脚本/旧调用点也不能写入垃圾键。
        try:
            clean = sanitize_preferences(preferences, strict=True)
        except PreferenceError as exc:
            raise AccountError(str(exc)) from exc
        with self._lock, self.connect() as db:
            row = db.execute("SELECT preferences FROM users WHERE id=?", (user_id,)).fetchone()
            try:
                current = sanitize_preferences(json.loads(row[0]) if row and row[0] else {}, strict=False)
            except (TypeError, json.JSONDecodeError):
                current = {}
            current.update(clean)
            encoded = json.dumps(current, ensure_ascii=False)
            db.execute("UPDATE users SET preferences=? WHERE id=?", (encoded, user_id))
        return current

    def update_profile(self, user_id: int, display_name: str, avatar_url: str) -> Account:
        display_name = display_name.strip()
        try:
            avatar_url = normalize_avatar(avatar_url)
        except ValueError as exc:
            raise AccountError(str(exc)) from exc
        if not (1 <= len(display_name) <= 32):
            raise AccountError("显示名称须为 1-32 个字符")
        with self._lock, self.connect() as db:
            db.execute("UPDATE users SET display_name=?,avatar_url=? WHERE id=?", (display_name, avatar_url, user_id))
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise AccountError("账号不存在")
        return self._account(row)

    def list_games(self, user_id: int, favorite: bool | None = None) -> list[dict[str, Any]]:
        query = "SELECT id,title,favorite,created_at,updated_at FROM cloud_games WHERE user_id=?"
        params: list[Any] = [user_id]
        if favorite is not None:
            query += " AND favorite=?"
            params.append(int(favorite))
        query += " ORDER BY updated_at DESC"
        with self.connect() as db:
            rows = db.execute(query, params).fetchall()
        return [self._game_summary(row) for row in rows]

    def save_game(
        self, user_id: int, document: dict[str, Any], title: str = "", game_id: int | None = None
    ) -> dict[str, Any]:
        title = title.strip() or "匈汉棋局"
        if len(title) > MAX_CLOUD_TITLE_LENGTH:
            raise AccountError(f"棋局标题不能超过 {MAX_CLOUD_TITLE_LENGTH} 个字符")
        encoded = json.dumps(document, ensure_ascii=False)
        now = int(time.time())
        # 落库后的 id 单独用一个已确定非 None 的局部量承接：形参 `game_id` 是
        # `int | None`（None = 新建），而 `cursor.lastrowid` 的标注同样是
        # `int | None`，两者混用会让下面的 `get_game(user_id, ...)` 收不窄。
        saved_id: int
        with self._lock, self.connect() as db:
            if game_id is None:
                cursor = db.execute(
                    "INSERT INTO cloud_games(user_id,title,document,created_at,updated_at) VALUES(?,?,?,?,?)",
                    (user_id, title, encoded, now, now),
                )
                row_id = cursor.lastrowid
                assert row_id is not None, "INSERT cloud_games 未返回自增主键"
                saved_id = int(row_id)
            else:
                cursor = db.execute(
                    "UPDATE cloud_games SET title=?,document=?,updated_at=? WHERE id=? AND user_id=?",
                    (title, encoded, now, game_id, user_id),
                )
                if not cursor.rowcount:
                    raise AccountError("云端棋局不存在")
                saved_id = game_id
        return self.get_game(user_id, saved_id)

    def get_game(self, user_id: int, game_id: int) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT * FROM cloud_games WHERE id=? AND user_id=?", (game_id, user_id)).fetchone()
        if row is None:
            raise AccountError("云端棋局不存在")
        return self._game_summary(row) | {"document": json.loads(row["document"])}

    def favorite_game(self, user_id: int, game_id: int, favorite: bool) -> dict[str, Any]:
        with self._lock, self.connect() as db:
            cursor = db.execute(
                "UPDATE cloud_games SET favorite=?,updated_at=? WHERE id=? AND user_id=?",
                (int(favorite), int(time.time()), game_id, user_id),
            )
            if not cursor.rowcount:
                raise AccountError("云端棋局不存在")
        return self.get_game(user_id, game_id)

    def delete_game(self, user_id: int, game_id: int) -> None:
        with self._lock, self.connect() as db:
            db.execute("DELETE FROM cloud_games WHERE id=? AND user_id=?", (game_id, user_id))

    def _create_session(self, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        with self._lock, self.connect() as db:
            db.execute("DELETE FROM sessions WHERE expires_at<=?", (int(time.time()),))
            db.execute(
                "INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
                (digest, user_id, int(time.time()) + 30 * 24 * 3600),
            )
        return token

    @staticmethod
    def _password_hash(password: str, salt: str) -> str:
        return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310_000).hex()

    @staticmethod
    def _account(row: sqlite3.Row) -> Account:
        return Account(
            int(row["id"]),
            str(row["username"]),
            str(row["display_name"]),
            str(row["avatar_url"] or ""),
            int(row["created_at"]),
        )

    @staticmethod
    def _game_summary(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "title": str(row["title"]),
            "favorite": bool(row["favorite"]),
            "createdAt": int(row["created_at"]),
            "updatedAt": int(row["updated_at"]),
        }
