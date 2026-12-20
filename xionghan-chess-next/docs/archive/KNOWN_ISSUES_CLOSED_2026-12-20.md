# 已闭环的已知问题归档（2026-12-20）

> 从 `docs/KNOWN_ISSUES.md` 移出：这些条目已经修复/闭环，保留历史记录供追溯。

## 4.（已闭环） CI pytest 失败注解漏报用例名（不阻断，非本轮引入）

`ci.yml` 的 pytest step 用 `grep -E "^(FAILED|ERROR) "` 把失败用例转成 `::error::` 注解。
当 pytest 输出带 ANSI 颜色码时（CI runner 上可能发生），FAILED 行首不是字面 `FAILED`，
该 grep 匹配不到 → 注解只剩「Process completed with exit code 1」，根因在匿名日志里不可见。
2026-11-12 的 run #176 即此形态：test job 42s exit 1 却无 FAILED 注解。
**当前处置（2026-11-12）**：
- 先按本地同口径复现定位：当时为版本源不一致三条红，已在 commit `76de99b` 把 4 处版本源
  统一 2.0.3，本地复现从 `3 failed / 1439 passed` → **`1442 passed / 0 failed`**（跨引擎
  对拍 93/93 跳过 0）。
- 再在 commit `d5df438` 根治注解盲点：pytest 加 `--color=no`；失败时若 `grep -c` 数出
  0 条 FAILED/ERROR 行，把日志尾部 60 行原样转 `::error::`。此后任何失败形态（收集阶段
  崩溃 / import error / fixture 缺失）都能在匿名注解里看到根因。
- **已闭环（2026-11-12）**：#177–#180 的「41/43s 快速失败、无 FAILED 注解」经远端日志取证，
  根因**不在 pytest**，而在 step 12-A `gen_web_profiles.py --check` 报
  `[manifest] 与当前产物/内核 hash 不一致`：`profiles.manifest.json` 的 `rulesHash` 是在
  开发者机器 **CRLF 工作副本**的 `rules.js` 上算出的，而仓库 blob / CI checkout 均为 **LF**，
  → `sha256(LF rules.js) ≠ manifest 里的 CRLF 哈希` → `--check` 退出 1（pytest 因前序 step
  失败被整体跳过，故一直看不到 FAILED 行，曾误判为 pytest 问题）。
  修复：`gen_web_profiles.py` 与 `build_webapp_bundle.py` 对 `rules.js`/`profiles.js` 的哈希
  改为 **CRLF→LF 归一化**（行尾无关）；并在 `xionghan-chess-next/.gitattributes` 给
  `webapp/js/core/*.js` + `profiles.manifest.json` + `webapp/tests/fixtures/rules.json`
  加 `eol=lf`，从根上杜绝 CRLF 入库。重生成并提交的 manifest 其 `rulesHash` 与 LF 归一化
  哈希逐字节相等，本地 A/B/C 全过、CI 同口径通过。

## 6.（已闭环） git 缺失导致可复现性守卫静默跳过（已闭环，commit `f059f04`）

- **现象（已修前）**：`tests/test_baseline_meta.py` 的 `_has_commit()` 调用裸 `git`；
  git 不在 PATH 时整文件静默 skip，7 条可复现性守卫集体缺岗，伪装成「产物依赖跳过」。
- **修复（E0，commit `f059f04`）**：抽出 `_resolve_git()`（优先 `GIT_EXECUTABLE` 环境变量，
  否则 `shutil.which("git")`）；git 二进制找不到时由 autouse fixture 调 `pytest.fail` 硬失败
  （可复现性守卫是门禁，git 缺失属环境硬阻塞，应红灯暴露，不做无声 skip）；git 在但目标
  commit 不存在（浅克隆 / 未 fetch）仍按原意 skip 并写明 commit 缺失。新增用例钉住：
  PATH 为空且清掉 `GIT_EXECUTABLE` → 解析为 None 且调用点硬失败；`GIT_EXECUTABLE` 指向真实
  git → 可解析、守卫正常执行。

