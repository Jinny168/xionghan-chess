"""桌面端本地 JSON/文本持久化的原子写盘与备份恢复（审计 Q-08）。

写盘路径统一为：同目录临时文件 → flush + fsync → （可选）把旧文件原子复制为
`.bak` → `os.replace` 替换目标。任何一步失败都会清理临时文件且保留旧文件，
避免进程被杀/磁盘满留下截断 JSON。

读取时若主文件缺失/损坏，则尝试 `.bak`；调用方负责记录告警，需要时可把恢复
后的内容写回主文件（保留 `.bak` 不覆盖）。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def backup_path(path: str | Path) -> Path:
    target = Path(path)
    return target.with_name(target.name + ".bak")


def _atomic_copy(source: Path, target: Path) -> None:
    payload = source.read_bytes()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def atomic_write_text(path: str | Path, content: str, *, backup: bool = True, encoding: str = "utf-8") -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if backup and target.exists():
            _atomic_copy(target, backup_path(target))
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_text_with_backup(path: str | Path, *, encoding: str = "utf-8") -> tuple[str, bool]:
    """读取文本；主文件 OSError/解码失败时尝试 `.bak`。返回 (文本, 是否来自备份)。"""
    target = Path(path)
    last_error: Exception | None = None
    for candidate, is_backup in ((target, False), (backup_path(target), True)):
        try:
            return candidate.read_text(encoding=encoding), is_backup
        except (OSError, UnicodeDecodeError) as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise FileNotFoundError(str(target))


def read_json_with_backup(path: str | Path) -> tuple[Any, bool]:
    """读取 JSON；主文件缺失/坏 JSON 时尝试 `.bak`。返回 (数据, 是否来自备份)。"""
    target = Path(path)
    last_error: Exception | None = None
    for candidate, is_backup in ((target, False), (backup_path(target), True)):
        if not candidate.is_file():
            if last_error is None:
                last_error = FileNotFoundError(str(candidate))
            continue
        try:
            return json.loads(candidate.read_text(encoding="utf-8")), is_backup
        except (OSError, UnicodeDecodeError, ValueError, TypeError) as exc:
            last_error = exc
    if last_error is not None:
        raise last_error
    raise FileNotFoundError(str(target))
