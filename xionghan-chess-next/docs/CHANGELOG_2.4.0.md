# 更新日志 · 2.4.0（2026-12-20）

> 本轮主题：**代码质量审计整改（B0 安全 P1 → B1 边界可靠性 P2 → B2 质量债 P3）**。
> 不触碰规则语义（`RULE_VERSION=3`）、AI 参数、题库数据与美术资源；三端规则一致性仍由既有跨引擎对拍门禁锁定。
> 审计依据：[AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md](AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md) / 整改计划：[ITERATION_PLAN_CODE_QUALITY_2026-12-20.md](ITERATION_PLAN_CODE_QUALITY_2026-12-20.md)。

## 安全（B0 · P1）

- **Q-01 旧 Web 存储型 DOM XSS 与令牌暴露**
  - `web/js/app.js` 新增全局 `esc()` 输出编码，棋谱记谱/云端标题/分析着法/训练题面等插值点统一转义；`renderAnalysis` 内部保留自包含 `esc` 以兼容既有 Node DOM 探针。
  - 移除 `localStorage` 中的 `xh-auth-token` 与 `Authorization` 请求头；旧 Web 改用服务端 **HttpOnly + SameSite=Lax** 的 `xh_session` Cookie（HTTPS 下自动 `Secure`），桌面/脚本仍兼容 Bearer。
  - 登录退出会清除 Cookie 与会话；旧钥匙串只做一次性清理。
- **Q-02 `online/server.mjs` 鉴权与资源边界**
  - 房间签发不可预测的 `seatToken`（24 字节随机），`/api/state`、`/api/move`、`/api/resign` 必须携带 `X-Seat-Token`，服务端由 token 推导颜色，不再信任请求体 `color`。
  - 房码改用 `crypto.randomInt`；新增房间上限（默认 2000，`ONLINE_MAX_ROOMS`）、按 IP 创建限流（默认 30/min）、请求体 64 KB 上限、严格走子结构校验、错误统一 JSON。
  - 修复长轮询等待者永不清理：`waiters` 改 `Set`，超时/唤醒时清理并 `clearTimeout`；`/api/health` 暴露 `waiters` 计数。
  - CORS 改为允许列表（`ONLINE_ALLOWED_ORIGINS` 可配；默认同 host 或 localhost/127.0.0.1/::1），不再 `*`；未捕获异常记录后关闭进程，新增 SIGINT/SIGTERM 优雅退出。
  - `webapp/js/net.js` + `webapp/js/ui/app.js` 同步携带座位 token 的协议；错误 401/403/404/410 统一退出房间。
- **Q-03 房间重开 options 严格校验**
  - 新增 `core.profiles.validate_rule_options()`；房间本地重开与联机重开应答（`accept=True`）先校验再改房间状态，坏值返回错误帧且不消费 pending。
  - 桌面配置与棋谱导入复用同一校验；旧别名（如 `pawn_promotion_enabled`）翻译为当前字段后校验。

## 边界与可靠性（B1 · P2）

- **Q-04 存档结构完整性**：`core.storage.game_from_document` 增加唯一坐标/唯一棋子 ID/双方各一枚王/棋子数 64/历史 2000 步/记谱 500 字/复盘 512 步上限；畸形嵌套字段统一转 `UnsupportedSaveError`；选项经严格类型校验，未知旧键丢弃不破坏旧档。
- **Q-05 API 字段长度与偏好白名单**：账号名/密码/显示名/观战名/云棋谱标题设上限（32/256/32/24/80）；新增共享 `core/preferences.py`（键白名单、类型/枚举/数值范围、4096 字节上限），`/api/me/preferences` 与 `AccountStore` 双层校验。
- **Q-06 题库缓存与事件循环**：`core.puzzles` 按路径+mtime+大小缓存解析结果并建 `by_id` 索引；`/api/daily`、`/api/puzzles*` 用 `asyncio.to_thread` 卸载并在 lifespan 预加载；题库只读接口增加独立限流（默认 120/min，`XH_PUZZLE_RATE_LIMIT_PER_MINUTE`，0 关闭），不影响 `/api/health` 等 GET。
- **Q-07 桌面配置与云偏好**：`load_config` 用严格 `validate_rule_options` 逐项收敛 `rule_options` 坏值；云同步仅接受白名单/映射后的偏好键，未映射键（尤其 `rule_options`）不再覆盖本地配置。
- **Q-08 原子写盘与备份恢复**：新增 `desktop/atomic.py`（同目录临时文件 + fsync + `os.replace`，覆盖前原子备份 `.bak`）；桌面配置、棋局、统计、自定义题库全部切换；主档损坏自动尝试 `.bak` 并告警/修复主档。
- **Q-09 Android WebView 加固**：`allowBackup=false`、全局关闭明文（仅 `network_security_config` 放行 10.0.2.2/127.0.0.1/localhost）、`MixedContentMode.NeverAllow`、关闭任意文件/内容访问；JS Bridge 仅在可信页面（离线资产或服务器同源）注入，Bridge 方法二次校验当前页面可信；拦截外链仅用系统浏览器打开 HTTP(S)，非 HTTPS 服务地址默认拒绝。
- **Q-10 运行时测试**：新增真实子进程 `online/server.mjs` HTTP 集成测试（座位 token、越权、房满、房间上限、等待者清理、CORS、非法 JSON）；旧 Web 恶意记谱 DOM 探针；`webapp/js/net.js` Node 运行时探针。

## 质量债（B2 · P3）

- **Q-11 热点拆分（已全部落地）**
  - `core/benchmark.py`：`benchmark_match` 拆为 `_play_benchmark_game` + `_summarize_benchmark`。
  - `core/ai.py`：`_search` 拆出 `_probe_transposition`、`_try_null_move_cutoff`、`_search_children`，节点预算/置换表/LMR/空着裁剪行为不变。
  - `core/mcts.py`：`choose_move` 拆出 `_root_candidates`、`_has_budget`、`_run_simulation`，时间盒与取消语义不变。
  - `desktop/ui/dialogs.py`：`SettingsDialog.__init__` 拆为控件创建（`_create_*_controls`）与标签页构建（`_build_*_tab` / `_build_rule_page`）。
  - `desktop/app.py`：`MainWindow._build` 拆为菜单/棋盘/侧栏构建方法；`_judge_puzzle` 拆为 `_reject_puzzle_move` / `_finish_puzzle` / `_play_puzzle_reply`；`account_sync` 拆为 `_account_login` / `_account_action` 及资料、上传、偏好、云端棋谱四个子流程。
  - 旧 Web `web/js/app.js` 的单行紧凑写法**确认为刻意约定**（40+ 条源码守卫按文本/单行正则抽取函数与片段）；本轮不整体重排，避免无功能收益的大规模测试改写。
- **Q-12 清理孤儿 helper**：删除 `core/daily.py:yesterday_of`、`desktop/ui/piece_assets.py:disk_radius/cached_count`。
- **Q-13 版本源自动同步**：新增 `scripts/sync_version.py --check/--write`，以 `__version__` 为唯一来源同步/校验 package.json、docker-compose、Android csproj/离线大厅、PyInstaller version_info、旧 Web cache-buster、webapp SW 缓存名、README 当前版本与 HTTP 策略注释；版本号升至 **2.4.0**。
- **Q-14 文档漂移收口**：`requirements.txt` 去掉 v1.5.0 残留；`webapp/README.md` 更新单文件体积；`docs/KNOWN_ISSUES.md` 移除已闭环条目并归档至 `docs/archive/KNOWN_ISSUES_CLOSED_2026-12-20.md`。

## 测试与验证

- 新增 `tests/test_audit_b0_security.py`、`tests/test_audit_b1_hardening.py`、`tests/test_audit_b2_quality.py`；`tests/test_service_http_policy.py` 的版本查询参数改为读取 `__version__`。
- 桌面端新增的备份恢复/读取告警日志统一走 `dl()/dlf()` 并补齐英文字典，保证桌面文案英文覆盖守卫全绿。
- 主门禁：`pytest tests/ -m "not slow"` → **1857 passed / 22 skipped / 15 deselected**。
- 静态门禁：`ruff check .`、`mypy`（core+service strict，28 source files）、`check_undefined_names.py`、`check_annotations.py`（98.3%）、`compileall`、`node --check`、`sync_version.py --check` 全通过。
- 产物链：S1–S6 按序重建 + 校验通过（`gen_web_profiles` / `build_webapp_bundle` / `gen_rule_fixtures` / `verify-rules` / `--selftest` / `verify-movegen` / `verify-position-key` / `verify-bundle`）；`scripts/desktop_smoke.py` offscreen 冒烟 `DESKTOP_SMOKE_OK`。
- 限制：Android C#/APK 构建未在本机执行（仅静态守卫）。
- 旧 Web `web/index.html`、`web/js/app.js`、`web/js/atlas.js` cache-buster 与 `webapp/sw.js` 已随 2.4.0 同步。
- Windows 桌面版：`packaging/build_windows.ps1` 构建 `release/匈漢象棋-2.4.0-桌面版.exe`（61,978,957 B，FileVersion/ProductVersion 2.4.0.0），`scripts/probe_exe.py` 返回 `EXE_PROBE_OK`（数据目录创建 + 进程存活）；SHA256 `9A12636B908B51408F79C0A15AD8330F7140FED8962060FDA72E1B3F03E989DC`（单次构建指纹，非字节可复现）。发布说明已更新至 `release/README.md`。