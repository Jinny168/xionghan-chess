# 更新日志 · 2.3.0（2026-12-20）

> 本轮主题：**前后端基础防护与离线缓存修复**。不触碰规则语义（`RULE_VERSION=3`）、对局协议与美术资源；三端共用规则仍由既有跨引擎对拍门禁锁定。

## 修复

- **PWA Service Worker 重写（`webapp/sw.js`）**
  - 旧实现拦截所有同源 GET 并走 cache-first，连 `/api/` 也被缓存，联机状态/账户接口可能永远读旧响应；现改为 `/api` 路径**完全绕过** Service Worker。
  - 页面导航与 HTML 改为 **network-first**（断网回退缓存外壳）；静态资源改为 **stale-while-revalidate**（先返回缓存、后台刷新）。
  - 缓存桶名由固定 `xh-web-v1` 改为跟随版本号的 `xh-web-2.3.0`；`activate` 只清理 `xh-web-*` 旧桶，不误删其他缓存。
  - 预缓存清单补齐到 25 项，覆盖 `webapp/js` 全部 20 个模块（原清单 16 项，漏 9 个模块）及 `index.html`/CSS/manifest/favicon/应用外壳。
  - 带 `Range` 头与跨域请求直接放行，不介入媒体分片或第三方资源。
- **API 禁止缓存（`src/xionghan_chess/service/http_policy.py` + `app.py`）**
  - 为 `/api`、`/api/*` 统一追加 `Cache-Control: no-store`，避免对局快照、云同步与账户接口被浏览器/代理缓存。

## 新增

- **全站安全响应头**：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`、`Permissions-Policy: camera=(), microphone=(), geolocation=()`；413/429 响应同样携带。
- **HTTP GZip 压缩**：`GZipMiddleware(minimum_size=1024)`，压缩入口 HTML 与大 JSON（`/api/profiles`、带背景图的云备份快照）。
- **HTTP 请求体上限**：`BodySizeLimitMiddleware` 在业务解析前预检 `Content-Length`，超过 **8 MiB** 返回 `413 {"detail": "请求体过大"}`（保留云备份 ~1.9 MB 自定义背景的余量）。
- **版本化静态资源长缓存**：带 `v=` 查询参数的静态资源返回 `Cache-Control: public, max-age=31536000, immutable`；`/` 与 `.html` 返回 `Cache-Control: no-cache`，确保发版后及时拿到新资源号。
- **中间件顺序**：`SecurityHeaders → BodySizeLimit → GZip → RateLimit → 路由`。

## 版本同步

- 版本号 `2.2.3 → 2.3.0`：`src/xionghan_chess/__init__.py`、`package.json`、`deploy/docker-compose.yml`、`android/XionghanChessAndroid.csproj`、`android/Resources/assets/offline/welcome.html`、`web/index.html`、`web/js/app.js`、`web/js/atlas.js`、`packaging/version_info.txt`（含数字元组 `(2, 3, 0, 0)`）。
- 按 S1–S6 链重建产物并重生成规则 fixtures；内层 README 修正上一轮遗留的版本展示（2.2.2 → 2.3.0）。

## 测试与文档

- 新增 `tests/test_service_http_policy.py`（7 条）：中间件挂载顺序、安全头、三档缓存策略、GZip 有/无、8 MiB 超限 413、中间件单元边界。
- 新增 `tests/test_webapp_service_worker.py` + `tests/sw_probe.mjs`（2 条）：Node 替身实跑 SW 验证 API 绕过 / 导航 network-first / 静态 SWR / 离线回退 / 旧缓存清理 / 版本桶名 / 预缓存完整性。
- 新增 `docs/ITERATION_PLAN_FRONTEND_BACKEND_2026-12-20.md`；更新 `docs/README.md`、`docs/ARCHITECTURE.md`、`README.md`。

## 验证结果

- 主门禁：`pytest tests/ -m "not slow"` → **1828 passed / 22 skipped / 15 deselected**（基线 1819 + 本轮 9 条新增）。
- 跨引擎对拍：389 局面 / 848 走子 / 23816 合法着法，95 条门禁全部通过。
- 静态与冒烟：`ruff`、`mypy`（27 源文件）、`check_undefined_names`、`check_annotations`（98.3%）、`compileall`、`node --test web/js/state.test.cjs`、`node --check`、`desktop_smoke` 全部通过。
- 产物链：S1–S6 全链通过。