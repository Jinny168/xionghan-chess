# 文档索引

> 索引本身不是权威内容，只负责指路。**archive 组为历史快照，只读不改，不代表当前实现。**
> 最后核对日期：2026-12-20，对应版本 v2.4.0（代码质量审计整改落地；审计基线 `387b794`，见 [AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md](AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md) 与 [CHANGELOG_2.4.0.md](CHANGELOG_2.4.0.md)）。

## current · 维护中（可更新）

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | 架构与功能说明（含三档 AI、WASM 结论、离线数据 codegen） | ✅ 维护中 |
| [AI_TIERS.md](AI_TIERS.md) | 三档参数、S4 重标定、K1–K5 契约、标定纪律（判定 v2） | ✅ 维护中 |
| [KNOWN_ISSUES.md](KNOWN_ISSUES.md) | 已知问题与未完成实测登记 | ✅ 维护中 |
| [WASM_DECISION.md](WASM_DECISION.md) | WASM 可行性结论、证据与重开条件 | ✅ 维护中 |
| [IMPROVEMENT_PLAN.md](IMPROVEMENT_PLAN.md) | 对标基准与改进计划（S1–S5 路线图载体） | ✅ 维护中 |
| [PUZZLE_LIBRARY.md](PUZZLE_LIBRARY.md) | 题库清单（自动生成，勿手改） | ✅ 维护中 |
| [AUDIT_1.7.5_full.md](AUDIT_1.7.5_full.md) | v1.7.5 全面审计（含 S1–S5 执行记录） | 参考 |
| [AUDIT_2.2.2_2026-12-20.md](AUDIT_2.2.2_2026-12-20.md) | v2.2.2 全面审计（2026-12-20，历史） | 参考 |
| [AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md](AUDIT_CODE_QUALITY_2.3.0_2026-12-20.md) | v2.3.0 代码质量深度审计（2026-12-20，已回填整改状态） | 参考 |
| [ITERATION_PLAN_2026-12-20.md](ITERATION_PLAN_2026-12-20.md) | 2026-12-20 审计轮迭代升级计划（2.2.3） | 参考 |
| [ITERATION_PLAN_FRONTEND_BACKEND_2026-12-20.md](ITERATION_PLAN_FRONTEND_BACKEND_2026-12-20.md) | 2026-12-20 前后端审计与迭代升级计划（2.3.0） | ✅ 当前 |
| [PROJECT_LOG_2026-12-20.md](PROJECT_LOG_2026-12-20.md) | 2026-12-20 项目日志：代码质量审计整改、Q-11 收尾、桌面版构建与发布 | ✅ 当前 |
| [ITERATION_PLAN_CODE_QUALITY_2026-12-20.md](ITERATION_PLAN_CODE_QUALITY_2026-12-20.md) | 2026-12-20 代码质量审计计划与整改路线（B0/B1/B2 全部落地） | 参考 |
| [RETRO_S4_2026-11-11.md](RETRO_S4_2026-11-11.md) | S4 复盘：五条可复用教训、引用清单、遗留项 | ✅ 维护中 |

## rules · 规则与棋型

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [PIECE_RULES.md](PIECE_RULES.md) | 棋子行棋规则 | ✅ 权威 |
| [GAME_MODES.md](GAME_MODES.md) | 三种对弈模式的定义、实现对照与验收清单 | ✅ 权威 |
| [RULES.md](RULES.md) | 规则基线 | ✅ 权威 |

## release · 发布与运行

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [release/RUN.md](release/RUN.md) | 运行与部署 | ✅ 权威 |
| [LINUX_DEPLOY.md](LINUX_DEPLOY.md) | Linux 服务器部署 | ✅ 权威 |
| [ANDROID.md](ANDROID.md) | Android 客户端 | ✅ 权威 |
| [WEBSOCKET_PROTOCOL.md](WEBSOCKET_PROTOCOL.md) | WebSocket 协议契约（现行，随服务端实现更新） | ✅ 权威 |
| [TROUBLESHOOTING.md](TROUBLESHOOTING.md) | 常见问题 | ✅ 权威 |
| [CHANGELOG_2.4.0.md](CHANGELOG_2.4.0.md) | 最近一份更新日志（当前 `__version__` = 2.4.0，代码质量审计整改） | ✅ 当前 |
| [CHANGELOG_2.3.0.md](CHANGELOG_2.3.0.md) | 上一版更新日志（2.3.0） | 参考 |
| [CHANGELOG_2.2.3.md](CHANGELOG_2.2.3.md) | 上一版更新日志（2.2.3） | 参考 |
| [CHANGELOG_2.2.2.md](CHANGELOG_2.2.2.md) | 历史更新日志（2.2.2） | 参考 |
| [CHANGELOG_2.2.0.md](CHANGELOG_2.2.0.md) | 历史更新日志（2.2.0） | 参考 |
| [CHANGELOG_2.1.1.md](CHANGELOG_2.1.1.md) | 历史更新日志（2.1.1，批 I） | 参考 |
| [CHANGELOG_2.1.0.md](CHANGELOG_2.1.0.md) | 历史更新日志（2.1.0，批次 A–E） | 参考 |
| [CHANGELOG_1.8.2.md](CHANGELOG_1.8.2.md) | 历史更新日志（1.8.2） | 参考 |

## ui · 界面与体验

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [UI_AUDIT_2026-10-31.md](UI_AUDIT_2026-10-31.md) | 匈汉象棋 UI 系统审计（2026-10-31） | 参考 |
| [UI_GEOMETRY_AUDIT_2026-10-31.md](UI_GEOMETRY_AUDIT_2026-10-31.md) | 匈汉象棋 桌面端运行期几何审计（2026-10-31） | 参考 |
| [VISUAL_ALIGNMENT_TRIAD.md](VISUAL_ALIGNMENT_TRIAD.md) | 三端视觉对齐清单（P1-8）：13 项参数矩阵 + 人工验收清单；权威数据在 [visual_alignment_ledger.json](visual_alignment_ledger.json)，门禁 `tests/test_visual_alignment_triad.py` | ✅ 维护中 |

## ops · 运维与本地环境

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [RUN_LOCAL_PLAN.md](RUN_LOCAL_PLAN.md) | 本机可玩交付计划：桌面版 + 网页版 | 参考 |

## materials · 对外材料（非产品文档，见 [materials/](materials/)）

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [materials/WEBAPP_1024.md](materials/WEBAPP_1024.md) | WorkBuddy「1024 造物挑战」投稿材料 | 对外材料 |
| [materials/XHS_POST.md](materials/XHS_POST.md) | 小红书发布文案（1024 参赛作品） | 对外材料 |

> 注：`materials/HY4_SUBMISSION_KIT.md` / `materials/HY4_CONVERSATION_RECORD.md` 及其引用的 `contest-record/`、`xhs/` 素材**尚未纳入版本控制**；本索引只索引已入库文件，避免新克隆出现死链。入库后再补。

## process · 2026-11 迭代过程文档（参考）

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [ARCH_DECISIONS_2026-11-23.md](ARCH_DECISIONS_2026-11-23.md) | 架构裁定 2026-11-23（三项技术欠账，决策时刻快照） | 参考 |
| [ARCH_GAP_2026-11-25.md](ARCH_GAP_2026-11-25.md) | 技术完成度评估与下一轮工程候选（2026-11-25） | 参考 |
| [D_FINAL_VERIFICATION.md](D_FINAL_VERIFICATION.md) | D 批次终验结果整理稿（2026-11-19） | 参考 |
| [GATE_RESULT_2026-11-23.md](GATE_RESULT_2026-11-23.md) | 全量门禁结果誊录（2026-11-23） | 参考 |
| [HIGH_CONTRAST_PIECES.md](HIGH_CONTRAST_PIECES.md) | 高对比棋子组（E1）开关与配色说明 | 参考 |
| [IMPLEMENTATION_OVERRIDE_2026-11-23.md](IMPLEMENTATION_OVERRIDE_2026-11-23.md) | 实施落点更正（主理人裁定） | 参考 |
| [ITERATION_PLAN_2026-11-25.md](ITERATION_PLAN_2026-11-25.md) | 2026-11-25 升级迭代计划（2.2.2 已完成项） | 参考 |
| [ITERATION_PLAN_ROUND_NEXT.md](ITERATION_PLAN_ROUND_NEXT.md) | 上一轮功能迭代计划与差距清单 | 参考 |
| [K5_PLAYTEST_RECORD.md](K5_PLAYTEST_RECORD.md) | K5 人工试玩方案与记录模板（已废弃） | ❌ 已废弃 |
| [PLAY_GAP_2026-11-25.md](PLAY_GAP_2026-11-25.md) | 玩法与内容维度差距评估（2026-11-25） | 参考 |
| [PRODUCT_DECISIONS_2026-11-23.md](PRODUCT_DECISIONS_2026-11-23.md) | 产品口径裁决建议（未实施） | 参考 |
| [PUZZLE_EXPLANATIONS_2026-11-25.md](PUZZLE_EXPLANATIONS_2026-11-25.md) | 35 道真题内容解析 | 参考 |
| [SANDBOX_ISOLATION_SPEC_2026-11-25.md](SANDBOX_ISOLATION_SPEC_2026-11-25.md) | 沙盘构造隔离规格 | 参考 |
| [UX_GAP_2026-11-25.md](UX_GAP_2026-11-25.md) | v2.2.2 交互体验与视觉完成度评估（2026-11-25） | 参考 |
| [visual_manual_check_record.md](visual_manual_check_record.md) | 人工目检执行记录 M-1…M-7（已废弃） | ❌ 已废弃 |

## archive · 历史快照（已归档，只读不改）

> 这些文件已移入 [`archive/`](archive/)，**只对当时版本有效**。归档理由与合并建议见 [archive/README.md](archive/README.md)。

| 文件 | 用途 | 是否权威 |
|---|---|---|
| [archive/AI_FIXES.md](archive/AI_FIXES.md) | AI Bug 修复清单 | ❌ 历史快照 |
| [archive/AI_v1.3.0.md](archive/AI_v1.3.0.md) | 匈汉象棋 AI 引擎优化 v1.3.0（方案 + 实施 + 审计） | ❌ 历史快照 |
| [archive/AUDIT_1.6.0_full.md](archive/AUDIT_1.6.0_full.md) | 匈汉象棋 v1.6.0 全面审计报告 | ❌ 历史快照 |
| [archive/AUDIT_CODE_2026-10-31.md](archive/AUDIT_CODE_2026-10-31.md) | 代码审计 2026-10-31（结构 / 内存 / 并发三章） | ❌ 历史快照 |
| [archive/AUDIT_DESKTOP_1.7.0.md](archive/AUDIT_DESKTOP_1.7.0.md) | 匈汉象棋 v1.7.0 桌面版架构与工程审计报告 | ❌ 历史快照 |
| [archive/AUDIT_STRUCTURE_1.7.0.md](archive/AUDIT_STRUCTURE_1.7.0.md) | 匈汉象棋 v1.7.0 结构审计报告（目录 / 命名 / 依赖 / 职责） | ❌ 历史快照 |
| [archive/AUDIT_TESTABILITY_1.7.0.md](archive/AUDIT_TESTABILITY_1.7.0.md) | 可验证性审计报告（v1.7.0） | ❌ 历史快照 |
| [archive/AUDIT_v1.3.0_analysis.md](archive/AUDIT_v1.3.0_analysis.md) | 匈汉象棋 v1.3.0 全栈审计与安卓重构方案 | ❌ 历史快照 |
| [archive/KNOWN_ISSUES_CLOSED_2026-12-20.md](archive/KNOWN_ISSUES_CLOSED_2026-12-20.md) | 已闭环 KNOWN_ISSUES 条目归档（2026-12-20） | ❌ 历史快照 |
| [archive/AUDIT_v1.3.0_post_review.md](archive/AUDIT_v1.3.0_post_review.md) | 匈汉象棋 v1.3.0 优化成果审查报告 | ❌ 历史快照 |
| [archive/AUDIT_v1.4.0_full.md](archive/AUDIT_v1.4.0_full.md) | 匈汉象棋 v1.4.0 全栈工程审计与交付报告 | ❌ 历史快照 |
| [archive/AUDIT_v1.6.0_full.md](archive/AUDIT_v1.6.0_full.md) | 匈汉象棋 v1.6.0 全栈审计复核（摘要） | ❌ 历史快照 |
| [archive/AUDIT_v1.6.0_reaudit.md](archive/AUDIT_v1.6.0_reaudit.md) | 匈汉象棋 v1.6.0 复审审计报告 | ❌ 历史快照 |
| [archive/CHANGELOG_1.5.0.md](archive/CHANGELOG_1.5.0.md) | 匈汉象棋 v1.5.0 更新日志 | ❌ 历史快照 |
| [archive/CHANGELOG_1.6.0.md](archive/CHANGELOG_1.6.0.md) | 匈汉象棋 v1.6.0 更新日志（已收尾） | ❌ 历史快照 |
| [archive/CHANGELOG_1.7.0.md](archive/CHANGELOG_1.7.0.md) | 匈汉象棋 v1.7.0 更新日志 | ❌ 历史快照 |
| [archive/CHANGELOG_1.8.0.md](archive/CHANGELOG_1.8.0.md) | 匈汉象棋 v1.8.0 更新日志 | ❌ 历史快照 |
| [archive/CHANGELOG_1.8.1.md](archive/CHANGELOG_1.8.1.md) | 匈汉象棋 v1.8.1 更新日志 | ❌ 历史快照 |
| [archive/DELIVERY_1.4.0.md](archive/DELIVERY_1.4.0.md) | 匈汉象棋 v1.4.0 交付说明 | ❌ 历史快照 |
| [archive/DELIVERY_1.5.0.md](archive/DELIVERY_1.5.0.md) | 匈汉象棋 v1.5.0 交付说明 | ❌ 历史快照 |
| [archive/DELIVERY_1.6.0.md](archive/DELIVERY_1.6.0.md) | 匈汉象棋 v1.6.0 交付说明 | ❌ 历史快照 |
| [archive/DELIVERY_AI_2026-10-30.md](archive/DELIVERY_AI_2026-10-30.md) | AI 对战体验：本轮交付与结论（2026-10-30） | ❌ 历史快照 |
| [archive/DESIGN_PIECE_MARKERS.md](archive/DESIGN_PIECE_MARKERS.md) | 特色子识别标记 · 设计规格 | ❌ 历史快照 |
| [archive/DESKTOP_ITERATION_PLAN_1.7.0.md](archive/DESKTOP_ITERATION_PLAN_1.7.0.md) | 桌面版全面回顾 + 迭代升级计划 | ❌ 历史快照 |
| [archive/DESKTOP_LEGACY_REFERENCE.md](archive/DESKTOP_LEGACY_REFERENCE.md) | 原版 Desktop 功能参考与迁移状态 | ❌ 历史快照 |
| [archive/DOCS_PLAN_2026-10-31.md](archive/DOCS_PLAN_2026-10-31.md) | 文档盘点与归并方案（2026-10-31，已被本索引取代） | ❌ 历史快照 |
| [archive/GAP_ANALYSIS_vs_legacy.md](archive/GAP_ANALYSIS_vs_legacy.md) | 新旧版本功能差异审计：缺失功能清单与补全方案 | ❌ 历史快照 |
| [archive/i18n-language-switch.md](archive/i18n-language-switch.md) | 匈汉象棋 · 中英文切换（i18n）功能规划与 AI 提示词 | ❌ 历史快照 |
| [archive/PROMPT_1.6.0_delivery.md](archive/PROMPT_1.6.0_delivery.md) | AI 提示词：匈汉象棋 v1.6.0 全流程测试 + 版本交付 | ❌ 历史快照 |
| [archive/QA_PIECE_ATLAS.md](archive/QA_PIECE_ATLAS.md) | 棋子图谱 / 三风格棋子美术 · 验收用例 | ❌ 历史快照 |
| [archive/QA_REPORT_1.4.0.md](archive/QA_REPORT_1.4.0.md) | v1.4.0 QA 报告 | ❌ 历史快照 |
| [archive/QA_REPORT_1.5.0.md](archive/QA_REPORT_1.5.0.md) | v1.5.0 QA 报告 | ❌ 历史快照 |
| [archive/QA_REPORT_1.6.0.md](archive/QA_REPORT_1.6.0.md) | 匈汉象棋 v1.6.0 QA 测试报告 | ❌ 历史快照 |
| [archive/QA_v1.3.0.md](archive/QA_v1.3.0.md) | 匈汉象棋 v1.3.0 质量保障与交付总览 | ❌ 历史快照 |
| [archive/RELEASE_NOTES_1.1.0.md](archive/RELEASE_NOTES_1.1.0.md) | 匈汉象棋 1.1.0 Release Notes | ❌ 历史快照 |
| [archive/TRAINING_1.6.0.md](archive/TRAINING_1.6.0.md) | v1.6.0 MCTS 自博弈与神经网络训练 | ❌ 历史快照 |
| [archive/UNIFIED_UI_OPTIMIZATION_1.1.md](archive/UNIFIED_UI_OPTIMIZATION_1.1.md) | 匈汉象棋三端统一 UI 与功能优化方案（1.1.0） | ❌ 历史快照 |
| [archive/VERSION_PLAN_1.6.0.md](archive/VERSION_PLAN_1.6.0.md) | 匈汉象棋 v1.6.0 版本规划方案 | ❌ 历史快照 |
| [archive/AI_BENCHMARK_1.6.0_screening.json](archive/AI_BENCHMARK_1.6.0_screening.json) | v1.6.0 AI 基准筛选数据 | ❌ 历史快照 |
| [archive/AI_BENCHMARK_1.6.0_smoke.json](archive/AI_BENCHMARK_1.6.0_smoke.json) | v1.6.0 AI 基准冒烟数据 | ❌ 历史快照 |
