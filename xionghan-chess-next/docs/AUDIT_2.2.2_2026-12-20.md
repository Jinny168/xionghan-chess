# 匈汉象棋 v2.2.2 全面审计报告（2026-12-20）

> 审计基线：`master` @ `b5a1227`（`__version__ = 2.2.2`，`RULE_VERSION = 3`，工作树干净）。
> 本轮只审计**当前实现与文档的一致性、缺陷与可维护性**，不改规则语义、AI 参数、主题与资产。

## 一、审计范围与方法

| 维度 | 做法 | 结果 |
|---|---|---|
| 基线门禁 | `.venv` 安装 `requirements/dev.txt + numpy`；重建 S1–S4 网页产物后跑 `pytest tests/ -m "not slow"` | **1816 passed / 22 skipped / 15 deselected**，0 失败 |
| JS 护栏 | `verify-rules.mjs` / `verify-movegen.mjs` / `verify-position-key.mjs` / `verify-bundle.mjs` | 4 项全部通过 |
| 静态门禁 | `ruff check .`、`mypy`、`check_undefined_names.py`、`check_annotations.py` | 全部通过（ruff 0.17.4，mypy 2.4.1） |
| 核心与三端代码 | 通读 `core/` 关键模块、`service/` 路由/房间/限流/账号、桌面 worker 与关于/帮助入口、webapp/web JS 小模块 | 见下 |
| 文档一致性 | README / docs 索引 / 语言包 / 相对链接 / 版本残留扫描 | 0 死链；发现 5 处文案漂移 |
| 测试盲区 | 查找无测试覆盖的新增 JS 模块与已知 TODO | 见 A-03、B-05 |

## 二、发现清单

严重度：**P1** = 用户可见的错误或可复现的资源/功能缺陷；**P2** = 文档/注释漂移与测试缺口；**P3** = 建议观察项。

| 编号 | 级别 | 位置 | 问题 | 处置 |
|---|---|---|---|---|
| A-01 | P1 | `src/xionghan_chess/desktop/app.py` `show_about`、`locales/{zh-CN,en}.json` `docs.about` | 桌面端中文「关于」走 `ABOUT.md` 并注入 `{{VERSION}}`，但**英文界面**走语言包的 `docs.about`，其中版本仍写死为 **1.7.0**。2.2.2 的英文客户端会显示「Version 1.7.0」 | 本轮修复 |
| A-02 | P1 | `src/xionghan_chess/desktop/app.py` `_hint_worker` | 代码注释已标出 G2c 未收敛项：「在飞的 `HintWorker` 只保活最后一个」。连按两次提示时，第一个 worker 的 Python 包装失去强引用，lambda 回调可能静默丢失（虽有过期判据兜底，但保留协议未成形、且是一处明确的 TODO） | 本轮修复 |
| A-03 | P1 | `webapp/js/ui/cloud.js` `loadSdk` | SDK `<script>` 加载失败或加载后全局对象缺失时，`sdkPromise` 被永久缓存为 rejected。恢复网络后再次点云同步仍立刻失败，直到整页刷新为止 | 本轮修复 |
| B-01 | P2 | `README.md`（仓库内层）第 139、173 行 | 档案写「四套内置模式」漏了 `desktop_light`（轻量模式），实际 `PROFILES` 有 5 套；「变更记录」仍指向 `CHANGELOG_1.8.2.md` 并称「2.0.0 的 changelog 尚缺」，与现状（已有至 2.2.2）矛盾 | 本轮修复 |
| B-02 | P2 | 仓库根 `README.md` 第 26 行（英文） | 英文简介写「adds five special pieces — Guard, Archer, Thunder, Assassin, and Patrol (Armor and Shield were removed…)」，中文与实现均为**四种**特色子（尉/射/檑/巡），Assassin（刺）也已在 2026-10-31 移除；数量与棋子名双错 | 本轮修复 |
| B-03 | P2 | `webapp/js/ui/training_progress.js` `unlockedChapters` 头注释 | 同一段 docstring 先写「空章节视为已满足（避免……永久锁死）」，实现与 Python 权威注释均为「空章不算全部解出，不能静默放行」，注释自相矛盾 | 本轮修复 |
| B-04 | P2 | `docs/README.md` | 索引标注「最后核对日期 2026-11-25，对应 HEAD `be1264a`」，落后当前 `b5a1227`；且未列入 2026-11-25 后的 15 份过程文档（ITERATION_PLAN、ARCH_GAP、UX_GAP、PLAY_GAP 等） | 本轮修复 |
| B-05 | P2 | `tests/` | `webapp/js/ui/cloud.js` 无任何自动测试；`docs.about` 版本占位、`HintWorker` 集合保活均无回归守卫 | 本轮补测 |
| B-06 | P2 | `docs/ARCHITECTURE.md` 第 11–23 行 | 规则档案表与功能清单只列了四套，漏掉 `desktop_light`（轻量模式）；与 `PROFILES` 实际 5 套不一致 | 本轮修复 |
| C-01 | P3 | `core/ai.py` / 文档 | K4 标定「不可认证」、K3-a 最长连送未达标、K5 未测——属于已登记边界，本轮不动、不得在文案中改写为已达标 | 观察 |
| C-02 | P3 | `service/ratelimit.py` | 单进程内存限流、不信任 `X-Forwarded-For`，部署改多 worker/加反代需按文档引入信任跳数与共享计数 | 观察（文档已有 RISK） |
| C-03 | P3 | 三端视觉对齐 | 本轮不触碰主题配色、棋子美术、默认像素；视觉台账无需变更 | 观察 |

## 三、重点问题详情与修复方案

### A-01 英文「关于」版本写死 1.7.0

- 证据：`app.py::show_about` 英文分支为 `DocumentDialog(..., t("docs.about", lang), ...)`；`locales/en.json` 的 `docs.about` 首句 `<strong>Version 1.7.0</strong>`；`locales/zh-CN.json` 同样写死 `版本 1.7.0`（当前中文路径未用，但同源漂移）。
- 既有守卫 `tests/test_option_polarity.py::test_about_doc_has_no_hardcoded_version` 只检查了 `ABOUT.md`，漏了语言包这条路径。
- 修复：两份语言包的 `docs.about` 把版本改为 `{version}` 占位；`show_about` 英文分支调用 `t("docs.about", lang, version=__version__)`；`test_web_version.py` 增加「语言包 `docs.about` 不得写死版本号且必须含 `{version}`」断言。

### A-02 `HintWorker` 单槽保活

- 证据：`app.py::__init__` 的 `self._hint_worker: HintWorker | None = None`；`show_move_hint` 末尾 `self._hint_worker = worker`；`_apply_move_hint` 中 `self._hint_worker = None`。行 210–214 注释明确写「单槽保活本身会丢……机制未收敛。本轮不动」。
- 影响：同型缺陷在 `_pending_http` 上已用「集合保活 + 落地清理」修过（G2c）。提示路径连按两次时，旧 worker 失去引用；虽然请求号会让旧结果作废，但依赖「回调静默丢失」来兜底本身是脆弱的，且一旦 Qt 行为变化（例如回调仍到达）没有清理动作也无人回收引用。
- 修复：改为 `self._hint_workers: set[HintWorker]`；`show_move_hint` 先 `add` 再启动，用户回调之后**最后**连接 bound method `_discard_hint_worker`（`finished` / `failed` 都连）；`_discard_hint_worker` 借鉴 `_discard_http_worker`：`self.sender()` 认领、`try/except` 自吞异常、幂等 `discard`；`_apply_move_hint` 不再手工清空引用；`closeEvent` 里与 `_pending_http` 一起 `clear()`。
- 测试：更新 `test_desktop_hint_worker.py::test_hint_worker_is_kept_alive_by_the_window` 的源码守卫，并新增「集合保活 + 清理槽连接顺序」断言。

### A-03 `cloud.js` SDK 失败永久缓存

- 证据：`loadSdk()` 中 `sdkPromise` 只在 `if (!sdkPromise)` 时新建；`script.onerror = () => reject(...)` 后未复位。`getCloud()` 只对 `clientPromise` 做了 `.catch(() => { clientPromise = null; })`。
- 修复：`onerror` 中移除失效 `<script>`、`sdkPromise = null` 再 reject；`onload` 但全局缺失时同样复位；成功的 `onload` 也移除临时 script 标签（可选）。`getCloud` 逻辑不变。
- 测试：新增 Node 探针 `tests/cloud_sdk_probe.mjs` + `tests/test_webapp_cloud_sdk_retry.py`：第一次让 `append` 触发 `onerror`，第二次触发 `onload` 并挂 `window.WorkBuddyCloud`，断言第二次 `getCloud()` 成功解析到客户端实例（修复前必失败）。

### B 组：文档与注释漂移

- `README.md`：补 `desktop_light` 为五套内置档案；变更记录改指本轮最新 changelog 并去掉「2.0.0 尚缺」。
- 根 `README.md` 英文简介改为「four special pieces — Guard, Archer, Thunder, and Patrol (Armor, Shield, and Assassin were removed on 2026-10-31)」。
- `training_progress.js` 的 `unlockedChapters` docstring 改为与实现、Python 权威注释一致（空章不算全部解出）。
- `docs/README.md`：更新「最后核对日期 / 对应 HEAD」，把本轮审计报告、迭代计划、更新日志及 15 份未索引过程文档登记入索引。
- `docs/ARCHITECTURE.md`：规则档案表补 `desktop_light`（13×13 / 11 类 / 50 子，仅规则简化），并把「四套规则档案」改为「五套规则档案」。

## 四、明确不做（本轮）

- 不改 `RULE_VERSION`、走子/胜负判定、任何 AI 参数与题库局面。
- 不改默认主题像素、棋子美术资产、Android 原生壳。
- 不新增功能入口，不重写 `web/js/app.js` 等大体量渲染代码。
- 不推送远端；改动只做本地提交。