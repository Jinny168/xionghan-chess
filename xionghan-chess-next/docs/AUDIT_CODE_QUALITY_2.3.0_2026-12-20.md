# 匈汉象棋 v2.3.0 代码质量深度审计报告（2026-12-20）

> 审计基线：`master` @ `387b794`（`feat: 2.3.0 前后端缓存与 HTTP 基础防护升级`，`__version__ = 2.3.0`，`RULE_VERSION = 3`；审计开始前工作树干净）。
> 审计性质：**只读审计**。本轮只新增本报告、配套计划 [ITERATION_PLAN_CODE_QUALITY_2026-12-20.md](ITERATION_PLAN_CODE_QUALITY_2026-12-20.md) 并更新 [docs/README.md](README.md) 索引；未修改业务代码、规则语义、AI 参数、题库与美术资产。
> 结论口径：**无 P0；3 项 P1、7 项 P2、4 项 P3**。核心规则引擎与既有主门禁仍稳固，主要风险集中在**外围入口**（旧 Web、Node 联机服务、房间重开、导入/云同步/桌面配置、Android WebView）与**跨端测试/文档债**。
>
> **整改回填（2026-12-20，v2.4.0）**：B0/B1/B2 已落地，详见 [CHANGELOG_2.4.0.md](CHANGELOG_2.4.0.md)；下方“七、追踪矩阵”状态列已更新为整改结果。审计原文的证据、行号与建议保留为当时快照，不回改。

## 一、历史审计回顾与重复问题模式

### 1.1 历史脉络

| 时间 / 文档 | 主要结论 / 处置 | 留下的线索 |
|---|---|---|
| 2026-10-31 `archive/AUDIT_CODE_2026-10-31.md`、1.7.0 系列归档审计 | 结构/内存/并发/桌面/可测试性审计；建立后续门禁意识 | 结构问题反复以“新增功能后回退”的形式出现 |
| `AUDIT_1.7.5_full.md` | 记录限流曾在 1.6.0 存在、1.7.x 重构被整段删除后重建；记录多处版本/文档漂移 | 防护措施会随重构丢失；版本号没有真正单一来源 |
| 2026-12-20 `AUDIT_2.2.2_2026-12-20.md` | 3 项 P1：英文「关于」写死 1.7.0、`HintWorker` 单槽保活、`cloud.js` SDK 失败永久缓存；6 项 P2 文档/测试问题 | 修复提交 `37ded2a`，随后发布 2.2.3；显示“单入口修复”与“源码守卫为主”的惯性 |
| 2026-12-20 `ITERATION_PLAN_FRONTEND_BACKEND_2026-12-20.md` + `387b794` | 2.3.0 修复 Service Worker 缓存策略与 API 缓存/安全头/GZip/8 MiB 请求体上限；主门禁 `1828 passed / 22 skipped / 15 deselected` | 本轮审计确认这些修复有效，但同类“边界校验”在 WebSocket 房间、字段长度、存档结构等处仍有缺口 |

### 1.2 反复出现的五类模式

1. **只补了一个入口，兄弟入口仍在**：提交日志里 `fix(webapp): 换棋谱统一作废逐手分析` 后紧跟 `fix(webapp): 导入棋谱也作废旧分析（补齐上一个提交漏掉的第六个入口）`；`HintWorker` 与 `_pending_http` 同为 Qt 回调保活问题；2.2.1 修了配置数值坏值，但 `rule_options` 坏值仍未覆盖。本轮 Q-03、Q-04、Q-05、Q-07 均属同类。
2. **防护措施依赖部署配置或单一路径**：限流在 1.6→1.7 重构中丢失后虽重建，但仍**默认关闭**、**只压写方法**；`load_puzzles()` 的同步 CPU 开销放在无认证 GET 上，正好落在限流盲区（Q-06）。
3. **版本号/文档漂移周期性复发**：`76de99b` 曾因版本源不统一修复 CI 长期红灯；`4d98288` 把 star-hints 缓存戳改为从 `__version__` 派生；2.2.3 又出现 `packaging/version_info.txt` 数字元组漏改；当前仍有 `requirements.txt`、`webapp/README.md`、`docs/KNOWN_ISSUES.md` 漂移（Q-13、Q-14）。
4. **测试数量充足但对 JS/外围服务偏“源码文本守卫”**：190 个测试文件、23,032 行、主门禁 1,828 通过，核心规则覆盖强；但 `online/server.mjs` 没有运行行为测试，旧 Web 无转义/注入回归测试，多个测试通过读源码切函数体/数字符串断言（Q-10）。
5. **“退役/已闭环”表述落后于现实**：旧 `web/` 在文档叙事中常被淡化，但 FastAPI 仍在 `/` 直接提供它（`service/app.py:56,765-774`）；`KNOWN_ISSUES.md:3` 声明“只记未解决”，正文仍保留已闭环的 #4、#6 大段内容。

## 二、范围、方法与量化结果

| 项目 | 结果 |
|---|---|
| Python 规模 | `src/xionghan_chess` 60 文件 / 15,926 行（`core` 21/4,958；`service` 6/1,970；`desktop` 27/8,801；`training` 4/137） |
| 测试规模 | `tests/` 190 个 `test_*.py` / 23,032 行；基线记录 `1828 passed / 22 skipped / 15 deselected`（同一提交，本轮未重复全量跑） |
| 资产规模 | `web/assets` 27.0 MB；`webapp` 48.6 MB |
| AST 质量扫描 | 无 bare except、无可变默认参数、无 `core → desktop/service` 反向依赖；顶层同名函数仅 `run`；30 处 `except Exception`（多数带 `# noqa: BLE001` 与说明）；24 处未注解参数/返回（多为 Qt override/内部函数） |
| 危险调用扫描 | `src` 无 `shell=True` / `eval` / `pickle` / `verify=False` |
| 路由同步性 | `service/app.py` 全部 24 个 HTTP/WS 路由均为 `async def`；认证/云棋谱/分析已用 `asyncio.to_thread`，但 `/api/daily`、`/api/puzzles*` 仍在事件循环内同步调用 `load_puzzles()` |
| 运行时探针 | 48 道题 `load_puzzles()`：首次 56.2 ms、第二次 85.8 ms（本机）；`puzzle_by_id()` 56.2 ms；账号登录 PBKDF2 约 30 ms（已在线程池中执行，不是阻塞点） |
| 复现探针 | 坏 `rule_options` 抛 `ValueError`/走子抛 `TypeError`；缺王棋谱可载入且 0 合法着法；同格重复棋子可载入 |
| 源码文本守卫 | 190 个测试文件中 63 个读取源码/产物文本；部分属必要产物护栏，但外围服务缺运行时测试（见 Q-10） |

## 三、发现总览

| 编号 | 级别 | 位置 | 问题一句话 |
|---|---|---|---|
| Q-01 | **P1** | `web/js/app.js:80,112,205,326,329,333-334`；`service/app.py:56,765-774` | 旧 Web 将多条不可信文本直接写入 `innerHTML`，且登录令牌存 `localStorage`，构成可利用 XSS/令牌窃取链 |
| Q-02 | **P1** | `online/server.mjs:47,68-80,99,150-217,251` | Webapp 联机后端无调用者身份鉴权、信任 `body.color`、房码用 `Math.random`、CORS `*`、无房间上限且等待者回调不清理 |
| Q-03 | **P1** | `service/rooms.py:541-549,557-564`；`service/app.py:283-308` | 房间重开对局绕过统一 `validate_rule_options`，非法类型可导致 `ValueError`/`TypeError` 与房间状态半更新 |
| Q-04 | **P2** | `core/storage.py:147-204` | 棋谱/存档校验只查坐标越界，接受缺王、同格重复棋子，且无棋子数/历史/快照/记谱长度上限 |
| Q-05 | **P2** | `service/app.py:188-191,205-217`；`service/accounts.py:93-98,146-153,181-207` | 多个请求模型/存储入口缺 `max_length` 或白名单：注册用户名/密码/显示名、观战昵称、云棋谱标题、偏好字典 |
| Q-06 | **P2** | `service/app.py:726-760`；`core/puzzles.py:137-176`；`service/ratelimit.py:12-14,68-69` | 题库接口在事件循环里每次全量解析并重放校验 48 题（约 56–86 ms），又位于 GET 不限流盲区，存在 CPU 放大 |
| Q-07 | **P2** | `desktop/app.py:1944-1968`；`desktop/config.py:354-368`；`core/profiles.py:116-132` | 云端偏好登录时原样合并进本地配置（含 `rule_options`），`load_config` 不校验 `rule_options` 值类型，坏值可致启动/走子崩溃 |
| Q-08 | **P2** | `desktop/config.py:407-408`；`desktop/storage.py:25,113,119`；`desktop/puzzle_store.py:120` | 配置、棋局、战绩、题库均直接 `write_text` 非原子写盘；中途崩溃/磁盘满可截断文件，配置坏 JSON 会被静默重置为默认值 |
| Q-09 | **P2** | `android/AndroidManifest.xml:3`；`android/MainActivity.cs:18,47-48,55` | Android WebView 全局允许明文与混合内容、开启文件访问、无条件注入 JS Bridge，且无外链/来源隔离 |
| Q-10 | **P2** | `tests/test_webapp_online_options.py:1-66`；`online/server.mjs`；`web/js/app.js` | `online/server.mjs` 无运行时行为测试（仅静态字符串守卫），旧 Web 无 XSS 转义回归测试，部分测试对源码文本脆弱 |
| Q-11 | **P3** | `core/benchmark.py:302`；`desktop/ui/dialogs.py:145`；`desktop/app.py:253,927,1920`；`core/ai.py:518`；`core/mcts.py:47`；`web/js/app.js` | 多个 100–300 行/高分支函数；旧 Web 562 行中 135 行超 200 字符、最长 2,231 字符，审查与安全修复成本高 |
| Q-12 | **P3** | `core/daily.py:125`；`desktop/ui/piece_assets.py:105,226` | `yesterday_of`、`disk_radius`、`cached_count` 在 `src/tests/scripts` 中无定义外引用，属孤儿公共定义 |
| Q-13 | **P3** | 版本源多处 | 版本号仍需人工同步多个源文件与缓存戳；历史多次因漏改导致门禁红（Q-14 中已修部分不再重复计） |
| Q-14 | **P3** | `requirements.txt:1`；`webapp/README.md:60`；`docs/KNOWN_ISSUES.md:3,72-76,98` | 依赖注释仍写 v1.5.0；webapp 产物声明约 267 KB，实际 525,528 字节；KNOWN_ISSUES 声明只列未解决却保留已闭环内容 |

> 注：2.3.0 已修复的 Service Worker 缓存绕过、`/api` 缓存头、安全响应头、GZip、8 MiB 请求体上限等经本轮复核**仍有效**，未发现回归。

## 四、重点发现详情

### Q-01【P1】旧 Web 的存储型 DOM XSS 与登录令牌暴露

- **证据**：
  - `web/js/app.js:205` 把 `app.state.history` 的 `h.notation` 直接拼入 `#moveList.innerHTML`；`:112` 复盘步骤同样直接插入 `h.notation`；`:326` 把云端棋谱 `game.title` 拼入列表 HTML；`:329` 把分析结果 `item.notation` 拼入 HTML；`:333-334` 把题库/自定义题库的 `title`、`description`、`tags` 拼入 HTML。
  - `web/js/app.js:80` 登录令牌从 `localStorage.getItem('xh-auth-token')` 读取，`:325` 登录后写入该键。XSS 可直接读取令牌并调用 `/api/me/*`。
  - `game_from_document` 接受任意字符串 `history[].notation`（`core/model.py::GameState.from_dict` 直接解析），`/api/analysis` 返回的 `notation` 也进入 `:329`；因此恶意 `.xhgame` 导入或云端标题即可触发。
  - `service/app.py:56,765-774` 仍把 `web/` 挂到 `/` 并作为首页提供，旧 Web 不是不可达的“历史代码线”。
- **影响**：导入一个恶意棋谱或保存一个恶意云标题，在同源旧 Web 页面打开即可执行脚本；结合 `localStorage` 令牌可窃取账号会话。属于可复现的 P1 Web 安全缺陷。
- **建议**：建立统一的 `escapeHtml` 或改为 `textContent`/DOM API 构建节点；对所有 `innerHTML` 插值点做一次全量替换；令牌改由服务端 `HttpOnly` Cookie 或至少不落 `localStorage`（需与桌面/安卓客户端兼容评估）；补 JS 运行时 DOM 探针测试（恶意 `notation`/`title` 不产生元素节点）；短期可加 CSP 作为纵深防御。若产品上已不维护旧 Web，应先从 FastAPI `/` 下线并明确迁移，而不是继续暴露。

### Q-02【P1】`online/server.mjs` 无调用者鉴权且缺少资源边界

- **证据（静态阅读，文件仅 260 行）**：
  - 房码 `makeCode()`（`:47`）用 `Math.random()` 生成 4 位码，可预测/可枚举；`/api/room`（`:150`）用 `body.clientId || 'red'` 直接记红方，`/api/join`（`:158`）只判断 `room.black` 是否存在，不签发/校验座位凭据。
  - `/api/move`（`:187-192`）只检查 `room.game.state.turn !== body.color`，任何知道房码的人可替当前行棋方落子；`/api/resign`（`:209-213`）直接 `room.game.resign(body.color)`，任意请求可替对手认输。
  - CORS 全开（`:99,130` `access-control-allow-origin: *`）；房间 Map 无数量上限，仅 10 分钟 `cleanup()` 按 2 小时 TTL 删除（`:88-94`）；`/api/state` 每次长轮询把 resolver 推进 `waiters`（`:179`），超时后回调不会移除，活跃但无走子的房间会持续堆积闭包。
  - 仅静态文本出现在 `tests/test_webapp_online_options.py:3`（且该测试只裁读前端 bundle 的 `applyRemote` 函数体），没有 Node 运行时测试；`process.on('uncaughtException')`（`:251`）吞掉异常并继续运行，可能带病服务。
- **影响**：联机对局可被第三方接管/代走/代认输；可被脚本批量创建房间或堆积等待者；同时它仍被 `webapp` 作为联机后端使用（`webapp/js/net.js` 指向 `/api/room` 等接口）。
- **建议**：建房/加入时签发不可预测的 `seatToken`（红/黑/观战）并只通过 `Authorization` 或首帧校验；`/api/move`、`/api/resign`、`/api/chat` 从 token 推导座位与颜色，绝不信任 `body.color`；房码改用 `crypto.randomInt`/`randomBytes`；设置单实例房间上限与创建速率限制；等待者数组在超时回调里移除自身，或改用 Set/事件订阅；CORS 收紧为实际站点/可用配置；采集未捕获异常后不应静默继续或至少记录并优雅退出；补一个会在临时目录生成 `online/core`/`online/public` 后拉起真实 HTTP 服务的集成测试（覆盖越权走子/认输、房满、超时清理）。

### Q-03【P1】FastAPI 房间重开对局绕过 `validate_rule_options`

- **证据**：
  - 建房路径在 `service/app.py:324` 调用 `validate_rule_options(request.options)`（定义于 `:283-308`，按 `RuleOptions` 白名单与类型/范围收敛）。
  - 但 `service/rooms.py:541-549` 的 `_apply_restart`（local/ai 房）与 `:557-564` 的 `_apply_restart_response`（online 房）直接把 `envelope.payload.get("options")` 传给 `Game(...)`，没有经过 `validate_rule_options`，也没有类型校验；`RuleOptions.merged`（`core/profiles.py:116-132`）只做白名单/别名过滤，不做值类型校验。
  - 复现（本机临时脚本）：`Game('traditional', {'pawn_promotion': 'false'})` 在初始化阶段抛 `ValueError: invalid literal for int() with base 10: 'false'`；`Game('traditional', {'no_progress_draw_plies': 'oops'})` 构造成功，但在第一次合法走子结算时抛 `TypeError: '>=' not supported between instances of 'int' and 'str'`。
- **影响**：任意一名房间成员（online 房回应重开请求者）可构造非法类型触发异常；WebSocket 路由会捕获并回 ERROR 帧，但 `respond_restart` 已消耗/修改待处理状态，随后 `Game(...)` 赋值失败，导致房间状态半更新/规则一致性破坏；更严重时后续每次走子结算都会在同一坏值上反复失败，房间不可用。
- **建议**：把 `validate_rule_options` 提升为 core/service 共用纯函数（或给 `RuleOptions` 增加严格类型解析），两条重开路径都在改变任何房间状态前完成校验；`Game`/`RuleOptions` 自身也应拒绝错误类型而不是延迟到第一次走子才炸；补一个通过 `RoomManager.handle`/WebSocket 发送恶意 `RESTART_RESPONSE` 的回归测试，断言房间状态不变并返回客户端错误。

### Q-04【P2】棋谱/存档结构校验不完整

- **证据**：`core/storage.py:147-159` 的 `_assert_in_bounds` 只检查坐标上下界；`game_from_document`（`:161-204`）检查 `formatVersion`、`ruleVersion`、`profileId` 一致性、`snapshots` 列表与步数匹配，但没有检查：
  - 同一坐标重复棋子；
  - 每方 king 是否存在且唯一；
  - 棋子/兵种/颜色数量上限与棋盘格上限；
  - `history`、`snapshots`、`notation`、`options` 的长度/嵌套上限（当前仅 HTTP 总请求体 8 MiB 限制）。
  - 实测：从合法初始局面文档删除两个 king 后 `game_from_document` 载入成功（30 子、0 合法着法）；把第二个棋子的坐标改成与第一个相同后仍成功载入（32 子）。两者都可能来自导入 `.xhgame`、云端棋谱或 `/api/analysis` 输入。
- **影响**：产生“无王僵尸局”或非法重叠盘面，破坏解题/分析/对战规则预期；大体积 `history/snapshots/notation` 会放大解析与前端渲染开销。
- **建议**：在 `game_from_document` 入口集中做结构校验：坐标唯一且界内、双方 king 恰一枚、棋子数 ≤ 棋盘格/档案上限、`history`/`snapshots` 有效上限（如 2,000 手）、`notation`/`title` 长度上限、`options` 经统一校验；同步检查 `GameState.from_dict` 的字段类型；为每个坏档场景加回归测试。

### Q-05【P2】请求模型与存储入口长度/白名单缺口

- **证据**：
  - `service/app.py:188-191` `CredentialsRequest`：`username`、`password`、`display_name` 均无 `max_length`；`AccountStore.register`（`service/accounts.py:93-98`）只校验用户名与密码最小长度，不校验 `display_name` 长度；`update_profile` 校验 1–32，但注册路径不校验。
  - `service/app.py:216-217` `SpectateRequest.display_name` 无 `max_length`；观战昵称会进入聊天/快照广播。
  - `service/app.py:205-207` `CloudGameRequest.title` 无 `max_length`；云端标题会进入列表与旧 Web DOM（见 Q-01）。
  - `service/accounts.py:146-153` `save_preferences` 接收任意 JSON 对象并原样入库；`:181-207` `save_game` 标题仅 `strip`；`PreferencesRequest` 只有 `dict[str, object]`。
- **影响**：在默认关闭限流时，攻击者可用 8 MiB 级字段写入 SQLite、撑大房间快照（每 5 秒广播）或列表响应；过长的密码还会放大 PBKDF2 计算输入。
- **建议**：为所有对外请求模型补明确 `Field(max_length=...)`（与 `MAX_PLAYER_NAME=24`、`ProfileRequest` 保持一致策略），超限由现有 `RequestValidationError` 统一返回 400；`AccountStore` 加防御性校验；偏好接口建立白名单键 + 值类型/范围校验与总大小上限。

### Q-06【P2】题库接口同步重载 + GET 不限流导致事件循环阻塞

- **证据**：
  - `service/app.py:737,751,760` 的 `/api/daily`、`/api/puzzles`、`/api/puzzles/{id}` 都是 `async def`，直接同步调用 `load_puzzles()` / `puzzle_by_id()`。
  - `core/puzzles.py:137-176` 每次调用读取并解析 346 KB 的 `puzzles.json`，并对全部 48 题执行 `_validate_solution`（逐题重放走子合法性）；`puzzle_by_id` 又调用一次 `load_puzzles()` 遍历全部题目。
  - 本机实测：`load_puzzles()` 首次 56.2 ms、第二次 85.8 ms；`puzzle_by_id()` 56.2 ms。同步执行会阻塞同一 uvicorn worker 的事件循环（期间 WebSocket 房间广播/长轮询无法推进）。
  - `service/ratelimit.py:68-69` 只限制 `POST/PUT/PATCH/DELETE`，GET 全部放行；`:12-14` 默认限流值 0（关闭）。
- **影响**：无认证 GET 请求约 12–20 次/秒即可占满一个 worker 的 CPU/事件循环，属于低门槛可用性放大面；旧 Web 每次打开训练页还会串行请求多次 `/api/puzzles`。
- **建议**：在应用启动/lifespan 预加载题库到不可变缓存（按文件 mtime/内容失效），`puzzle_by_id` 基于内存索引；路由用 `asyncio.to_thread` 或直接读取预加载缓存，避免在事件循环里解析 JSON/重放走子；对 `/api/puzzles*`、`/api/daily` 考虑独立只读限流或反向代理层缓存。

### Q-07【P2】桌面端把云端偏好直接并入配置，`rule_options` 坏值仍可致崩溃

- **证据**：
  - `desktop/app.py:1944-1968` 登录时构造 `cloud_to_desktop` 映射，然后 `for cloud_key, value in data.get("preferences", {}).items(): local_key = cloud_to_desktop.get(cloud_key, cloud_key); if local_key in self.config: self.config[local_key] = value`；未映射键会按原键写入，而 `rule_options` 就在 `self.config` 中，因此服务端偏好可直接覆盖本地 `rule_options`。
  - `desktop/config.py:354-368` `load_config` 只对数值键调用 `_coerce_numeric`，并对 `background`/`piece_style` 做归一；`rule_options` 只保证在 `DEFAULTS` 中，未做值类型/范围校验。`sanitize_rule_options`（`:191-209`）只丢“对生效值无影响”的键，不等于类型收敛。
  - 复现：手改 v2 配置为 `{"rule_options":{"pawn_promotion":"false"}}` 后 `Game` 初始化抛 `ValueError`（同 Q-03 路径）；若为 `no_progress_draw_plies:"oops"`，则在下一次走子结算时抛 `TypeError`。
  - 该路径与云端偏好接口（Q-05）叠加：任意能写该账号偏好 JSON 的客户端/旧版本/服务端漏洞数据都会在下次桌面登录时落盘。
- **影响**：与 2.2.1 变更日志“手改坏的配置数值不再导致启动崩溃”的承诺相比，`rule_options` 仍是未覆盖的启动崩溃面；云端偏好缺少白名单与类型校验属于跨端信任边界缺口。
- **建议**：`/api/me/preferences` 定义允许的键、类型、枚举与范围（服务端与桌面映射共用）；桌面登录合并前逐项校验，只接受白名单键；`load_config` 对 `rule_options` 做严格类型解析（bool/int 范围）并丢弃非法键；加云偏好坏值不写坏配置、手改坏 `rule_options` 启动不崩的测试。

### Q-08【P2】桌面本地持久化非原子写盘，损坏后静默回落默认值

- **证据**：`desktop/config.py:407-408` `config_path().write_text(...)`；`desktop/storage.py:25` 保存棋局、`:113` 战绩、`:119` 重置战绩；`desktop/puzzle_store.py:120` 写用户题库，全部直接 `write_text` 覆盖目标文件，无临时文件 + `os.replace` + 备份。`load_config` 在 `OSError/ValueError/TypeError` 时直接 `return dict(DEFAULTS)`（`desktop/config.py:355-358`），不提示用户、也不尝试备份恢复。
- **影响**：进程被杀、断电、磁盘满时可能留下截断 JSON；配置丢失会一次性丢掉账号令牌/偏好/每日进度，棋谱与题库也可能变得不可读；且损坏被静默掩盖，用户难以察觉。
- **建议**：抽出 `atomic_write_text(path, content)`（同目录临时文件 + `flush/fsync` + `os.replace`，关键数据保留 `.bak`），用于配置、棋局、统计与题库；读取失败时先尝试 `.bak` 并提示，不静默覆盖；补写入中断（mock `replace` 抛错）与坏 JSON 恢复测试。

### Q-09【P2】Android WebView 安全加固不足

- **证据**：`android/AndroidManifest.xml:3` 同时启用 `android:usesCleartextTraffic="true"` 与 `android:allowBackup="true"`；`android/MainActivity.cs:18` 默认服务地址为明文 `http://10.0.2.2:8000/`；`:47-48` 设置 `AllowFileAccess = true` 与 `MixedContentMode = CompatibilityMode`；`:55` 无条件 `AddJavascriptInterface(gameBridge, "XionghanAndroid")`，Bridge 暴露 `SaveGame`、`RetryServer`、`OpenServerSettings`、`GetServerUrl`（`:372-391`）；全文件未覆写 `ShouldOverrideUrlLoading` 限制外链/来源。
- **影响**：用户若配置 HTTP 服务器或被中间人劫持，远程页面可调用 JS Bridge 并借助文件访问/混合内容能力扩大攻击面；`allowBackup=true` 允许备份应用数据（含本地令牌/设置）。
- **建议**：生产构建关闭全局 cleartext（仅 debug/本地开发通过 `network_security_config` 允许 `10.0.2.2`）；`MixedContentMode` 改为 `NeverAllow`；`AllowFileAccess=false`（如离线资源需 file 访问则限定目录）；JS Bridge 仅对受信来源注入/校验（拦截非白名单 URL 用外部浏览器打开）；评估 `allowBackup=false` 或加密备份；补 Android 侧静态/单测守卫。

### Q-10【P2】高风险外围代码缺少运行时测试，源码文本守卫可能假绿

- **证据**：`online/server.mjs` 仅被 `tests/test_webapp_online_options.py:3` 作为背景文字提及；该测试实际读取 `webapp/js/ui/app.js` 及两份内嵌 bundle，用 `source.index("function applyRemote(")` 切片并断言字符串出现次数（`:40-66`），不会启动 `server.mjs`，也不验证鉴权、房码、超时清理。`web/js/app.js` 相关测试主要为 `test_web_*.py` 的静态检查，没有 DOM 执行探针验证 `innerHTML` 转义。全仓 190 个测试文件中 63 个含 `read_text()` 并做源码/产物文本断言，其中部分（构建产物完整性、规则三端对齐）合理，但对运行时行为问题可能给出虚假安全感。
- **影响**：Q-01、Q-02、Q-03 均可能在测试全绿时存在；后续修复也可能被“字符串还在但行为已坏”的守卫放过。
- **建议**：为 `online/server.mjs` 增加 Node 集成测试（可用临时构建产物 + 随机端口启动真实进程，用 `fetch` 验证越权/房码/房间上限/等待者释放）；为旧 Web 增加最小 DOM 探针（Node + 轻量 DOM 替身或浏览器自动化）验证恶意标题/记谱不生成元素；把关键源码守卫逐步迁移为“行为测试 + 构建产物校验”双层。

### Q-11【P3】复杂度与可维护性热点

- **数据**（Python 函数长度 / 控制流节点近似计数）：
  - `core/benchmark.py:302 benchmark_match`：295 行 / 47 节点；
  - `desktop/ui/dialogs.py:145 SettingsDialog.__init__`：291 行 / 15 节点；
  - `desktop/app.py:253 MainWindow._build`：254 行 / 14 节点；
  - `desktop/app.py:1920 account_sync`：154 行 / 23 节点；
  - `desktop/app.py:927 _judge_puzzle`：120 行 / 22 节点；
  - `core/ai.py:518 _search`：105 行 / 28 节点；
  - `core/mcts.py:47 choose_move`：62 行 / 22 节点。
- **前端**：旧 `web/js/app.js` 562 行、96,758 字节，最长单行 2,231 字符，135 行超过 200 字符；`webapp/js/ui/app.js` 2,964 行（最长行 216 字符，整体可读性明显更好）。
- **建议**：优先把 `benchmark_match`、`account_sync`、`_judge_puzzle`、`SettingsDialog.__init__` 中的纯逻辑拆成可单测 helper；旧 Web 若继续保留，做一次格式化/输出转义重构；若确定退役，先移除服务挂载与相关前端入口。

### Q-12【P3】无引用公共定义

- **证据**：对 `src/tests/scripts` 做全词引用统计，以下函数除定义行外无引用：`core/daily.py:125 yesterday_of`、`desktop/ui/piece_assets.py:105 disk_radius`、`:226 cached_count`。
- **建议**：确认是否为预留 API；无用途则删除，或补直接单测说明契约。

### Q-13【P3】版本源仍需人工多处同步

- **证据**：`git grep 2.3.0` 仍命中 `src/xionghan_chess/__init__.py`、`package.json`、`deploy/docker-compose.yml`、`android/XionghanChessAndroid.csproj`、`android/Resources/assets/offline/welcome.html`、`packaging/version_info.txt`、`web/index.html`、`web/js/app.js`、`web/js/atlas.js`、`webapp/sw.js`（缓存名）等；历史提交 `76de99b`、`4d98288` 及 2.2.3 的 `version_info.txt` 漏改说明人工同步易错。
- **建议**：增加 `scripts/bump_version.py`（从 `__version__` 读取并生成/校验所有派生位置）或把缓存戳改为构建时注入；CI 保留现有漂移守卫作为兜底。

### Q-14【P3】文档与元数据漂移

- **证据**：`requirements.txt:1` 仍写 `# Xionghan Chess v1.5.0 unified install set`；`webapp/README.md:60` 写 `webapp/dist/index.html（约 267 KB，自包含）`，实际文件为 525,528 字节（约 513 KiB）；`docs/KNOWN_ISSUES.md:3` 声明“只记还没修……修好后删掉”，但 #4 内含 `已闭环（2026-11-12）`（`:72-76`），#6 标题直接写 `（已闭环，commit f059f04）`（`:98` 起）。
- **建议**：修正 `requirements.txt` 注释（或改为指向 `__version__` 的通用描述）、更新 webapp README 体积；清理 `KNOWN_ISSUES.md` 已闭环段落（移入 changelog/历史归档）；继续用文档门禁防止索引与 HEAD 漂移。

## 五、测试与门禁评估

| 项目 | 现状 | 判断 |
|---|---|---|
| 核心规则/引擎单测 | 190 个测试文件、23,032 行，主门禁 1,828 通过 | 强项；本轮未发现核心规则新 P0/P1 逻辑错误 |
| 静态质量门禁 | `ruff`、`mypy`、`check_undefined_names`、`check_annotations`、`compileall`、`node --check` | 基线通过；AST 扫描无 bare except/可变默认参数/危险调用 |
| 服务端路由 | `service/app.py` 认证/云棋谱/分析已下放线程池；题库路由未下放 | Q-06 为唯一显著事件循环阻塞点 |
| 前端产物门禁 | `test_service_http_policy.py`、`test_webapp_service_worker.py`、`sw_probe.mjs` | 2.3.0 新增护栏有效，未发现回归 |
| 联机 Node 后端 | 无运行时测试；仅前端源码切片断言 | 最大测试盲区（Q-02、Q-10） |
| 旧 Web XSS | 无转义/注入回归测试 | 与 Q-01 对应的高风险盲区 |
| 跨端构建一致性 | 多份 bundle/规则 fixtures 有源文本守卫 | 必要但不足，需补行为探针（Q-10） |

## 六、整改路线图（建议）

> 本轮不实施修复；以下批次均需遵守既有纪律：不改 `RULE_VERSION`、不推远端、按批次本地提交、全量门禁通过后再交付。建议版本 `2.4.0`（含 API 校验与联机鉴权协议变化；若仅做兼容性修复可评估 `2.3.1`）。

1. **B0 · P1 立即整改（优先）**
   - Q-01：旧 Web 输出编码/改用 DOM API；评估令牌存储；补 XSS 探针测试；明确 `web/` 保留或下线策略。
   - Q-02：`online/server.mjs` 引入座位 token、服务端推导颜色、`crypto` 房码、房间上限、waiters 清理、CORS/异常处理收紧；补真实 HTTP 集成测试（需要临时生成 `online/core` 与 `online/public`）。
   - Q-03：`_apply_restart` / `_apply_restart_response` 统一走严格 `validate_rule_options`，校验失败不改房间状态；补 WebSocket/房间级回归。
2. **B1 · P2 边界与可靠性加固**
   - Q-04：`game_from_document` 完整性校验（唯一坐标、king 唯一、数量/长度上限、严格类型）。
   - Q-05：请求模型与账号/偏好存储长度与白名单校验。
   - Q-06：题库缓存/预加载 + 线程卸载 + GET 限流/缓存策略。
   - Q-07：偏好键白名单 + 桌面端逐项校验；`load_config` 严格收敛 `rule_options`。
   - Q-08：桌面配置/棋局/统计/题库原子写盘与坏档恢复提示。
   - Q-09：Android cleartext/mixed content/文件访问/Bridge/外链隔离加固。
   - Q-10：补齐联机服务与旧 Web 运行时测试，逐步替代脆弱源码切片守卫。
3. **B2 · P3 质量还债**
   - Q-11：热点函数拆分，旧 Web 格式治理/退役决策。
   - Q-12：清理孤儿 helper。
   - Q-13：版本同步脚本/构建注入。
   - Q-14：修正依赖注释、webapp README 体积声明、清理 KNOWN_ISSUES 已闭环项。

**统一验收门禁**：主门禁 `pytest tests/ -m "not slow"`（基线 1828 passed / 22 skipped / 15 deselected）；S1–S6 产物链（`gen_web_profiles --check` → `build_webapp_bundle --check` → `gen_rule_fixtures --check` → `gen_puzzle_data --check` → Node 护栏）；`ruff` / `mypy` / `check_undefined_names.py` / `check_annotations.py` / `compileall` / `node --check` / `desktop_smoke.py`；每个 Q 项至少新增 1 条行为级回归测试。

## 七、追踪矩阵

| ID | 级别 | 核心证据（文件:行） | 本轮验证方式 | 整改批次 | 状态 |
|---|---|---|---|---|---|
| Q-01 | P1 | `web/js/app.js:80,112,205,326,329,333-334`；`service/app.py:56,765-774` | 源码审读 + 调用链复核 | B0 | 已整改（`esc()`+HttpOnly Cookie；DOM 探针） |
| Q-02 | P1 | `online/server.mjs:47,68-80,99,150-217,251` | 源码逐行审读 + 测试检索 | B0 | 已整改（seatToken/限流/CORS/Node 集成测试） |
| Q-03 | P1 | `service/rooms.py:541-549,557-564`；`service/app.py:283-308` | 临时 Python 复现坏 options 异常 | B0 | 已整改（`validate_rule_options` 前置校验+回归） |
| Q-04 | P2 | `core/storage.py:147-204` | 临时 Python 构造缺王/重格文档复现 | B1 | 已整改（结构与上限校验） |
| Q-05 | P2 | `service/app.py:188-191,205-217`；`service/accounts.py:93-98,146-153,181-207` | 模型/存储源码审读 | B1 | 已整改（字段上限+共享偏好白名单） |
| Q-06 | P2 | `service/app.py:726-760`；`core/puzzles.py:137-176`；`service/ratelimit.py:68-69` | 本机计时探针（56–86 ms/次） | B1 | 已整改（缓存/预加载/`to_thread`/独立限流） |
| Q-07 | P2 | `desktop/app.py:1944-1968`；`desktop/config.py:354-368`；`core/profiles.py:116-132` | 源码审读 + 坏 options 复现 | B1 | 已整改（云偏好白名单+配置收敛） |
| Q-08 | P2 | `desktop/config.py:407-408`；`desktop/storage.py:25,113,119`；`desktop/puzzle_store.py:120` | 源码审读 | B1 | 已整改（原子写盘+`.bak` 恢复） |
| Q-09 | P2 | `android/AndroidManifest.xml:3`；`android/MainActivity.cs:18,47-48,55,372-391` | 源码审读 | B1 | 已整改（WebView 加固；C# 未编译，静态守卫） |
| Q-10 | P2 | `tests/test_webapp_online_options.py:1-66`；全仓测试统计 | 测试源码审读 + 运行方式核对 | B1 | 已整改（Node/旧 Web DOM/`net.js` 运行时探针） |
| Q-11 | P3 | `core/benchmark.py:302`；`desktop/ui/dialogs.py:145`；`desktop/app.py:253,927,1920`；`core/ai.py:518`；`web/js/app.js` | AST 扫描 + JS 行宽统计 | B2 | 已整改（benchmark/ai/mcts/桌面热点已拆；旧 Web 紧凑格式定为文本守卫契约） |
| Q-12 | P3 | `core/daily.py:125`；`desktop/ui/piece_assets.py:105,226` | 全词引用扫描（src/tests/scripts） | B2 | 已整改（孤儿 helper 已删） |
| Q-13 | P3 | 版本源多处；`git log` 版本修复记录 | `git grep 2.3.0` + 提交历史 | B2 | 已整改（`scripts/sync_version.py`） |
| Q-14 | P3 | `requirements.txt:1`；`webapp/README.md:60`；`docs/KNOWN_ISSUES.md:3,72-76,98` | 文件原文核对 | B2 | 已整改（元数据/README/归档收口） |

## 八、本轮复核与限制

- 本轮未运行全量 pytest 与 S1–S6 产物链（业务代码零改动，沿用 `387b794` 已验收结果）；所有发现均来自源码静态审读、既有门禁结果与临时只读探针。
- `online/server.mjs` 因 `online/core` 与 `online/public` 是构建派生目录、当前工作树不保留，未直接拉起服务；其发现均给出具体行号，按 Q-02/Q-10 的整改要求补真实运行测试后再做行为验收。
- 旧 Web 令牌暴露与 XSS 未在真实浏览器执行 PoC（避免触发真实账号会话）；调用链与可控输入已逐点核对，修复时须以 DOM 探针测试固化。
- 历史已登记边界（K4 不可认证、K3-a 未达标、K5 未测、WASM 决策、S4 重标定成本）不在本轮重复计为新缺陷。

### 整改后复核（2026-12-20 · v2.4.0）

- 主门禁：`pytest tests/ -m "not slow"` → **1857 passed / 22 skipped / 15 deselected**（较审计基线 +29 条新增回归/运行时测试）。
- 静态门禁：`ruff check .` 全绿；`mypy`（core+service strict，28 source files）零错误；`check_undefined_names.py` / `check_annotations.py`（98.3%）/ `compileall` / `node --check` 通过；`scripts/sync_version.py --check` 报告 2.4.0 派生物一致。
- 产物链：S1–S6 按序重建并校验通过（`gen_web_profiles` → `build_webapp_bundle` → `gen_rule_fixtures` → `verify-rules` / `--selftest` / `verify-movegen` / `verify-position-key` / `verify-bundle`）；`desktop_smoke.py`（offscreen）`DESKTOP_SMOKE_OK`。
- 限制：Android C#/APK 构建未在本机执行（仅源码/清单/网络配置静态守卫）。
- 后续收尾（同日）：`Q-11` 剩余热点已全部拆分；旧 Web 紧凑格式经评估为 40+ 条源码守卫依赖的刻意约定，保留不重排。`release/匈漢象棋-2.4.0-桌面版.exe` 已构建并通过 `probe_exe.py` 冒活，随 v2.4.0 GitHub Release 发布。详见 [PROJECT_LOG_2026-12-20.md](PROJECT_LOG_2026-12-20.md)。