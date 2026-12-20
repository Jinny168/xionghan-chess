"""桌面端界面文案的英文对照（问题 P1-J）。

## 为什么用「中文原文」当 key

codebase 里已有 45 处 `'中文' if lang!='en' else 'English'` 的内联三元，再给
每个字符串另起一套 `desktop.xxx` 键名，只会让「代码里写了什么」和「语言包里
是什么」越离越远。这里用 gettext 的 msgid 思路：**中文原文就是键**，
英文查表替换。好处：

- 代码保持可读，改文案时不用同步改两处；
- 漏翻的字符串会原样显示中文（降级而不是崩溃），且能被
  `tests/test_desktop_i18n_keys.py` 扫出来；
- 表只有一份，审校英文时不用在源码里翻。

## 覆盖范围

只覆盖**桌面端写死的中文**。棋子字形（`theme.NAMES` 的 `漢/俥/傌…`）是棋子的
视觉本体，任何语言下都必须是中文，不在本表内。带变量的句子走 `dlf()`，
模板用 `{name}` 占位。
"""

from __future__ import annotations

# 当前界面语言。桌面端同一时刻只有一种语言，且 `apply_appearance()` 会在
# 语言变更后重建界面，所以这里用一个模块级状态而不是给每个调用点加参数。
_LANGUAGE = "zh-CN"

EN: dict[str, str] = {
    # ---- 菜单 / 主界面 ----
    "残局与排局训练": "Endgame & set-play drills",
    # 2.2.0 轻量模式预设：老用户的一次性提示（不改用户档位）
    "新增「轻量模式」预设：保留「射」等增强走法，只关掉入侵取胜、兵卒复活、三线吃子三条额外规则，更适合上手。可在设置里切换。": (
        "New “Light mode” preset: keeps enhanced moves like the archer, and only turns off the three extra rules — "
        "invasion victory, pawn resurrection, and three-line capture. Easier to pick up; switch in Settings."
    ),
    # D4 首跑引导（状态栏横幅）
    "① 选对手：右侧面板有人机 / 双人 / 联机": "① Pick an opponent: AI / two players / online (right panel)",
    "② 走一步：点自己的棋子，再点落点": "② Move: click your piece, then its destination",
    "③ 卡住了：训练里有每日一题，做题时状态栏有提示": "③ Stuck? Training has a daily puzzle; the hint sits in the status bar",
    # C3 第②步的静态示意棋子：不新增步数，只在这行挂一个徽记样例
    "徽记示例：射 ✦○（四角星+细环）": "Badge sample: archer ✦○ (four-point star + thin ring)",
    # C2 两段式提示（先指子、再指招）
    "提示": "Hint",
    "先指子，再指招": "Piece first, then the move",
    "再看落点": "Where to",
    "没有更多提示": "No more hints",
    "卡住了？": "Stuck?",
    "翻转棋盘": "Flip board",
    "账号与云同步": "Account & cloud sync",
    "对局统计": "Statistics",
    "检查更新": "Check for updates",
    "打开自动保存目录": "Open autosave folder",
    "登场棋子配置": "Starting pieces",
    "创建局域网房间": "Create LAN room",
    "加入局域网房间": "Join LAN room",
    "观战局域网房间": "Spectate LAN room",
    "本机对局": "Local game",
    "旁观对局": "Spectate",
    # P1-5 双 AI 观战
    "双 AI 观战": "Watch AI vs AI",
    "退出观战": "Exit watch",
    "单步": "Step",
    "慢速": "Slow",
    "中速": "Normal",
    "快速": "Fast",
    "复盘": "Review",
    "当前棋局还没有棋谱": "No moves to review yet",
    "导出棋局": "Export game",
    "导入棋局": "Import game",
    "匈汉棋谱 (*.xhgame);;JSON (*.json)": "Xionghan game (*.xhgame);;JSON (*.json)",
    "匈汉棋谱 (*.xhgame *.fen *.json)": "Xionghan game (*.xhgame *.fen *.json)",
    "当前棋局.xhgame": "current-game.xhgame",
    "导出失败": "Export failed",
    "导入失败": "Import failed",
    "打开目录失败": "Could not open folder",
    "棋谱读取失败": "Could not read game file",
    "AI 异常": "AI error",
    # 箭号 ↕ 不在随包字体子集里（GB2312 之外），英文侧不要带它
    "翻转": "Flip",
    "红方": "Red",
    "黑方": "Black",
    # P1-11 侧栏折叠框标题（原来是一行裸 QLabel 小标题）
    "阵亡子力": "Captured pieces",
    # P0-2 常规对局的下一步提示（只高亮，不落子）
    "提示下一步": "Suggest a move",
    "算一步推荐着法，不替你落子": "Compute a suggested move — it will not play it for you",
    "观战中不能提示": "No hints while watching a game",
    "这局已经结束": "This game is already over",
    "还没轮到你": "Not your turn yet",
    "这一步没算出推荐着法": "No suggestion for this position",
    "这一步": "this move",
    # P0-4 首次选中「射」时的一次性星轨引导
    "射的星位决定它能打多远": "An archer's star points decide how far it can strike",
    # ---- 对局操作 ----
    "认输": "Resign",
    "确认认输并结束当前对局？": "Resign and end this game?",
    "提和": "Offer draw",
    "确认以和棋结束当前对局？": "End this game as a draw?",
    "悔棋": "Undo",
    "暂停": "Pause",
    "复活": "Resurrect",
    "当前没有可用的兵卒复活位置": "No pawn can be resurrected right now",
    "非法走棋": "Illegal move",
    "兵卒升变": "Pawn promotion",
    "选择升变棋子": "Choose promotion piece",
    "提示：": "Hint: ",
    # ---- 联机 ----
    "网络": "Network",
    "连接尚未建立": "Not connected yet",
    "聊天": "Chat",
    "聊天仅在联机房间中可用": "Chat is only available in online rooms",
    "发送快捷短语": "Quick phrases",
    "音效风格": "Sound pack",
    "经典": "Classic",
    "网页合成": "Web synth",
    "输入聊天内容": "Type a message",
    "发送": "Send",
    "房间号": "Room code",
    "观战房间": "Spectate room",
    "加入房间": "Join room",
    "观战失败": "Spectating failed",
    "网络请求失败": "Network request failed",
    "桌面玩家": "Desktop player",
    "桌面观众": "Desktop spectator",
    "玩家": "Player",
    # ---- 账号 / 云同步 ----
    "账号": "Account",
    "账号与云同步 ": "Account & cloud sync",
    "登录": "Sign in",
    "注册": "Register",
    "用户名": "Username",
    "密码": "Password",
    "账号资料": "Profile",
    "显示名称": "Display name",
    "账号头像": "Avatar",
    "默认头像": "Default avatar",
    "外部 URL": "External URL",
    "头像 URL": "Avatar URL",
    "选择头像": "Choose avatar",
    "云同步": "Cloud sync",
    "选择操作": "Choose an action",
    "退出登录": "Sign out",
    "修改资料与头像": "Edit profile & avatar",
    "上传当前棋局": "Upload current game",
    "当前棋局已上传": "Current game uploaded",
    "同步外观偏好": "Sync appearance",
    "偏好设置已同步": "Preferences synced",
    "查看云端棋谱": "View cloud games",
    "云端棋谱": "Cloud games",
    "暂无云端棋谱": "No cloud games yet",
    "已收藏": "Saved",
    "未收藏": "Not saved",
    "云同步失败": "Cloud sync failed",
    # ---- 文档 / 对话框 ----
    "规则文档": "Piece rules",
    "帮助文档": "Help",
    "关于文档": "About",
    "关闭": "Close",
    "确认": "OK",
    "打开目录": "Open folder",
    "继续对局": "Resume game",
    "本地棋谱库": "Local game library",
    "暂无本地棋谱；结束对局后将自动保存到这里": "No saved games yet; finished games are saved here automatically",
    "正在分析对局…": "Analysing game…",
    "分析失败": "Analysis failed",
    "最佳": "Best",
    "良好": "Good",
    "欠准": "Inaccuracy",
    "失误": "Mistake",
    "严重失误": "Blunder",
    # E2 复盘报告阶段标签与归纳句
    "开局": "Opening",
    "中局": "Middlegame",
    "残局": "Endgame",
    "本局各阶段失分分布较为平均。": "Losses are spread fairly evenly across phases.",
    "本局可复盘的手数不足，未形成阶段归纳。": "Not enough reviewed moves for a phase summary.",
    # P0-1 呈现轻量非权威：只给档位与相对走势，不给分值（措辞与 webapp 的同名文案对齐）
    "失分较多的手：": "Moves with heavier losses:",
    "走势样本不足，未作归纳": "Not enough samples for a trend summary",
    "中段一度吃紧后转好": "Tight in the middle, then recovered",
    "中段一度吃紧，末段仍未回到开局局面": "Tight in the middle, still below the opening position",
    "开局之后逐步转入吃紧": "Gradually tighter after the opening",
    "整体逐步转为宽松": "Gradually more comfortable overall",
    "整体大致保持平稳": "Broadly steady throughout",
    "浅层参考：依据本机浅层搜索，仅供参考。": "Shallow reference: based on a local shallow search, for reference only.",
    "逐手档位（浅层参考）：": "Per-move grades (shallow reference):",
    "沙盘不可用": "Sandbox unavailable",
    "关键手试走（浅层参考）": "Try key moves (shallow reference)",
    "点档位标签：从该手之前的局面试走，不写回棋谱": (
        "Click a grade tag to try from the position before that move; nothing is written back to the record"
    ),
    "从该手之前的局面试走；不写回棋谱": "Try from the position before this move; nothing is written back",
    "该手之前局面无法构造沙盘，暂不可试走": "The position before this move cannot be sandboxed, so trial is disabled",
    # ---- 训练 / 题库 ----
    "导入题库": "Import puzzles",
    "题库导入": "Puzzle import",
    "题库导入失败": "Puzzle import failed",
    "题库文件里没有任何题目": "The puzzle file contains no puzzles",
    "再想想": "Not quite",
    "过关": "Solved",
    "训练完成，可继续自由对弈": "Training complete; free play resumed",
    # 主题筛选（与难度互斥，避免两个筛选项叠加困惑）
    "全部难度（按主题）": "All difficulties (by theme)",
    "全部主题": "All themes",
    "围杀": "Siege",
    "守和": "Defence / draw",
    "射星轨": "Archer star lanes",
    "兵复活": "Pawn resurrection",
    "入宫速胜": "Palace invasion",
    "三连吃": "Triple capture",
    "主题与难度二选一：选主题后难度不限；改回难度会清空主题": (
        "Theme and difficulty are one choice at a time: picking a theme drops the difficulty filter; "
        "picking a difficulty clears the theme"
    ),
    # ---- 音效 ----
    "部分音效无法播放：": "Some sounds could not play: ",
    "音效加载/播放失败（文件缺失或格式不支持）": "failed to load or play (missing file or unsupported format)",
    "背景音乐加载失败": "background music failed to load",
    "音效不可用：": "Audio unavailable: ",
    # ---- 设置 ----
    "首屏显示开关": "Visible cues on start",
    "原色（无背景图片）": "Plain (no background)",
    "微软雅黑": "Microsoft YaHei",
    "楷体": "KaiTi",
    "宋体": "SimSun",
    "仿宋": "FangSong",
    # ---- 棋子图谱 ----
    "预览三风格": "Preview all styles",
    "常规棋子": "Standard pieces",
    "特色棋子": "Signature pieces",
    # 缺图格左下角的小标：这枚子当前是字形回退，不是美术
    "字": "glyph",
    # ---- 更新 ----
    "发现新版本": "Update available",
    "打开下载页": "Open download page",
    "以后再说": "Later",
    "已是最新版本": "Up to date",
    "检查更新失败": "Update check failed",
    "更新信息无法解析，请稍后再试。": "Could not read the update manifest. Please try again later.",
    "更新信息格式无法识别": "Unrecognized update manifest",
}

# 带变量的句子。中文模板即 key；英文侧用同样的 {占位符}。
TEMPLATES: dict[str, str] = {
    "吃掉{names}！": "Captured: {names}!",
    "先看这一枚：{name}": "Look at this piece: {name}",
    # P0-2 常规对局提示：`{move}` 是既有记谱函数的输出（Game.notation）
    "提示：{move}": "Hint: {move}",
    "提示算不出来：{detail}": "Could not compute a hint: {detail}",
    # G2c：调用方没给 on_error 的请求，失败一律落到 FeedbackBar（不再弹模态）
    "网络请求失败：{detail}": "Network request failed: {detail}",
    "棋局已保存：{path}": "Game saved: {path}",
    "已载入：{path}": "Loaded: {path}",
    "当前版本 {version}，最新版本 {latest}": "Current {version}, latest {latest}",
    "当前版本 {version} 已是最新。": "You are on the latest version ({version}).",
    "没能连上更新服务器：{detail}": "Could not reach the update server: {detail}",
    "已登录：{name}": "Signed in as {name}",
    "内置头像 {index}": "Built-in avatar {index}",
    "正解！《{title}》已解出。": "Correct — “{title}” solved.",
    "正解，继续第 {cursor}/{total} 手": "Correct — step {cursor}/{total}",
    "训练《{title}》第 {cursor}/{total} 手": "Puzzle “{title}” step {cursor}/{total}",
    "红方 {red} 枚 · 黑方 {black} 枚": "Red {red} · Black {black} pieces",
    "第 {step} 步 ·": "Move {step} ·",
    "· 损失 {loss}": "· loss {loss}",
    "文件：{path}": "File: {path}",
    "棋谱目录：{path}": "Game folder: {path}",
    "自定义题库读取失败（已忽略）：{exc}": "Could not read the custom puzzle bank (ignored): {exc}",
    "自定义题库主文件缺失，已从备份恢复。": "Custom puzzle bank file missing; restored from backup.",
    "自定义题库主文件损坏，已从备份读取：{exc}": "Custom puzzle bank file damaged; loaded from backup: {exc}",
    "配置文件读取失败，使用默认配置：{path} ({detail})": "Could not read config file; using defaults: {path} ({detail})",
    "配置文件不是 JSON 对象，使用默认配置：{path}": "Config file is not a JSON object; using defaults: {path}",
    "配置文件损坏，已从备份恢复：{path}": "Config file was damaged; restored from backup: {path}",
    "棋谱文件损坏，已从备份恢复：{path}": "Game file was damaged; restored from backup: {path}",
    "统计文件损坏，已从备份恢复：{path}": "Statistics file was damaged; restored from backup: {path}",
    "统计文件读取失败，使用默认统计：{path} ({detail})": "Could not read statistics file; using defaults: {path} ({detail})",
    "已导入 {added} 条题目{suffix}。当前自定义题库共 {total} 条。": "Imported {added} puzzle(s){suffix}. Custom bank now has {total}.",
    "没有新增题目（{skipped} 条 id 已存在）。": "Nothing new added ({skipped} id(s) already exist).",
    "，{skipped} 条已存在跳过": ", {skipped} skipped as duplicates",
    # 终局副作用失败：写盘异常 / 题面与解法对不上，都必须让玩家看见
    "战绩保存失败：{detail}": "Could not save statistics: {detail}",
    "这一手没能退回：{detail}": "Could not take that move back: {detail}",
    "对手应着无法落子，本题已中止：{detail}。可从训练列表重新选题。": (
        "Opponent reply could not be played; puzzle aborted: {detail}. "
        "You can pick another puzzle from the training list."
    ),
    "自动重连失败，请重新加入房间": "Reconnect failed, please rejoin the room",
    "网络中断，正在重连": "Connection lost, reconnecting",
    "{profile} · {plies} 手": "{profile} · {plies} moves",
    "{ply}. {notation} · {quality}": "{ply}. {notation} · {quality}",
    "第 {step} / {total} 步 · {notation}": "Move {step} / {total} · {notation}",
    "背景 {index}": "Background {index}",
    "未知档位「{name}」，已回落到默认": "Unknown level “{name}” — reverted to the default",
    "旧档位「初级」已并入入门": "The old “Easy” tier now uses Beginner",
    "旧档位「专家」已并入高级": "The old “Expert” tier now uses Hard",
    "旧档位「大师」已并入高级": "The old “Master” tier now uses Hard",
    "{exc}\n\n文件：{path}": "{exc}\n\nFile: {path}",
    "对局结束": "Game over",
    # E2 复盘报告模板
    "本局共复盘 {ply} 手。": "Reviewed {ply} move(s).",
    "本局出现 {total} 处非最佳手（欠准 {a}、失误 {b}、严重失误 {c}）。": "Non-best moves: {total} (inaccuracy {a}, mistake {b}, blunder {c}).",
    # P0-1：关键手只报档位，不报分值
    "第 {ply} 手 {notation} · {quality}。": "Move {ply} {notation} · {quality}.",
    "胜率走势：{trend}。": "Win-rate trend: {trend}.",
    # 满上限提示，措辞与 webapp 的 analysis.capped 一致
    "（仅分析前 {n} 手）": "(first {n} plies only)",
    "无法构造沙盘：{reason}": "Could not build the sandbox: {reason}",
    "本局失分集中在{phase}阶段。": "Losses concentrated in the {phase} phase.",
    # 复盘关键手试走按钮（dlf 的 key 必须在 TEMPLATES，放 EN 表不会被查到）
    "第 {ply} 手 · {quality} · 试走": "Move {ply} · {quality} · try",
    # 训练主题空态：{theme} 是已翻译的主题名
    "题库暂无「{theme}」主题的题；切回「全部主题」可看全部题目": (
        "No puzzles tagged “{theme}” yet; switch back to “All themes” to see everything"
    ),
}

# 训练主题下拉的**原文**标签（中文原文即 dl() 的 key，英文走 EN 表）。
# 放在这里而不是 dialogs.py：`test_desktop_texts` 禁止 UI 模块出现裸中文字面量，
# 而下拉必须在 `addItem` 时按当前语言调 dl()（模块导入时的语言未必是最终语言），
# 所以 UI 只持有这里的 key。它们是文案源，不是题库标签，别和 PUZZLE_THEME_TAGS 混用。
TRAINING_THEME_LABELS: dict[str, str] = {
    "all": "全部主题",
    "siege": "围杀",
    "defense": "守和",
    "archer": "射星轨",
    "theme_pawn_resurrection": "兵复活",
    "palace_rush": "入宫速胜",
    "triple_capture": "三连吃",
}

# E2 复盘报告：质量分类 id → 中文标签（中文原文即 key，英文走 EN 表）。
QUALITY_LABELS = {
    "best": "最佳",
    "good": "良好",
    "inaccuracy": "欠准",
    "mistake": "失误",
    "blunder": "严重失误",
}

# E2 复盘报告：阶段 id → 中文阶段名。
PHASE_NAMES = ("开局", "中局", "残局")


# P1-5 双 AI 观战三档调速标签（中文原文即 key，英文走 EN 表）。
SPECTATE_SPEED_LABELS = ("慢速", "中速", "快速")


def set_language(language: str) -> None:
    """由界面在启动与语言变更时调用（`apply_appearance()`）。"""
    global _LANGUAGE
    _LANGUAGE = "en" if language == "en" else "zh-CN"


def current_language() -> str:
    return _LANGUAGE


# 旧档位并入提示。放在这里而不是 dialogs：`test_desktop_texts` 禁止 UI 模块出现
# 未包 `dl()` 的中文字面量，而这个映射需要**运行时**按当前语言翻译。
_DIFFICULTY_ALIAS_HINTS = {
    "easy": "旧档位「初级」已并入入门",
    "expert": "旧档位「专家」已并入高级",
    "master": "旧档位「大师」已并入高级",
}


def difficulty_alias_hint(value: str) -> str | None:
    """旧档位 → 提示文案（已按当前语言翻译）；非旧档返回 None。"""
    text = _DIFFICULTY_ALIAS_HINTS.get(value)
    return dl(text) if text else None


def dl(text: str) -> str:
    """translate label：英文模式查表，其余原样返回。

    查不到就返回中文原文 —— 宁可显示一句中文，也不要显示空串或键名。
    """
    if _LANGUAGE != "en":
        return text
    return EN.get(text, text)


def dlf(template: str, **values: object) -> str:
    """带变量的文案。中文模板即 key，英文侧用同一组占位符。"""
    pattern = TEMPLATES.get(template, template) if _LANGUAGE == "en" else template
    try:
        return pattern.format(**values)
    except (KeyError, IndexError):
        # 占位符对不上时退回中文模板，不让界面因为一个漏填的变量崩掉
        return template.format(**values)
