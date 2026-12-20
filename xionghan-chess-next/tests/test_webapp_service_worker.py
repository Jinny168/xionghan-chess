"""PWA Service Worker 缓存策略守卫（webapp/sw.js）。

旧实现对所有同源 GET 走 cache-first 且不排除 `/api/`，缓存名恒定 `xh-web-v1`，
预缓存清单还漏了 11 个实际模块。这里用 Node 替身实跑 sw.js 锁住修复，并静态
校验缓存桶名跟随 `__version__`、预缓存清单覆盖全部真实前端文件。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from xionghan_chess import __version__

ROOT = Path(__file__).resolve().parents[1]
WEBAPP = ROOT / "webapp"


def _probe() -> dict[str, object]:
    node = subprocess.run(
        ["node", str(ROOT / "tests" / "sw_probe.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(node.stdout)


def test_service_worker_never_caches_api_and_uses_network_first_navigation() -> None:
    result = _probe()
    assert result["apiBypassed"] is True, "Service Worker 仍拦截了 /api 请求"
    assert result["apiFetchCalls"] == 0, "被绕过的 /api 请求不应由 SW 发起 fetch"
    assert result["rangeBypassed"] is True, "带 Range 的请求不应走缓存"
    assert result["crossOriginBypassed"] is True, "跨域请求不应由 SW 处理"
    assert result["navigationFresh"] is True, "导航请求没有走 network-first，可能继续返回旧 HTML"
    assert result["navigationOfflineFallback"] is True, "离线导航没有回退到缓存外壳"
    assert result["staticServedCached"] is True, "静态资源没有先返回缓存"
    assert result["staticRevalidated"] is True, "静态资源后台重验证完成后缓存没有更新"
    assert result["oldCacheDeleted"] is True, "activate 没有清理旧版 xh-web-* 缓存"
    assert result["unrelatedCacheKept"] is True, "activate 误删了非本应用的缓存"
    assert result["currentCacheKept"] is True, "activate 误删了当前版本缓存"


def test_cache_name_tracks_release_version_and_precache_is_complete() -> None:
    result = _probe()
    assert result["cacheName"] == f"xh-web-{__version__}", (
        "Service Worker 的 CACHE 名必须跟随 __version__，否则发版后旧缓存不会换桶"
    )
    assets = set(result["assets"])  # type: ignore[arg-type]
    expected = {
        "./",
        "./index.html",
        "./manifest.webmanifest",
        "./favicon.svg",
        "./css/app.css",
    }
    for path in (WEBAPP / "js").rglob("*.js"):
        rel = path.relative_to(WEBAPP).as_posix()
        expected.add(f"./{rel}")
    missing = sorted(expected - assets)
    assert not missing, f"Service Worker 预缓存清单漏了实际文件：{missing}"
    assert all(asset.startswith("./") for asset in assets), "预缓存清单应全部是同源相对路径"
