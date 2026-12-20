# 已知问题

只记**还没修、但已有明确处置**的问题；修好后把对应条目删掉，不要在这里堆历史。

## 1. 整跑 pytest 时训练冒烟触发原生崩溃

- **现象**：`pytest tests/` 跑到最后一个文件 `tests/test_training_pipeline.py` 的
  `test_numpy_policy_value_training_smoke` 时，进程在原生层直接退出（无 traceback、无汇总行）。
- **复现条件**：整跑 `pytest tests/`（约 790 条）且该用例排在最后；`git stash` 回到 `512cb56` 仍复现。
  逐文件跑、分段跑、或把该用例排到最前跑都通过 —— 因此不是断言逻辑问题，
  疑似长期累积的进程状态（Qt 对象 / 棋子位图缓存）与随后一次大块 numpy 分配的内存交互，**根因未定**。
- **当前处置**：把冒烟体抽到 `tests/_smoke_training_impl.py`，由 `subprocess` 起干净解释器执行，
  断言退出码与 `TRAINING_SMOKE_OK` 标记。**覆盖保留**，不跳过、不摘出门禁。
  若换机器后连子进程也崩，说明是机器内存/驱动层，届时再单独定位。

## 2. S4 档位重标定：n=64 已跑完，剩余未做项

- **胜率验收已完成（2026-11-11，两轮 n=64）**：beginner vs medium 为 root16 `13-50-1`、
  root18 `12-49-3`；A 得分率两轮均 **0.2109**、强档 **0.7891**；K4 点估计出带、
  **不可认证**（`contractPass=false`）。详见 `docs/AI_TIERS.md` §9 / §11。
  **准确表述是「已跑、出带、不可认证」**——不要写「未跑」，也不要写「档位胜率已验证」。
- **`medium↔hard` n=64 明确不做（2026-11-11 用户裁定）**：按历史 `2026-11-09-hard-vs-medium.jsonl`
  （2 局、46 手/局、431s/局）估算，64 局约 **7.7 小时**；按真实手数（约 129 手/局）外推更可能
  **10–15 小时**，与 `beginner↔medium`（约 100 分钟）不是一个量级。**这是「不做」，不是「待做」**：
  属成本过高且非阻断，档间距若需验收应另开机时窗口，不应与收尾混在一起。
  （hard 的 K1 已有实测：median 8.46s，见 `docs/AI_TIERS.md` §13。）
- **`max_nodes` 三档全关**：中局节点数没有可靠分布，半成品值会确定性截断；
  工具 `scripts/measure_node_budget.py` 保留，回填时需同步 `level_targets` 与 `CONFIGS`。
- **`EXPECTED_MOVE_SECONDS` 现为 0.7 / 3.0 / 7.0**（S4 设计预估；hard 实测 median 8.46s，
  见 `docs/AI_TIERS.md` §13）。旧的 `15.5s` 是 2026-11-09 旧配置的实测，已不适用。
- **K3-a 连送未达标**：A 最长 3–4 手、B 两轮均 3 手，硬线 ≤2；按预登记本轮不调参，
  列入 S5 观察项（详见 `docs/AI_TIERS.md` §8 的 K3-a 注）。

## 3. 跨端 fixtures 体积 24.8 MB / 份（不压缩，方案 1 为后续可选优化）

2026-11-12 兵三连 v3 三端对齐（commit `57b9584`）后，两份跨端 fixtures
`webapp/tests/fixtures/rules.json` 与 `webapp/.edgeone/assets/tests/fixtures/rules.json`
各 **24,768,257 B**（md5 相同），合计约 48 MB 入库。与实施前预估 5,618,631 B 差 4.4×。

**逐字段拆分（实测，闭合差 0 B）**：
```
24,768,257 = cases 5,569,175 + transitions 19,197,323 + 顶层包裹/manifest 1,759
transitions 19,197,323 = positionCounts 12,342,963 + 其余 transitions[] 6,854,360
```
- `removals`（本轮新增护栏）仅 347,477 B，印证了估算的 332,827 B；**不是膨胀源**。
- 49.83% 集中在 `transitions[].before.positionCounts`：本轮 `positionKey` 契约补齐
  `||pool:` + `||opt:rs3-p3l1-promo1-self1` 后，单个 key 从旧短串涨到约 800 B，
  848 个 transition × 平均 29 个 key（最多 50）≈ 12.3 MB。是**账本同源正确落地的连带放大**，
  不是 bug；删/折叠它会削弱 transitions 回放对三次重复判和的覆盖。

**当前处置：不压缩**（单文件远低于 GitHub 100 MB 上限；55s 完整重生成放 slow job，
不阻塞 PR；保留 positionCounts 以维持账本覆盖）。**方案 1（折叠 positionCounts 为 digest
或只留当前 key 的计数值）列为后续可选优化**，可省约 12.3 MB / 份。
前置条件（必须满足才动）：先另跑 848 个 transition 验证 `settle` 集合不变 —— `Game.move`
经 `stateFromDict(item.before)` 重建状态，若 before 缺 `positionCounts` 会走默认 `{}`，
**可能影响三次重复判和**，属规则回放语义改动，不是纯序列化优化，不可顺手做。
方案 2（bulk/probe 拆分）只省约 300 KB 且会破坏「removals 键集合恒等于 legal」契约，不采纳。

## 4. 桌面 `prefers-reduced-motion` 系统级入口（API 可用，桌面未接入；本轮裁定不做）

- **口径更正（2026-11-25）**：原记载「`QStyleHints` 实测未暴露 reduced-motion 属性」已过期，该结论现已不成立。
  PySide6 / Qt 6.12.0 实测：`app.styleHints().accessibility()` 返回 `QAccessibilityHints`，
  其公开成员含 `motionPreference()`（枚举 `NoPreference` / `ReducedMotion`）与
  `motionPreferenceChanged` 信号，Windows 平台插件已实现。证据见 `docs/ARCH_GAP_2026-11-25.md` §6.1。
- **当前处置**：**桌面尚未接入**。桌面仍以既有用户开关 `config.animations` 为准，
  **不臆造一个开关充数**；注释见 `src/xionghan_chess/desktop/ui/board_widget.py` 常量段。
- **本轮裁定**：不做接入（见 `docs/ITERATION_PLAN_2026-11-25.md` §0 / §3）。缺的是 **Windows 真机 A/B**：
  offscreen 环境下 `motionPreference()` 恒为 `NoPreference`；需在真机开/关「在 Windows 中显示动画」
  各读一次，确认返回值与变更信号后再决定是否接入。
- **解除条件**：拿到 Windows 真机 A/B 证据（开/关两态输出）后再评估接入；接入时沿用
  Web/Webapp「系统偏好为独立否决项、不写回用户配置」口径。
