# 迭代升级计划（2026-12-20 审计轮）

> 依据：[AUDIT_2.2.2_2026-12-20.md](AUDIT_2.2.2_2026-12-20.md)。基线 `master` @ `b5a1227`。
> 目标：**把已确认的 3 个 P1 缺陷修掉、把 4 处文档/注释漂移对齐、补上回归守卫**，发行补丁版 **2.2.3**；规则语义、AI、主题、资产零改动。

## 硬约束（沿用项目纪律）

1. 纯本地、零采集、零账号数据上报；不新增任何网络原语。
2. `RULE_VERSION = 3` 不动；不碰 `core/rules.py`、`core/game.py`、`core/ai.py`、题库数据。
3. S1–S6 产物链顺序不变：`gen_web_profiles.py --check` → `build_webapp_bundle.py` → `--check` → `gen_rule_fixtures.py --check` → `gen_puzzle_data.py --check` → Node 护栏。
4. 版本唯一来源仍是 `src/xionghan_chess/__init__.py::__version__`；网页/安卓缓存戳跟随版本号。
5. 不宣称未达标项（K4/K3-a/K5）；视觉对齐台账不动。
6. 改动集中、可回滚，按批次本地提交，不推送远端。

## 批次 A · 正确性修复（P1）

| 项 | 内容 | 验收 |
|---|---|---|
| A-01 | 语言包 `docs.about` 版本改 `{version}` 占位；桌面英文「关于」注入 `__version__` | 新增语言包守卫；`test_web_version.py`、`test_option_polarity.py` 绿 |
| A-02 | 桌面 `HintWorker` 改集合保活 + bound method 清理槽（连接在用户回调之后） | `test_desktop_hint_worker.py` / `test_desktop_async_callbacks.py` 绿；新增连接顺序断言 |
| A-03 | `webapp/js/ui/cloud.js` SDK 失败时复位 `sdkPromise` 并移除失效 script | 新增 Node 探针：失败一次后第二次可成功 |

## 批次 B · 文档与注释一致性（P2）

| 项 | 内容 | 验收 |
|---|---|---|
| B-01 | 内层 `README.md`：五套内置档案（补 `desktop_light`）；变更记录指向当前版 | 人工复核 + 文档门禁 |
| B-02 | 根 `README.md` 英文简介特色子数量/名单改正确（四种：Guard/Archer/Thunder/Patrol；Assassin 亦已移除） | 人工复核 |
| B-03 | `training_progress.js` 空章注释与 Python/实现口径统一 | 注释复核 |
| B-04 | `docs/README.md`：核对日期/HEAD、纳入本轮审计/计划/更新日志及未索引过程文档 | `test_docs_single_source.py` 绿 |
| B-05 | `docs/ARCHITECTURE.md`：规则档案表与功能清单补 `desktop_light`（五套） | 人工复核 |

## 批次 C · 发布与验收

| 项 | 内容 |
|---|---|
| C-01 | 版本号 2.2.2 → 2.2.3：`__init__.py`、`package.json`、`deploy/docker-compose.yml`、`android/XionghanChessAndroid.csproj`、`web/index.html`、`web/js/app.js`、`web/js/atlas.js`、`resources/offline/welcome.html`、`packaging/version_info.txt` |
| C-02 | 新增 `docs/CHANGELOG_2.2.3.md`，更新 `docs/README.md` |
| C-03 | 重跑产物链 A→B→C 与 D/E 校验 + 4 项 Node 护栏 |
| C-04 | `pytest tests/ -m "not slow"` 全绿；`ruff`、`mypy`、`check_undefined_names.py`、`check_annotations.py` 通过 |
| C-05 | 分批本地提交（fix / docs / release），清理未跟踪产物，汇报 |

## 不在本轮

- C-01～C-03 审计中登记的已知边界（AI 标定、单进程限流）维持现状。
- 第 7 项历史待排期（错题本机队列等）仍留给后续版本。

## 执行结果（2026-12-20 完成）

- 批次 A：A-01 / A-02 / A-03 全部修复并补回归测试（`tests/test_web_version.py`、`tests/test_desktop_hint_worker.py`、`tests/test_webapp_cloud_sdk_retry.py` + `tests/cloud_sdk_probe.mjs`）。
- 批次 B：README（内层+根）、`ARCHITECTURE.md`、`docs/README.md`、`training_progress.js` 注释全部对齐。
- 批次 C：版本 2.2.3 发布源同步；`gen_rule_fixtures.py --write` 重生成 fixtures（含 `.edgeone` 副本）并 `--check` 通过。
- 验收：S1–S6 全链通过（`gen_web_profiles --check` / `build_webapp_bundle` / `--check` / `gen_rule_fixtures --check` / `verify-rules` + `--selftest` / `verify-movegen` / `verify-position-key` / `verify-bundle`）；`pytest tests/ -m "not slow"` 合计 **1819 passed / 22 skipped / 15 deselected**（首跑暴露 `version_info.txt` 数字元组未随版本更新，已修复并复跑两条相关用例通过）；`ruff` / `mypy` / `check_undefined_names` / `check_annotations` / `compileall` / `desktop_smoke` 全通过。