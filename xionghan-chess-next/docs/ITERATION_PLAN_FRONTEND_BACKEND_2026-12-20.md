# 前后端审计与迭代升级计划（2026-12-20 · 2.3.0）

> 范围：FastAPI 服务端（`src/xionghan_chess/service/`）、静态联机前端（`web/`）与模块化 PWA 前端（`webapp/`）。
> 目标：先补**会导致线上旧代码/旧数据**的缓存缺陷，再补 HTTP 层的基础防护与传输效率；不触碰规则语义、不改变对局协议、不新增美术资源。

## 一、现状审计与建设性意见

| 优先级 | 位置 | 问题 | 影响 | 结论 |
|---|---|---|---|---|
| **P1** | `webapp/sw.js` | `fetch` 对**所有同源 GET** 采取 cache-first，且不排除 `/api/` | `/api/state` 等动态接口可能被 Service Worker 永久命中旧响应，联机棋局/账户信息出现「刷新也不更新」 | 本轮修复 |
| **P1** | `webapp/sw.js` | `CACHE = 'xh-web-v1'` 是常量，`ASSETS` 只有 16 项旧清单，漏掉 `net.js`、`ui/cloud.js`、`ui/daily.js`、`ui/star_hints.js`、`ui/training_progress.js`、`data/*.js` 等 9 个实际模块；页面导航也为 cache-first | 发布新版本后入口 HTML/JS 仍读旧缓存；首装离线壳缺模块 | 本轮修复 |
| **P1** | `src/xionghan_chess/service/app.py` | 所有 `/api/*` 响应没有 `Cache-Control: no-store` | 对局快照、云同步/账户接口可能被浏览器启发式缓存或中间代理缓存；含令牌/私有数据 | 本轮修复 |
| **P2** | `service/app.py` | 缺少通用安全响应头（`X-Content-Type-Options` / `X-Frame-Options` / `Referrer-Policy` / `Permissions-Policy`） | MIME 嗅探、点击劫持、Referer 泄漏缺少兜底 | 本轮修复 |
| **P2** | `service/app.py` | 没有 HTTP 压缩 | `web/index.html` 与 `/api/profiles`、云备份快照（自定义背景可到 ~2 MB）每次全量明文传输 | 本轮修复（GZip ≥ 1 KB） |
| **P2** | `service/app.py` | HTTP 请求体无上限（仅 WebSocket 帧有 64 KB 限制） | 匿名 POST 可塞超大 JSON，放大解析/内存开销；云备份快照含最大 ~1.9 MB 背景 data URL，故上限取 **8 MiB** 兼容正常同步 | 本轮修复（`Content-Length` 预检 → 413） |
| **P3** | `service/app.py` / `web/index.html` | 带 `?v=X.Y.Z` 的 CSS/JS 未声明长缓存，入口 HTML 未声明 `no-cache` 重新验证 | 版本化静态资源每次回源；HTML 可能被启发式缓存 | 本轮修复（`v=` 查询参数 → 1 年 immutable；`/`、`.html` → no-cache） |
| P3 | `webapp/sw.js` 安装时机 | 新 SW 需等下一次导航才接管；未加更新提示 | 用户已打开页面期间不会立刻换版本 | 本轮用 `skipWaiting + clients.claim` 缩短；完整「新版本请刷新」提示留作后续 |

### 不改动 / 明确不做

- 不改 `RULE_VERSION=3`、规则内核、AI 档位与对局协议（三端共用规则仍由既有门禁保护）。
- 不引入 CSP：当前内联模块脚本与运行时内联样式较多，硬加会误伤页面；需要单独盘点后再开。
- 不给 `XH_RATE_LIMIT_PER_MINUTE` 改默认值：仍保持默认关闭，属于部署策略。
- 不新增主题/美术资源，不改桌面端交互。

## 二、实施清单

1. **后端（`service/http_policy.py` + `service/app.py`）**
   - `SecurityHeadersMiddleware`（纯 ASGI）：统一安全响应头 + 缓存策略（`/api` → `no-store`，HTML → `no-cache`，`?v=` 静态资源 → `public, max-age=31536000, immutable`）。
   - `BodySizeLimitMiddleware`（纯 ASGI）：超 `MAX_REQUEST_BYTES = 8 MiB` 的 `Content-Length` 直接返回 413 JSON。
   - 挂载 `starlette.middleware.gzip.GZipMiddleware(minimum_size=1024)`。
   - 中间件顺序：`SecurityHeaders → BodySizeLimit → GZip → RateLimit → 路由`，保证 413/429 也带安全头。
2. **前端（`webapp/sw.js`）**
   - 缓存名改为 `xh-web-2.3.0`（跟随发布版本，由测试锁死）；`activate` 只清理 `xh-web-*` 旧缓存。
   - `fetch`：非同源/非 GET/带 Range 直接放行；`/api` 路径**完全绕过 Service Worker**；导航与 HTML 走 network-first（失败回退缓存外壳）；静态资源走 stale-while-revalidate。
   - 预缓存清单由测试对照 `webapp/` 实际文件全量校验，漏一个模块即红。
3. **版本与派生产物**
   - 版本 `2.2.3 → 2.3.0`，同步全部版本源（`__init__.py`、`web/index.html` 缓存号、`web/js/app.js`、`web/js/atlas.js`、`package.json`、`docker-compose.yml`、Android 工程与 welcome、`packaging/version_info.txt`）。
   - 按既定 S1–S6 顺序重建 webapp bundle、重生成规则 fixtures、同步 `.edgeone`。
4. **测试与文档**
   - 新增 `tests/test_service_http_policy.py`（安全头、缓存头、GZip、413、中间件挂载顺序）。
   - 新增 `tests/test_webapp_service_worker.py` + `webapp/tests/sw_probe.mjs`（Node 替身实跑 SW：API 绕过、导航 network-first、静态 SWR、离线回退、旧缓存清理、版本/CACHE 一致性、预缓存完整）。
   - 新增本计划与 `docs/CHANGELOG_2.3.0.md`，更新 `docs/README.md`、`docs/ARCHITECTURE.md` 对应说明。

## 三、验收门禁

- S1–S6 产物链：`gen_web_profiles --check` → `build_webapp_bundle` → `--check` → `gen_rule_fixtures --write` → `--check` → `webapp/tests/verify-*.mjs`。
- 主门禁：`pytest tests/ -m "not slow"`（基线 1819 passed / 22 skipped / 15 deselected）。
- 静态：`ruff`、`mypy`、`check_undefined_names.py`、`check_annotations.py`、`compileall`、`node --test web/js/state.test.cjs`、`node --check`、`desktop_smoke.py`。