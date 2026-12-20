#!/usr/bin/env python3
"""单一版本源同步/校验脚本（审计 Q-13）。

唯一事实来源：``src/xionghan_chess/__init__.py`` 里的 ``__version__``。
所有需要随版本变化的派生物（package.json、docker-compose、Android csproj/离线大厅、
PyInstaller version_info、旧 Web cache-buster、webapp Service Worker 缓存名、README
当前版本声明与 HTTP 缓存策略注释）都集中在这里生成/校验，避免再次出现人工漏改。

用法::

    python scripts/sync_version.py --check   # 只校验，不一致退出 1（CI 门禁）
    python scripts/sync_version.py --write   # 按 __version__ 写回所有派生物
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_SOURCE = ROOT / "src" / "xionghan_chess" / "__init__.py"
VERSION_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.MULTILINE)


def read_version() -> str:
    match = VERSION_RE.search(VERSION_SOURCE.read_text(encoding="utf-8"))
    if not match:
        raise SystemExit(f"无法从 {VERSION_SOURCE} 读取 __version__")
    return match.group(1)


def _numeric_version(version: str) -> tuple[int, int, int, int]:
    core = version.split("-", 1)[0].split("+", 1)[0]
    parts = [int(part) for part in core.split(".")]
    if len(parts) == 3:
        parts.append(0)
    if len(parts) != 4:
        raise SystemExit(f"版本号必须是 x.y.z 或 x.y.z.w：{version!r}")
    return parts[0], parts[1], parts[2], parts[3]


def _sub(pattern: str, replacement: str, *, expect: int = 1) -> Callable[[str, str], str]:
    def transform(text: str, version: str) -> str:
        updated, count = re.subn(pattern, replacement.format(version=version), text, flags=re.MULTILINE)
        if count < expect:
            raise SystemExit(f"版本同步模式未命中（期望至少 {expect} 次，实际 {count} 次）：{pattern}")
        return updated

    return transform


def _packaging_version_info(text: str, version: str) -> str:
    major, minor, patch, build = _numeric_version(version)
    replacements = (
        (r"(filevers=\()\d+,\s*\d+,\s*\d+,\s*\d+(\))", f"\\g<1>{major}, {minor}, {patch}, {build}\\g<2>"),
        (r"(prodvers=\()\d+,\s*\d+,\s*\d+,\s*\d+(\))", f"\\g<1>{major}, {minor}, {patch}, {build}\\g<2>"),
        (r"(FileDescription', '匈汉象棋 )[^']+( 桌面版')", f"\\g<1>{version}\\g<2>"),
        (r"(FileVersion', ')[^']+(')", f"\\g<1>{version}.{build}\\g<2>"),
        (r"(OriginalFilename', '匈漢象棋-)[^']+(-桌面版\.exe')", f"\\g<1>{version}\\g<2>"),
        (r"(ProductVersion', ')[^']+(')", f"\\g<1>{version}.{build}\\g<2>"),
    )
    for pattern, replacement in replacements:
        text, count = re.subn(pattern, replacement, text, flags=re.MULTILINE)
        if count < 1:
            raise SystemExit(f"version_info.txt 同步模式未命中：{pattern}")
    return text


SURFACES: list[tuple[str, str, Callable[[str, str], str]]] = [
    ("package.json", "package.json version", _sub(r'("version"\s*:\s*")[^"]+(")', "\\g<1>{version}\\g<2>")),
    (
        "deploy/docker-compose.yml",
        "docker image tag",
        _sub(r"(image:\s*xionghan-chess:)[^\s]+", "\\g<1>{version}"),
    ),
    (
        "android/XionghanChessAndroid.csproj",
        "Android ApplicationDisplayVersion",
        _sub(r"(<ApplicationDisplayVersion>)[^<]+(</ApplicationDisplayVersion>)", "\\g<1>{version}\\g<2>"),
    ),
    (
        "android/Resources/assets/offline/welcome.html",
        "Android 离线大厅副标题",
        _sub(r"(大厅 · v)[^<\n]+", "\\g<1>{version}"),
    ),
    ("packaging/version_info.txt", "Windows 版本资源", _packaging_version_info),
    ("web/index.html", "旧 Web 静态资源 cache-buster", _sub(r"(\?v=)[^\"']+", "\\g<1>{version}")),
    ("web/js/app.js", "旧 Web app.js 的 i18n cache-buster", _sub(r"(i18n\.js\?v=)[^\"']+", "\\g<1>{version}")),
    ("web/js/atlas.js", "旧 Web atlas.js 的 i18n cache-buster", _sub(r"(i18n\.js\?v=)[^\"']+", "\\g<1>{version}")),
    ("webapp/sw.js", "webapp Service Worker 缓存名", _sub(r"(const CACHE = 'xh-web-)[^']+(')", "\\g<1>{version}\\g<2>")),
    ("README.md", "README 当前版本", _sub(r"(- \*\*当前版本\*\*：)[^（\n]+", "\\g<1>{version}")),
    (
        "src/xionghan_chess/service/http_policy.py",
        "HTTP 缓存策略 docstring 示例版本",
        _sub(r"(``app\.css\?v=)[^`]+(``)", "\\g<1>{version}\\g<2>"),
    ),
    (
        "src/xionghan_chess/service/http_policy.py",
        "HTTP 缓存策略 docstring 示例版本（js）",
        _sub(r"(``app\.js\?v=)[^`]+(``)", "\\g<1>{version}\\g<2>"),
    ),
]


def collect_changes(version: str) -> list[tuple[Path, str, str, str]]:
    """返回 [(path, label, before, after)]；只对内容有变化的文件记录。

    同一文件可登记多条变换（如 http_policy.py 的 css/js 注释），这里按文件串行
    叠加后再提交，避免后一条变换基于旧内容覆盖前一条结果。
    """
    originals: dict[Path, str] = {}
    current: dict[Path, str] = {}
    labels: dict[Path, list[str]] = {}
    for relative, label, transform in SURFACES:
        path = ROOT / relative
        if not path.is_file():
            raise SystemExit(f"版本同步目标不存在：{relative}")
        if path not in current:
            text = path.read_bytes().decode("utf-8")
            originals[path] = text
            current[path] = text
        current[path] = transform(current[path], version)
        labels.setdefault(path, []).append(label)
    return [
        (path, "、".join(labels[path]), originals[path], after)
        for path, after in current.items()
        if originals[path] != after
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步/校验 Xionghan Chess 版本派生位置")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="只校验，发现漂移退出 1")
    group.add_argument("--write", action="store_true", help="按 __version__ 写回所有派生物")
    args = parser.parse_args(argv)

    version = read_version()
    changes = collect_changes(version)
    if args.write:
        if not changes:
            print(f"[sync_version] {version} 已是同步状态")
            return 0
        for path, label, _before, after in changes:
            path.write_bytes(after.encode("utf-8"))
            print(f"[sync_version] 已更新 {path.relative_to(ROOT)}（{label}）")
        return 0
    if changes:
        print(f"[sync_version] 版本源为 {version}，以下位置不一致：", file=sys.stderr)
        for path, label, _before, _after in changes:
            print(f"  - {path.relative_to(ROOT)}（{label}）", file=sys.stderr)
        print("运行 `python scripts/sync_version.py --write` 同步。", file=sys.stderr)
        return 1
    print(f"[sync_version] {version} 全部派生物一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
