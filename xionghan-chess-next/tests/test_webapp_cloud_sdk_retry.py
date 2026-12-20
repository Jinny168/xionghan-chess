"""云同步 SDK 加载失败的缓存复位守卫（AUDIT_2.2.2_2026-12-20 A-03）。

`webapp/js/ui/cloud.js` 的 `loadSdk` 原先把 rejected promise 永久缓存在 `sdkPromise`：
首次加载遇断网/CDN 不可达后，恢复网络再点「云同步」仍立刻失败，直到整页刷新。
本文件用 Node 替身真跑 `getCloud()` 两次（先失败、后成功），并断言失效 script 被移除。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cloud_sdk_failure_is_retryable() -> None:
    node = subprocess.run(
        ["node", str(ROOT / "tests" / "cloud_sdk_probe.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    result = json.loads(node.stdout)
    assert result["firstError"] == "sdk-load-failed"
    assert result["secondError"] is None, "首次 SDK 加载失败后第二次仍被缓存的 rejected promise 挡住"
    assert result["secondKind"] == "stub-cloud", "第二次没有真正重建 script 并拿到 SDK"
    assert result["attempts"] == 2, "失败后没有发起第二次加载尝试"
    assert result["firstRemoved"] is True, "失效的 <script> 标签没有从 head 移除"


def test_cloud_js_has_single_sdk_promise_reset_path() -> None:
    source = (ROOT / "webapp" / "js" / "ui" / "cloud.js").read_text(encoding="utf-8")
    body = source.split("function loadSdk()", 1)[1].split("\nexport async function getCloud", 1)[0]
    assert "sdkPromise === wrapped" in body and "sdkPromise = null" in body
    assert "script.remove?.()" in body
