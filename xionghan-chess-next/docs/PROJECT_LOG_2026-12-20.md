# 项目日志 · 2026-12-20

- **版本**：v2.4.0
- **主题**：代码质量审计整改（B0/B1/B2）+ Q-11 热点收尾 + Windows 桌面版构建与 GitHub Release 发布
- **基线**：`387b794`（v2.3.0）；2.4.0 主体提交 `b0d9a6d`

## 1. 代码质量审计与整改（v2.4.0）

- 完成 [AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md](AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md) 中全部 **Q-01～Q-14**：
  - **B0 · P1 安全**：旧 Web `esc()` 输出转义与 HttpOnly `xh_session` Cookie 会话；`online/server.mjs` 座位 token / 限流 / 房间上限 / CORS 白名单 / 等待者清理；房间重开 `rule_options` 严格校验。
  - **B1 · P2 边界与可靠性**：棋谱结构与上限校验、API 字段长度与共享偏好白名单（`core/preferences.py`）、题库缓存与 `asyncio.to_thread` 卸载、桌面坏配置收敛与云偏好白名单、原子写盘与 `.bak` 恢复（`desktop/atomic.py`）、Android WebView 加固、真实子进程/Node 运行时测试。
  - **B2 · P3 质量与文档债**：拆分 `benchmark_match`、清理孤儿 helper、新增 `scripts/sync_version.py` 版本单一来源同步、收口 requirements/webapp README/KNOWN_ISSUES 漂移。
- 修复桌面端备份恢复/读取告警文案的英文覆盖：统一走 `dlf()` 并补齐英文字典。
- 产物链 S1–S6 按序重建，刷新 `gen_rule_fixtures` 摘要与 `webapp` / `online` 派生产物。

## 2. Q-11 热点拆分收尾

- `core/ai.py::_search` → `_probe_transposition` / `_try_null_move_cutoff` / `_search_children`。
- `core/mcts.py::choose_move` → `_root_candidates` / `_has_budget` / `_run_simulation`。
- `desktop/ui/dialogs.py::SettingsDialog.__init__` → 控件创建与标签页构建方法。
- `desktop/app.py`：`MainWindow._build` → 菜单/棋盘/侧栏构建方法；`_judge_puzzle` → `_reject_puzzle_move` / `_finish_puzzle` / `_play_puzzle_reply`；`account_sync` → `_account_login` / `_account_action` 及四个子流程。
- 旧 Web `web/js/app.js` 紧凑单行写法经评估为 40+ 条源码守卫测试依赖的约定，保留不整体重排，并写入 CHANGELOG 与审计追踪矩阵。

## 3. 验证结果

| 门禁 | 结果 |
|---|---|
| `pytest tests/ -m "not slow"` | 1857 passed / 22 skipped / 15 deselected |
| `ruff check .` | 通过 |
| `mypy`（core+service strict） | 28 files 零错误 |
| `check_undefined_names.py` / `check_annotations.py` | 通过 / 98.4% |
| `compileall` / `node --check` / `sync_version.py --check` | 通过 |
| S1–S6 产物链与 Node 规则护栏 | 全部通过 |
| `scripts/desktop_smoke.py`（offscreen） | `DESKTOP_SMOKE_OK` |
| 桌面 EXE `scripts/probe_exe.py` | `EXE_PROBE_OK`（数据目录创建 + 进程存活） |

## 4. Windows 桌面版发布产物

- 构建：`packaging/build_windows.ps1` → `release/匈漢象棋-2.4.0-桌面版.exe`
- 体积：61,978,957 B；版本资源：FileVersion / ProductVersion `2.4.0.0`，FileDescription「匈汉象棋 2.4.0 桌面版」
- SHA256：`9A12636B908B51408F79C0A15AD8330F7140FED8962060FDA72E1B3F03E989DC`（单次构建指纹，exe 非字节可复现）
- 发布：GitHub `Jinny168/xionghan-chess` → Tag `v2.4.0` / Release `v2.4.0`（https://github.com/Jinny168/xionghan-chess/releases/tag/v2.4.0）
  - 附件：`xionghan-chess-2.4.0-windows-desktop.exe`（61,978,957 B，GitHub 资产名使用 ASCII，本地构建文件名为 `匈漢象棋-2.4.0-桌面版.exe`）
  - 校验附件：`xionghan-chess-2.4.0-windows-desktop.exe.sha256`
  - Release 说明与 `release/README.md`、`docs/CHANGELOG_2.4.0.md` 一致。

## 5. 远程同步

- 本地提交：`b0d9a6d`（2.4.0 主体）+ 本次收尾提交（Q-11 收尾、项目日志、release 文档）。
- 推送：`origin/master`（fast-forward，含此前未推送的审计文档提交）。
- 发布：GitHub Release `v2.4.0`（替代仅有 tag、无附件的 `v1.0.0` 发布页作为当前下载入口）。

## 6. 保留事项（未在本轮处理）

- Android C#/APK 未在本机编译验证，仅保留静态守卫。
- `docs/KNOWN_ISSUES.md` 中 4 项有明确处置口径的遗留（整跑 pytest 原生崩溃规避、S4 档位、fixtures 体积、桌面 reduced-motion 真机 A/B）不在本轮范围。