from __future__ import annotations

import datetime
import os
import sys
import threading
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QFont, QIcon, QKeySequence, QPalette
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from xionghan_chess import __version__
from xionghan_chess.core.ai import (
    EXPECTED_MOVE_SECONDS,
    WATCHDOG_SECONDS,
    ChessAI,
    Difficulty,
    normalize_difficulty,
    should_accept_draw,
)
from xionghan_chess.core.avatars import BUILTIN_AVATARS, avatar_asset_name
from xionghan_chess.desktop.snapshot_guard import should_accept_snapshot

# 聊天区上限：长局只追加不清空会让内存线性涨（审计 2-1）。
CHAT_HISTORY_LIMIT = 200

# P1-5 双 AI 观战：三档调速（每手间隔毫秒），慢 / 中 / 快。
SPECTATE_SPEED_MS = (1200, 600, 250)
from xionghan_chess.core.game import Game, GameError
from xionghan_chess.core.model import Color, GameState, Move, PieceType, Position, is_big_capture
from xionghan_chess.core.preferences import sanitize_preferences
from xionghan_chess.core.profiles import RULE_VERSION, action_visible
from xionghan_chess.core.storage import game_document, game_from_document
from xionghan_chess.core.taunts import select_taunt, swing_scene, taunt_allowed, taunts
from xionghan_chess.i18n import t

from ..core import daily as daily_quiz
from ..core.puzzles import load_puzzles
from . import crashlog, net, training_store
from . import training as puzzle_judge
from . import update as version_check
from .audio import DesktopAudio

# `settings` 别名而非 `config`：本类实例上有一个 `self.config`（用户配置字典），
# 若把模块导入成 `config`，方法体里的 `games_dir()` 会先命中**模块**
# 而 `self.config` 是属性 —— 两者同名极易读错，故模块一律走 `settings.`。
from .config import (
    GAME_BREAKING_KEYS,
    games_dir,
    load_config,
    save_config,
    settings_differ_in_game_breaking_keys,
)
from .storage import (
    autosave_game,
    load_game,
    load_statistics,
    record_result,
    reset_statistics,
    save_game,
)
from .texts import SPECTATE_SPEED_LABELS, dl, dlf, set_language
from .ui import theme
from .ui.action_icons import action_icon
from .ui.board_widget import THINKING_TICK_MS, BoardWidget
from .ui.collapsible import CollapsibleBox
from .ui.dialogs import (
    GLYPH_STYLE_DATA,
    DocumentDialog,
    GameLibraryDialog,
    HandicapDialog,
    ReplayDialog,
    SettingsDialog,
    TrainingDialog,
)
from .ui.feedback import DEFAULT_LEVEL, DEFAULT_TIMEOUT_MS, FeedbackBar
from .ui.piece_atlas import PieceAtlasDialog
from .ui.workers import AIWorker, HintWorker, HttpWorker


def build_result_dialog(
    parent: QWidget, title: str, text: str, lang: str, *, allow_again: bool
) -> tuple[QMessageBox, QPushButton | None]:
    """构建「对局结束」对话框，返回 `(对话框, 再来一局按钮)`。

    单独抽出来有两个原因：
    1. 测试要能在**不 exec** 的情况下检查按钮文案与角色；
    2. `QMessageBox.information(...)` 是静态便捷函数，加不了自定义主按钮，
       而右键 / Enter 两条入口都需要「再来一局」成为默认按钮。
    """
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setText(text)
    box.setIcon(QMessageBox.Icon.Information)
    again: QPushButton | None = None
    if allow_again:
        again = box.addButton(t("action.play_again", lang), QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(again)
    box.addButton(t("action.close", lang), QMessageBox.ButtonRole.RejectRole)
    return box, again


def show_result_dialog(parent: QWidget, title: str, text: str, lang: str, *, allow_again: bool) -> bool:
    """展示结果对话框，返回用户是否点了「再来一局」。

    ⚠️ 这是**模态**调用：测试必须 patch 这个函数（或 `build_result_dialog`），
    否则 offscreen 下会永久挂住。原来测试 patch `QMessageBox.information`，
    换成自定义按钮后那个 seam 不再成立，所以把它收敛到这一个函数上。
    """
    box, again = build_result_dialog(parent, title, text, lang, allow_again=allow_again)
    box.exec()
    return again is not None and box.clickedButton() is again


class _SquareHost(QWidget):
    """把子控件锁成**正方形**并居中：长边两侧留白 = (宿主长边 − 正方形)/2。

    为什么不改 `BoardWidget` 自身：格子算法（`board_geometry`）按控件矩形摊格，
    控件一旦非正方，格子就是矩形；这里只改"棋盘控件占多大"，算法一行不动。
    """

    def __init__(self, child: QWidget) -> None:
        super().__init__()
        self._child = child
        child.setParent(self)
        self.setMinimumSize(320, 320)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        side = min(self.width(), self.height())
        self._child.setGeometry((self.width() - side) // 2, (self.height() - side) // 2, side, side)
        super().resizeEvent(event)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        theme.load_bundled_fonts()
        self.config = load_config()
        self.session_color = Color(self.config["human_color"])
        set_language(self.config.get("language", "zh-CN"))
        self.game = None
        self.cancel = threading.Event()
        self.pool = QThreadPool.globalInstance()
        self.network = None
        self.network_base = None
        self.room_id = None
        self.token = None
        self.revision = 0
        self.spectator = False
        self.network_reconnect_attempts = 0
        self.network_closing = False
        self._handled_draw_offer = None
        self._handled_undo_offer = None
        self.audio = DesktopAudio()
        self._stats_recorded = False
        self._autosaved = False
        # 自动存档失败只在**首次**提示：失败后会每 250ms 重试，不能每轮都刷一次反馈条。
        self._autosave_notify_failed = False
        self._shown_result = False
        self._play_again_pending = False
        self._reset_taunt_ledger()
        # P1-B：界面刷新快照（棋盘/棋谱/阵亡/将军），换局时必须清空
        self._reset_ui_cache()
        # 思考态读条：100ms 只负责让棋盘重绘，**start_ai 起、finish_ai 止**，不常驻。
        self.thinking_timer = QTimer(self)
        self.thinking_timer.setInterval(THINKING_TICK_MS)
        self.thinking_timer.timeout.connect(self._tick_thinking)
        # 连对挑战：单题思考计时（60s 柔性提醒跳过），独立于 AI 读条定时器。
        self.streak_timer = QTimer(self)
        self.streak_timer.setInterval(1000)
        self.streak_timer.timeout.connect(self._tick_streak_skip)
        # S2-7 配套：非 None 时表示正处在「残局题」里，`human_move` 要判对错。
        self.puzzle_session = None
        # 这道题是不是「每日一题」——只有它是，过关才更新连续天数（见 `_judge_puzzle`）。
        self.puzzle_is_daily = False
        # 批次 A：计分态（连对挑战 / 每日一题）屏蔽一切文字提示；章节闯关 scored=False，
        # 文字提示可用且计入星级。星轨层由 configure_board 对所有题目态一律关闭（P1-7）。
        self.puzzle_scored = False
        # 连对挑战会话（一错即止）：{pool, index, used, count, threshold}；非连对态为 None。
        self.streak_session = None
        # P1-5 双 AI 观战：纯本地演示，双方都由现有 AI worker 落子；进入前的对局整体
        # 保留在 `_spectate_restore`，退出逐项还原，演示局写在另一个 Game 对象上，不污染原棋谱。
        self.spectating = False
        # P0-2 常规对局提示：请求号（丢弃过期结果）+ 发请求时的棋谱长度（判局面是否变了）
        self._hint_request_id = 0
        self._hint_plies: int | None = None
        # 在飞的 HintWorker 强引用集合（见 `show_move_hint`：不保住它，回调会静默丢失）。
        # 原为单槽 `_hint_worker`，连发两次提示时旧 worker 被顶掉 —— 回调是否到达全看 Qt
        # 心情（`_discard_http_worker` 有实测说明）。现与 `_pending_http` 同构：集合保活，
        # 落地后由 `_discard_hint_worker` 摘除（清理槽必须连在用户回调之后）。
        self._hint_workers: set[HintWorker] = set()
        # G2c：在飞的 HTTP worker。**保活到回调落地**，落地即摘除（set 用 `discard`，
        # 幂等且不抛 ValueError）。见 `_request_json_async` / `_discard_http_worker`。
        self._pending_http: set[HttpWorker] = set()
        # P0-4：本次选中是否是「射星轨一次性引导」临时打开的开关
        self._star_intro_temp = False
        self._spectate_restore: Game | None = None
        self._spectate_paused = False
        self._spectate_step_only = False
        self._spectate_speed = 1
        self._spectate_timer = QTimer(self)
        self._spectate_timer.setSingleShot(True)
        self._spectate_timer.timeout.connect(self._spectate_fire)
        # C2：题目模式下状态栏右下角给一个「提示」按钮。桌面原先只有选题列表里那个
        # 提示按钮（开局前），进了棋局就没有任何求助入口 —— 这是它和网页端最大的体验差。
        self.hint_button = QPushButton(dl("提示"))
        self.hint_button.setToolTip(dl("先指子，再指招"))
        self.hint_button.clicked.connect(self.show_puzzle_hint)
        self.hint_button.hide()
        self.statusBar().addPermanentWidget(self.hint_button)
        self.setWindowTitle(t("app.name", self.config.get("language", "zh-CN")))
        QTimer.singleShot(0, self.maybe_show_onboarding)
        QTimer.singleShot(0, self.maybe_introduce_light_profile)
        icon_path = theme.resource("icon.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1260, 850)
        self.setMinimumSize(900, 680)
        self._build()
        self.new_game()
        # P1-S：先挂回调再 configure —— 否则 configure 期间（切 BGM/设音量）暴露的
        # 加载失败会被漏掉，玩家只看到「没声音」。
        self.audio.on_failure = self._report_audio_failure
        self.audio.configure(self.config)
        self.apply_appearance()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(250)

    def _build(self) -> None:
        lang = self.config.get("language", "zh-CN")
        self._build_file_and_game_menus(lang)
        self._build_replay_help_menus(lang)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        self.banner = QLabel()
        self.banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.banner.setObjectName("banner")
        layout.addWidget(self.banner)
        # P1-10：反馈条插在横幅与棋盘之间 —— 横幅说"现在轮到谁"（常驻状态），
        # 反馈条说"刚才发生了一件事"（一次性）。两者上下相邻但语义不同，
        # 玩家一眼就能分清哪个会自己消失。无消息时整体隐藏，不占高度。
        self.feedback = FeedbackBar(str(self.config.get("theme", "classic")))
        layout.addWidget(self.feedback)
        split = QSplitter()
        layout.addWidget(split, 1)
        self._build_board_area(split)
        self._build_side_panel(split, lang)
        split.setSizes([850, 300])
        self.apply_appearance()

    def _build_file_and_game_menus(self, lang: str) -> None:
        lang = self.config.get("language", "zh-CN")
        file_menu = self.menuBar().addMenu(t("menu.file", lang))
        for title, callback, shortcut in (
            (t("menu.import_game", lang), self.import_game, "Ctrl+O"),
            (t("menu.export_game", lang), self.export_game, "Ctrl+S"),
        ):
            action = QAction(title, self)
            action.triggered.connect(callback)
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            file_menu.addAction(action)
        file_menu.addSeparator()
        library = QAction(t("panel.local_replay_library", lang), self)
        library.triggered.connect(self.show_game_library)
        file_menu.addAction(library)
        autosaves = QAction("打开自动保存目录" if lang != "en" else "Open autosave folder", self)
        autosaves.triggered.connect(self.open_autosave_folder)
        file_menu.addAction(autosaves)
        game_menu = self.menuBar().addMenu(t("menu.game", lang))
        ai_game = QAction(t("mode.ai", lang), self)
        ai_game.triggered.connect(lambda: self.start_mode("ai"))
        game_menu.addAction(ai_game)
        local_game = QAction(t("mode.local_full", lang), self)
        local_game.triggered.connect(lambda: self.start_mode("local"))
        game_menu.addAction(local_game)
        spectate_ai = QAction(dl("双 AI 观战"), self)
        spectate_ai.triggered.connect(self.enter_spectate)
        game_menu.addAction(spectate_ai)
        game_menu.addSeparator()
        for title, callback, shortcut in (
            (t("menu.new", lang), self.new_game, "Ctrl+N"),
            (t("menu.undo", lang), self.undo_move, "Ctrl+Z"),
            (t("menu.pause_resume", lang), self.toggle_pause, "Ctrl+P"),
        ):
            action = QAction(title, self)
            action.triggered.connect(callback)
            action.setShortcut(QKeySequence(shortcut))
            game_menu.addAction(action)
        # P0-2 常规对局的下一步提示。快捷键 `Ctrl+H`：与既有 Ctrl+R/F/N/Z/P/S/O/,、
        # Ctrl+Shift+R/D/P、F1、F11 全都不冲突（`tests/test_desktop_shortcuts.py` 会再核一遍）。
        self.hint_action = QAction(dl("提示下一步"), self)
        self.hint_action.setShortcut(QKeySequence("Ctrl+H"))
        self.hint_action.setToolTip(dl("算一步推荐着法，不替你落子"))
        self.hint_action.triggered.connect(self.show_move_hint)
        game_menu.addAction(self.hint_action)
        game_menu.addSeparator()
        # 第四列 `attr` 给需要留引用的项：菜单项与侧栏按钮共用同一条显隐判据
        # （`UI_ACTION_REQUIRES`）—— 只藏按钮却留下菜单项，等于把"点了会报错"的
        # 入口明晃晃摆在菜单里（`Ctrl+Shift+P` 也会照样把光标留在那儿）。
        for title, callback, shortcut, attr in (
            (t("action.resign", lang), self.resign_game, "Ctrl+Shift+R", None),
            (t("action.draw", lang), self.draw_game, "Ctrl+Shift+D", None),
            (t("action.resurrect", lang), self.resurrect_pawn, "Ctrl+Shift+P", "resurrect_action"),
        ):
            action = QAction(title, self)
            action.triggered.connect(callback)
            action.setShortcut(QKeySequence(shortcut))
            game_menu.addAction(action)
            if attr:
                setattr(self, attr, action)
        game_menu.addSeparator()
        for title, callback in (
            (dl("登场棋子配置"), self.configure_handicap),
            (dl("创建局域网房间"), self.create_online),
            (dl("加入局域网房间"), self.join_online),
            (dl("观战局域网房间"), self.spectate_online),
        ):
            action = QAction(title, self)
            action.triggered.connect(callback)
            game_menu.addAction(action)

    def _build_replay_help_menus(self, lang: str) -> None:
        replay_menu = self.menuBar().addMenu(t("menu.replay", lang))
        replay = QAction(t("menu.enter_replay", lang), self)
        replay.setShortcut(QKeySequence("Ctrl+R"))
        replay.triggered.connect(self.replay_game)
        replay_menu.addAction(replay)
        library_replay = QAction(t("panel.local_replay_library", lang), self)
        library_replay.triggered.connect(self.show_game_library)
        replay_menu.addAction(library_replay)
        training = QAction(dl("残局与排局训练"), self)
        training.triggered.connect(self.show_training)
        replay_menu.addAction(training)
        view_menu = self.menuBar().addMenu(t("menu.view", lang))
        fullscreen = QAction(t("menu.fullscreen", lang), self)
        fullscreen.setShortcut(QKeySequence("F11"))
        fullscreen.triggered.connect(self.toggle_fullscreen)
        view_menu.addAction(fullscreen)
        panels = QAction(t("menu.toggle_panels", lang), self)
        panels.triggered.connect(self.toggle_panels)
        view_menu.addAction(panels)
        flip = QAction(dl("翻转棋盘"), self)
        flip.setShortcut(QKeySequence("Ctrl+F"))
        flip.triggered.connect(self.flip_board)
        view_menu.addAction(flip)
        settings_menu = self.menuBar().addMenu(t("menu.settings", lang))
        # 设置按业务拆成四个独立窗口，菜单里各给一个入口（原来是一个窗口三个标签，
        # 想改声音得先开总设置再翻标签）。顺序与 `SettingsDialog` 的 tab 顺序一致：
        # 对局设置 → 棋子规则 → 界面 → 声音。
        for index, label, shortcut in (
            (0, t("settings.game_tab", lang), "Ctrl+,"),
            (1, t("settings.piece_rules_tab", lang), ""),
            (2, t("settings.appearance_tab", lang), ""),
            (3, t("settings.sound_tab", lang), ""),
        ):
            action = QAction(label, self)
            action.triggered.connect(lambda _checked=False, tab=index: self.settings(tab, standalone=True))
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            settings_menu.addAction(action)
        settings_menu.addSeparator()
        stats = QAction("对局统计" if lang != "en" else "Statistics", self)
        stats.triggered.connect(self.show_statistics)
        settings_menu.addAction(stats)
        account = QAction(dl("账号与云同步"), self)
        account.triggered.connect(self.account_sync)
        settings_menu.addAction(account)
        help_menu = self.menuBar().addMenu(t("menu.help", lang))
        guide = QAction(t("menu.guide", lang), self)
        guide.setShortcut(QKeySequence("F1"))
        guide.triggered.connect(self.show_help)
        help_menu.addAction(guide)
        # 规则已并入图谱：这里只留一个入口，「完整规则文档」在图谱里点。
        # `menu.piece_rules` 键保留但改作提示语 —— 不再有第二个"规则"菜单项。
        atlas = QAction(t("desktop.piece_atlas", lang), self)
        atlas.triggered.connect(self.show_piece_atlas)
        atlas.setToolTip(t("menu.piece_rules", lang))
        help_menu.addAction(atlas)
        check_update = QAction("检查更新" if lang != "en" else "Check for updates", self)
        check_update.triggered.connect(self.check_updates)
        help_menu.addAction(check_update)
        help_menu.addSeparator()
        about = QAction(t("menu.about", lang), self)
        about.triggered.connect(self.show_about)
        help_menu.addAction(about)

    def _build_board_area(self, split: QSplitter) -> None:
        self.board = BoardWidget()
        self.board.move_requested.connect(self.human_move)
        self.board.piece_selected.connect(lambda: self.audio.play("select"))
        # P0-4：首次选中「射」时自动开一次星轨提示（与上面那条播声音互不影响）
        self.board.piece_selected.connect(self._maybe_star_intro)
        self._board_host = _SquareHost(self.board)
        split.addWidget(self._board_host)

    def _build_side_panel(self, split: QSplitter, lang: str) -> None:
        side_inner = QWidget()
        right = QVBoxLayout(side_inner)
        self.side = QScrollArea()
        self.side.setWidgetResizable(True)
        self.side.setFrameShape(QFrame.Shape.NoFrame)
        self.side.setMaximumWidth(330)
        self.side.setMinimumWidth(330)
        self.side.setWidget(side_inner)
        self._build_side_info(right)
        self._build_side_tabs(right, lang)
        self._build_captured_and_spectate(right)
        self._build_side_actions(right, lang)
        split.addWidget(self.side)

    def _build_side_info(self, right: QVBoxLayout) -> None:
        self.black = QLabel()
        self.red = QLabel()
        self.history = QListWidget()
        self.history.setMinimumHeight(120)
        self.captured = QLabel()
        self.captured.setWordWrap(True)
        right.addWidget(self.black)
        right.addWidget(self.red)

    def _build_side_tabs(self, right: QVBoxLayout, lang: str) -> None:
        side_tabs = QTabWidget()
        record_page = QWidget()
        record_layout = QVBoxLayout(record_page)
        record_layout.addWidget(self.history)
        chat_page = QWidget()
        chat_layout = QVBoxLayout(chat_page)
        self.chat_messages = QListWidget()
        chat_layout.addWidget(self.chat_messages, 1)
        self.chat_quick = QComboBox()
        [(self.chat_quick.addItem(text, text)) for text in taunts("random")]
        quick_send = QPushButton(dl("发送快捷短语"))
        quick_send.clicked.connect(lambda: self.send_chat(True))
        chat_layout.addWidget(self.chat_quick)
        chat_layout.addWidget(quick_send)
        chat_row = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setMaxLength(80)
        self.chat_input.setPlaceholderText(dl("输入聊天内容"))
        self.chat_input.returnPressed.connect(self.send_chat)
        chat_send = QPushButton(dl("发送"))
        chat_send.clicked.connect(self.send_chat)
        chat_row.addWidget(self.chat_input, 1)
        chat_row.addWidget(chat_send)
        chat_layout.addLayout(chat_row)
        side_tabs.addTab(record_page, t("panel.moves", lang))
        side_tabs.addTab(chat_page, t("panel.chat", lang))
        right.addWidget(side_tabs, 1)

    def _build_captured_and_spectate(self, right: QVBoxLayout) -> None:
        # P1-11：低频信息（阵亡子力）收进折叠框、默认收起 —— 首屏把垂直空间让给棋谱。
        # 标题就地复用原来那行小标题（不重复出现两次），文案走 i18n。
        # ⚠️ 折叠**不改任何尺寸**：侧栏仍是 330（见 `self.side` 的 min/max），
        # 棋盘尺寸由 `_SquareHost` 按剩余空间算 —— 谁在这里动宽度，谁就挤小棋盘。
        self.captured_box = CollapsibleBox(dl("阵亡子力"))
        self.captured_box.add_widget(self.captured)
        right.addWidget(self.captured_box)
        # P1-5 双 AI 观战控制条：仅观战态显示；退出 / 暂停继续 / 单步 / 调速。
        self.spectate_bar = QWidget()
        spectate_row = QHBoxLayout(self.spectate_bar)
        spectate_row.setContentsMargins(0, 0, 0, 0)
        self.spectate_exit = QPushButton(dl("退出观战"))
        self.spectate_exit.clicked.connect(self.exit_spectate)
        self.spectate_pause_btn = QPushButton(dl("暂停"))
        self.spectate_pause_btn.clicked.connect(self.toggle_spectate_pause)
        self.spectate_step_btn = QPushButton(dl("单步"))
        self.spectate_step_btn.clicked.connect(self.spectate_step)
        self.spectate_speed_btn = QPushButton(dl("中速"))
        self.spectate_speed_btn.clicked.connect(self.cycle_spectate_speed)
        for button in (self.spectate_exit, self.spectate_pause_btn, self.spectate_step_btn, self.spectate_speed_btn):
            spectate_row.addWidget(button)
        self.spectate_bar.hide()
        right.addWidget(self.spectate_bar)

    def _build_side_actions(self, right: QVBoxLayout, lang: str) -> None:
        # 七个操作改成**纯图标 + 悬浮提示**：原来单列文字按钮每行 182×40，
        # 七行就顶到侧栏底部、非滚动不可。图标 32px 一行放四个，两行结束，
        # 说明文字退到 tooltip / accessibleName（读屏与自检都还能拿到）。
        # 七个操作：**四列等宽 + 12px 间距**。两行各自等分虽然贴边，但两行按钮宽度
        # 会变成 66 / 91 两种，看着像拼错了；四列固定等宽更整齐，第二行空一格是
        # 自然的栅格收尾（且宽度一致、间距拉大后不再显得挤）。
        actions = QGridLayout()
        actions.setSpacing(12)
        actions.setContentsMargins(2, 2, 2, 2)
        self._action_buttons = []
        specs = (
            ("undo", t("action.undo", lang), self.undo_move),
            ("pause", t("action.pause", lang), self.toggle_pause),
            ("resign", t("action.resign", lang), self.resign_game),
            ("draw", t("action.draw", lang), self.draw_game),
            ("resurrect", t("action.resurrect", lang), self.resurrect_pawn),
            ("flip", dl("翻转"), self.flip_board),
            ("again", t("action.play_again", lang), self.trigger_play_again),
        )
        for index, (kind, label, callback) in enumerate(specs):
            button = self._side_button(kind, label)
            button.clicked.connect(callback)
            setattr(self, kind, button)
            self._action_buttons.append((button, kind))
            actions.addWidget(button, index // 4, index % 4)
        for column in range(4):
            actions.setColumnStretch(column, 1)
        self._refresh_action_icons()
        right.addLayout(actions)

    def new_game(self) -> None:
        self.puzzle_session = None
        self.puzzle_is_daily = False
        self.puzzle_scored = False
        self.streak_session = None
        self.streak_timer.stop()
        self.chat_messages.clear()  # 换局清空（悔棋不清，聊天是历史）
        self.close_network()
        self.cancel.set()
        self.cancel = threading.Event()
        self.game = Game(
            self.config["profile"],
            self.config.get("rule_options"),
            self.config["initial_minutes"],
            self.config.get("language", "zh-CN"),
            self.current_setup(),
        )
        human = Color(self.config["human_color"])
        self.session_color = human
        local = self.config.get("game_mode", "ai") == "local"
        self._reset_ui_cache()
        self.board.set_game(self.game, human, local)
        self.configure_board()
        self.board.locked = False
        self._stats_recorded = False
        self._autosaved = False
        self._autosave_notify_failed = False
        self.refresh()
        self._reset_taunt_ledger()
        if not local and self.game.state.turn is not human:
            self.start_ai()

    def start_mode(self, mode: str) -> None:
        self.config["game_mode"] = mode
        save_config(self.config)
        self.new_game()

    def human_move(self, move: Move) -> None:
        # P1-5 观战态禁用人手落子：点 / 拖都不生效（棋盘同时处于 locked 态，双保险）。
        if self.spectating:
            return
        try:
            piece = self.game.state.piece_at(move.source)
            if (
                piece
                and piece.type is PieceType.PAWN
                and self.game.options.pawn_promotion
                and move.target.row in {0, self.game.profile.rows - 1}
            ):
                # 阶段1 S1-3：原为内联复制 core 谓词（这是 rules.promotable_types 的第 4 份
                # 拷贝，前 3 份已在 bfea053 收敛）。改为调用单一来源，避免再次漂移。
                choices = set(self.game.rules.promotable_types(self.game.state, piece.color))
                if choices:
                    options = [
                        (theme.NAMES[piece.color][kind], kind) for kind in sorted(choices, key=lambda item: item.value)
                    ]
                    label, ok = QInputDialog.getItem(
                        self, dl("兵卒升变"), dl("选择升变棋子"), [item[0] for item in options], 0, False
                    )
                    if not ok:
                        return
                    move = Move(move.source, move.target, next(kind for text, kind in options if text == label))
            if self.network:
                self.send_network(
                    "move",
                    {
                        "from": {"row": move.source.row, "col": move.source.col},
                        "to": {"row": move.target.row, "col": move.target.col},
                        "promotion": move.promotion.value if move.promotion else None,
                    },
                )
                return
            record = self.game.move(move)
            self.board.animate_move(move.target, bool(record.captured), move.source)
            self.play_sound()
            # S2-7 配套：题目模式下先判对错。答错时 `_judge_puzzle` 已经把棋退回去并
            # 自己刷新过了，这里直接返回，避免再走进 AI / 终局提示分支。
            if not self._judge_puzzle(move):
                return
            self.refresh()
            if self.game.state.finished:
                self.add_ai_taunt("defeat")
            elif self.config.get("game_mode", "ai") == "ai":
                scene = self._swing_scene()
                if scene:
                    self.add_ai_taunt(scene)
            if not self.game.state.finished and self.config.get("game_mode", "ai") == "ai":
                self.start_ai()
        except GameError as exc:
            QMessageBox.warning(self, dl("非法走棋"), str(exc))

    def maybe_show_onboarding(self) -> None:
        """首跑引导：状态栏显示三步说明，只显示一次。

        为什么不用弹窗：桌面端任何模态/子窗口都会抢键盘焦点，把「按回车再来一局」这类
        交互顶掉（实测过，还会让 UI 用例变红）。状态栏横幅零干扰，信息一样能传达。
        """
        if self.config.get("onboarded"):
            return
        text = "  ·  ".join(
            [
                dl("① 选对手：右侧面板有人机 / 双人 / 联机"),
                dl("② 走一步：点自己的棋子，再点落点") + "　" + dl("徽记示例：射 ✦○（四角星+细环）"),
                dl("③ 卡住了：训练里有每日一题，做题时状态栏有提示"),
            ]
        )
        self.statusBar().showMessage(text, 15000)
        self.config["onboarded"] = True
        save_config(self.config)

    def maybe_introduce_light_profile(self) -> None:
        """老用户一次性告知「轻量模式」预设已上线 —— 只提示，**不改档位**。

        为什么不把 `desktop_complete` 自动迁到 `desktop_light`：

        1. 项目原则是「用户的选择不再被静默替换」，自动改档违背它；
        2. 设置窗口保存的是 `rule_options` **全量键**，只改 profile 会被那批存量键
           压掉，产出一个「看起来换了档、规则却没变」的静默无效结果。

        题目态与观战态**分开判**：这是两件不同的事，合成一个布尔会让以后想单独
        调整其中一条的人无从下手。
        """
        if self.config.get("profile") != "desktop_complete":
            return
        if self.config.get("light_profile_intro_shown", False):
            return
        if self.puzzle_session is not None:
            return
        if self.spectating:
            return
        self.notify(
            dl(
                "新增「轻量模式」预设：保留「射」等增强走法，只关掉入侵取胜、兵卒复活、"
                "三线吃子三条额外规则，更适合上手。可在设置里切换。"
            ),
            "info",
            15000,
        )
        self.config["light_profile_intro_shown"] = True
        save_config(self.config)

    def show_puzzle_hint(self) -> None:
        """两段式提示：第一次说用哪枚子，第二次说怎么走。

        走法提示直接落状态栏而不是弹框：解题过程中弹框会打断思路，
        而且玩家往往只想瞄一眼。

        批次 A（裁决5）：计分态（连对挑战 / 每日一题）屏蔽一切文字提示——提示会替
        玩家答题，破坏"计分只看实力"。章节闯关 scored=False，文字提示可用且计入星级。
        """
        if self.puzzle_scored:
            return
        session = self.puzzle_session
        if session is None:
            return
        hint = session.staged_hint()
        if hint is None:
            return
        kind, text = hint
        english = self.config.get("language", "zh-CN") == "en"
        if kind == "piece":
            name = t(f"piece_name.{text}", self.config.get("language", "zh-CN")) if text else ""
            message = dlf("先看这一枚：{name}", name=name) if not english else f"Look at this piece: {name}"
            self.hint_button.setText(dl("再看落点") if not english else "Where to")
        else:
            message = text or (dl("没有更多提示") if not english else "No more hints")
            self.hint_button.setText(dl("提示") if not english else "Hint")
        self.statusBar().showMessage(message, 10000)

    # ---- P0-2 常规对局的下一步提示（只高亮，不落子）----

    def show_move_hint(self) -> None:
        """算一步推荐着法并**高亮**它——绝不替玩家落子。

        为什么只高亮不落子：提示是"瞄一眼"的动作，落子仍由玩家点第二下完成
        （推荐着法就在 `board.legal` 里，点落点即落子，点别处即取消）。这样棋谱上
        什么都没发生，"我在下棋"的主体感也保住了。

        题目模式**不串线**：那条路径有自己的两段式提示（`show_puzzle_hint`），
        计分态还要整块屏蔽提示 —— 混进来等于给计分题开挂。
        """
        if self.spectating:
            self.notify(dl("观战中不能提示"), "warn", 5000)
            return
        if not self.game or self.game.state.finished:
            self.notify(dl("这局已经结束"), "warn", 5000)
            return
        if self.puzzle_session is not None:
            self.show_puzzle_hint()
            return
        # 双人同机（local）两边都是人，谁的点都能提示；人机/联机只有自己那回合才该有。
        if self.config.get("game_mode", "ai") != "local" and self.game.state.turn is not self.session_color:
            self.notify(dl("还没轮到你"), "warn", 5000)
            return
        self._hint_request_id += 1
        request_id = self._hint_request_id
        plies = len(self.game.state.history)
        worker = HintWorker(self.game, self.cancel)
        worker.signals.finished.connect(
            lambda move, rid=request_id, count=plies: self._apply_move_hint(rid, count, move)
        )
        worker.signals.failed.connect(
            lambda detail: self.notify(dlf("提示算不出来：{detail}", detail=detail), "error", 6000)
        )
        # 留一个强引用：PySide6 里 functor 连接（lambda / 闭包 / 普通函数）的投递路径
        # 在 sender 的 Python 包装被释放后可能**静默失效** —— 不报错、不回调。
        # 与 `_pending_http` 同构：先登记再启动，集合保活到回调落地；清理槽**最后连**
        # （它一跑就释放最后一个强引用，排在它后面的用户回调会掉，见 `_discard_http_worker`）。
        self._hint_workers.add(worker)
        worker.signals.finished.connect(self._discard_hint_worker)
        worker.signals.failed.connect(self._discard_hint_worker)
        self.pool.start(worker)

    def _apply_move_hint(self, request_id: int, plies: int, move: Move | None) -> None:
        """提示结果回到 GUI 线程：**先验过期，再画**。

        两条过期判据：
        - 请求号变了 —— 玩家又按了一次提示，这条已经没人等了；
        - 棋谱长度变了 —— 搜索期间玩家落了子 / AI 应了着 / 换过局。
        不验就会把慢一拍的搜索结果画到一个**已经不存在的局面**上。
        """
        if request_id != self._hint_request_id:
            return
        if not self.game or self.game.state.finished or len(self.game.state.history) != plies:
            return
        if move is None:
            self.notify(dl("这一步没算出推荐着法"), "info", 5000)
            return
        piece = self.game.state.piece_at(move.source)
        # 走法描述复用既有记谱函数（`Game.notation`，棋谱列表同一套），不另写一份格式化。
        captured = self.game.rules.captured_by_move(self.game.state, move)
        text = self.game.notation(piece, move, captured) if piece else dl("这一步")
        self.board.selected = move.source
        self.board.legal = [move]
        # 落点可吃 / 旁吃受害者的红叉一并清空：这里只承诺"推荐这一步"，
        # 不重算吃子语义；留着上一次选中态的红叉会指到与提示无关的格子上。
        self.board.capturable = set()
        self.board.victims = set()
        self._hint_plies = plies
        self.board.update()
        self.notify(dlf("提示：{move}", move=text), "info", 6000)

    def _discard_hint_worker(self, *_payload: object) -> None:
        """提示 worker 落地后从保活集合摘除（与 `_discard_http_worker` 同款约束）。

        必须是 bound method（连接挂在窗口这个 receiver 上）；自己绝不抛异常；
        **必须连在用户回调之后** —— 摘除即释放最后一个强引用，排在后面的槽会掉。
        `finished` 的载荷是 `Move | None`，`failed` 的载荷是错误文本，这里都用不上，
        只靠 `self.sender()` 认领。
        """
        try:
            sender = self.sender()
            for worker in self._hint_workers:
                if worker.signals is sender:
                    self._hint_workers.discard(worker)
                    return
        except Exception:  # noqa: BLE001 —— 清理不许影响调用方
            pass

    def _maybe_star_intro(self) -> None:
        """P0-4：首次选中「射」时，**只对这一次选中**打开星轨提示并解释一句。

        为什么是"一次性引导"而不是默认打开：星轨是理解「射」的强辅助，但常驻会盖住
        盘面（P1-7 已把它默认关闭、并按题态统一屏蔽）。新手恰恰不会去设置里找这个开关，
        所以第一次选中「射」时替他开一次 —— 看见一次就懂了，之后由他自己决定。

        触发条件**逐条独立判断**（观战与题目态分开判，不合并成一个布尔）：合并之后
        一旦将来只想放开其中一个场景，就得先把这个布尔拆开，等于埋一个必踩的坑。
        """
        state = self.board.game.state if self.board.game else None
        selected = self.board.selected
        piece = state.piece_at(selected) if state and selected else None
        is_archer = piece is not None and piece.type is PieceType.ARCHER
        if self._star_intro_temp and not is_archer:
            # 上一次引导还开着、这次点了别的子：先收回，再把开关交还给用户设置。
            self._restore_star_intro()
        if not is_archer or self._star_intro_temp:
            return
        if self.config.get("archer_star_intro_shown", False):
            return
        # 用户自己已经开了星轨 —— 没有什么可引导的，更不能把开关从他手里抢走。
        if self.board.show_archer_star_hints:
            return
        if self.spectating:
            return
        if self.puzzle_session is not None:
            return
        self._star_intro_temp = True
        self.board.show_archer_star_hints = True
        self.board.update()
        self.notify(dl("射的星位决定它能打多远"), "info", 8000)
        self.config["archer_star_intro_shown"] = True
        save_config(self.config)

    def _restore_star_intro(self) -> None:
        """收回一次性打开的星轨提示：**只在本次是临时开启时**动手。

        `_star_intro_temp` 为 False 时什么都不做 —— 用户自己开的开关不许被这里关掉，
        这条是 P1-7「不替用户关辅助」的延伸。
        """
        if not self._star_intro_temp:
            return
        self._star_intro_temp = False
        self.board.show_archer_star_hints = False
        self.board.update()

    def _restore_star_intro_if_deselected(self) -> None:
        """取消选中（点空白格）时收回引导 —— 棋盘没有 `deselect` 信号，只能按状态判。"""
        if self._star_intro_temp and self.board.selected is None:
            self._restore_star_intro()

    def _record_daily_start(self) -> None:
        """打开每日题时惰性归零：昨天没做完就断在这里，不写定时任务。"""
        if self.puzzle_session is None:
            return
        record = daily_quiz.DailyRecord.from_dict(self.config.get("daily"))
        updated = daily_quiz.start_today(record, datetime.date.today(), self.puzzle_session.puzzle)
        self.config["daily"] = updated.to_dict()
        save_config(self.config)

    def _record_daily_solve(self, puzzle) -> None:
        """过关才涨连续天数；同一天重解不涨（`solve_today` 里已按 `done` 判过）。"""
        record = daily_quiz.DailyRecord.from_dict(self.config.get("daily"))
        updated = daily_quiz.solve_today(record, datetime.date.today(), puzzle)
        self.config["daily"] = updated.to_dict()
        save_config(self.config)
        self.statusBar().showMessage(
            t("desktop.daily_streak", self.config.get("language", "zh-CN"), count=updated.streak), 8000
        )

    def _maybe_soft_hint(self, session) -> None:
        """卡关软引导：某题错≥5次后才问一句"要不要看条提示？"。

        裁决5：软提示也计入 penalty —— 一旦玩家点进去看，`staged_hint` 会正常计数。
        连对计分态不看软引导（提示被完全屏蔽）。每局只问一次，避免反复打断。
        """
        if self.puzzle_scored or getattr(self, "_soft_hint_asked", False):
            return
        if session.attempts >= 5:
            self._soft_hint_asked = True
            QMessageBox.information(
                self,
                dl("卡住了？"),
                t("training.hintDue", self.config.get("language", "zh-CN")),
            )

    def _end_streak(self, reason: str) -> None:
        """结束连对挑战：记录最高连对、弹结束页（一错即止；跳过不算错）。

        结束页文案按定稿：不出现"失败/错误/你输了"，只报本轮连对、破纪录与否、
        距纪录还差、最高保留、"这只是练习"。一键再来一局无确认。
        """
        run = self.streak_session
        if run is None:
            return
        count = run.count
        prev_best = getattr(self, "_streak_prev_best", 0)
        # 仍要写回历史最高（只增不减）；文案口径改用轮次开始前的 prev_best，与
        # web / webapp 的 previousBest 对齐。
        training_store.record_streak_best(self.config, count)
        save_config(self.config)
        lang = self.config.get("language", "zh-CN")
        lines = [
            t(f"training.{key}", lang, **({"count": n} if n is not None else {}))
            for key, n in puzzle_judge.streak_end_lines(count, prev_best)
        ]
        self.streak_timer.stop()
        self.streak_session = None
        self.puzzle_session = None
        self.puzzle_scored = False
        self.hint_button.hide()
        box = QMessageBox(self)
        box.setWindowTitle(t("training.streak", lang))
        box.setText("\n".join(lines))
        again = box.addButton(t("training.streakAgain", lang), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(t("common.close", lang), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is again:
            self.start_streak()

    def _advance_streak(self) -> None:
        """连对答对一题：连对数+1，载入下一题；池走完则结束。"""
        run = self.streak_session
        if run is None:
            return
        run.on_correct()
        next_puzzle = run.next_puzzle()
        if next_puzzle is None:
            self._end_streak(puzzle_judge.STREAK_END_EXHAUSTED)
            return
        self._load_puzzle_into_board(next_puzzle, scored=True, daily=False, streak=True)

    def _load_puzzle_into_board(self, puzzle, *, scored: bool, daily: bool, streak: bool) -> None:
        """把一道题载入棋盘（共用的入口，start_training/连对/每日都走这里）。"""
        self.close_network()
        self.game = game_from_document(puzzle.document)
        self.config["game_mode"] = "local"
        self._reset_ui_cache()
        self.board.set_game(self.game, Color.RED, True)
        self.puzzle_session = puzzle_judge.session_for(puzzle)
        self.configure_board()
        self.puzzle_is_daily = daily
        self.puzzle_scored = scored
        self._soft_hint_asked = False
        self._skip_prompted = False
        self._streak_puzzle_started = datetime.datetime.now() if streak else None
        if streak:
            self.streak_timer.start()
        else:
            self.streak_timer.stop()
        if daily:
            self._record_daily_start()
        self.hint_button.setText(dl("提示"))
        # 计分态屏蔽文字提示按钮（星轨层由 configure_board 对所有题态一律关闭）。
        self.hint_button.setVisible(not scored)
        self._stats_recorded = True
        self._autosaved = True
        self.refresh()

    def _judge_puzzle(self, move: Move) -> bool:
        """判定训练题的一手棋。返回 False 表示答错且已回退（调用方不要再刷新）。

        判定本身在 `desktop/training.py`（纯逻辑、有单测）；这里只负责分发到
        答错回退、过关收尾与对手应着三个界面处理。
        """
        session = self.puzzle_session
        if session is None:
            return True
        english = self.config.get("language", "zh-CN") == "en"
        verdict = session.submit(move)
        if verdict == puzzle_judge.VERDICT_WRONG:
            return self._reject_puzzle_move(session, english)
        if verdict == puzzle_judge.VERDICT_SOLVED:
            return self._finish_puzzle(session, english)
        return self._play_puzzle_reply(session, english)

    def _reject_puzzle_move(self, session: puzzle_judge.PuzzleSession, english: bool) -> bool:
        # `Game.move` 在落子前压栈，所以 undo(1) 正好回到题面；多步题也只退一手，
        # 已解出的前几手保留。
        undone = True
        try:
            self.game.undo(1)
        except GameError as exc:
            # 退不回去时**不能**再弹「棋已退回」—— 提示会与盘面事实相反。
            undone = False
            self.notify(dlf("这一手没能退回：{detail}", detail=str(exc)), "warn", 8000)
        self.board.set_game(self.game, self.game.state.turn, True)
        self.board.locked = False
        # 连对挑战：一错即止，不弹"再想想"，直接结束本轮。
        if self.streak_session is not None:
            self.streak_session.on_wrong()
            self._end_streak(puzzle_judge.STREAK_END_WRONG)
            return False
        hint = session.next_hint()
        self._maybe_soft_hint(session)
        detail = ((dl("提示：") + hint) if hint else "") if not english else (("Hint: " + hint) if hint else "")
        if undone:
            lead = "这不是正解，棋已退回。\n" if not english else "That is not the solution; the move was taken back.\n"
        else:
            lead = (
                "这不是正解，但这一手没能退回，请手动悔棋。\n"
                if not english
                else "That is not the solution, and the move could not be taken back — please undo manually.\n"
            )
        QMessageBox.information(self, "再想想" if not english else "Not quite", lead + detail)
        self.refresh()
        return False

    def _finish_puzzle(self, session: puzzle_judge.PuzzleSession, english: bool) -> bool:
        # 连对挑战：答对+1，不留弹窗，直接进下一题（不记星、不看提示）。
        if self.streak_session is not None:
            self._advance_streak()
            return True
        title = session.puzzle.title
        stars = session.stars
        rating = "★" * stars + "☆" * (3 - stars)
        if self.puzzle_is_daily:
            self._record_daily_solve(session.puzzle)
        else:
            # 章节闯关（非每日、非连对）：记历史最高星 + 重算解锁。自由练习（drill）
            # 不计星也不进解锁——这里只处理有 chapter 的真题。
            if session.puzzle.chapter:
                training_store.record_stars(self.config, session.puzzle.id, stars)
                training_store.refresh_unlocks(self.config, load_puzzles())
                save_config(self.config)
        self.puzzle_session = None
        self.puzzle_is_daily = False
        self.puzzle_scored = False
        self.hint_button.hide()
        QMessageBox.information(
            self,
            "过关" if not english else "Solved",
            (
                f"正解！《{title}》已解出。\n\n{rating}  "
                f"（错 {session.attempts} 次 · 用提示 {session._hints_shown} 次）"
                if not english
                else f"Correct — “{title}” solved.\n\n{rating}  "
                f"({session.attempts} misses · {session._hints_shown} hints)"
            ),
        )
        self.notify(
            "训练完成，可继续自由对弈" if not english else "Training complete; free play resumed",
            "success",
            8000,
        )
        return True

    def _play_puzzle_reply(self, session: puzzle_judge.PuzzleSession, english: bool) -> bool:
        # 交替序列：玩家走对之后，对手的被迫应着由程序**自动落**（不判分、不提示）。
        # 多步题的强度来自"对手最优抵抗"，所以 `solution` 是交替的：偶数下标归玩家，
        # 奇数下标归对手。少了这一步，多步题会在第二步就把对手的应着当成玩家的答案。
        reply = session.auto_reply
        if reply is not None:
            try:
                self.game.move(reply)
            except GameError as exc:
                # 对手应着落不下去 = 题面与解法对不上（题库坏 / 规则变了）。若照旧
                # `advance_auto()`，游标会越过这一手，之后玩家每一手都必判错而题面
                # 看起来还正常 —— 必须中止本题，别把错位的题留在屏幕上。
                self.notify(
                    dlf("对手应着无法落子，本题已中止：{detail}。可从训练列表重新选题。", detail=str(exc)),
                    "error",
                    8000,
                )
                if self.streak_session is not None:
                    self.streak_timer.stop()
                    training_store.record_streak_best(self.config, self.streak_session.count)
                    save_config(self.config)
                    self.streak_session = None
                self.puzzle_session = None
                self.puzzle_is_daily = False
                self.puzzle_scored = False
                self.hint_button.hide()
                self.refresh()
                return False
            session.advance_auto()
            self.board.set_game(self.game, self.game.state.turn, True)
            self.board.locked = False
        self.statusBar().showMessage(
            (
                f"正解，继续第 {session.player_index}/{session.player_total} 手"
                if not english
                else f"Correct — move {session.player_index}/{session.player_total}"
            ),
            5000,
        )
        return True

    def _configured_difficulty(self) -> Difficulty:
        """配置里的档位字符串 → 枚举；旧档先归一，非法值防御性回落中级。"""
        try:
            return Difficulty(normalize_difficulty(str(self.config.get("difficulty", "medium"))))
        except ValueError:
            return Difficulty.MEDIUM

    def _begin_thinking(self) -> None:
        """起表：读条分母来自 `EXPECTED_MOVE_SECONDS`（中位耗时），不是 cap。"""
        self.board.begin_thinking(EXPECTED_MOVE_SECONDS[self._configured_difficulty()])
        self.thinking_timer.start()

    def _end_thinking(self) -> None:
        self.thinking_timer.stop()
        self.board.end_thinking()

    def _tick_streak_skip(self) -> None:
        """连对挑战：单题思考超过阈值（默认 60 秒）柔性提醒"要不要跳过？"。

        跳过算结束、不计错；提醒只弹一次/题（_skip_prompted），避免反复打断。
        """
        run = self.streak_session
        if run is None or getattr(self, "_skip_prompted", False):
            return
        started = getattr(self, "_streak_puzzle_started", None)
        if started is None:
            return
        elapsed = (datetime.datetime.now() - started).total_seconds()
        if elapsed < run.skip_threshold_s:
            return
        self._skip_prompted = True
        lang = self.config.get("language", "zh-CN")
        box = QMessageBox(self)
        box.setWindowTitle(t("training.streak", lang))
        box.setText(t("training.streakSkipHint", lang))
        skip_btn = box.addButton(t("training.streakSkip", lang), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(t("common.close", lang), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is skip_btn:
            run.on_skip()
            self._end_streak(puzzle_judge.STREAK_END_SKIP)

    def _tick_thinking(self) -> None:
        self.board.update()

    def start_ai(self) -> None:
        if self.board.locked or self.game.state.finished or self.game.state.paused:
            return
        self.board.locked = True
        self._begin_thinking()
        # 看门狗：worker 万一**不发任何信号**（崩溃、卡死在原生代码），棋盘会永久锁死。
        # 用一个单次定时器兜底，到点走**与正常结束同一条**收尾路径。
        # 世代号防止"上一次的看门狗"误伤新一局。
        self._ai_generation = getattr(self, "_ai_generation", 0) + 1
        generation = self._ai_generation
        limit_ms = int(WATCHDOG_SECONDS[self._configured_difficulty()] * 1000)
        QTimer.singleShot(limit_ms, lambda: self._ai_watchdog(generation))
        worker = AIWorker(self.game, self.config["difficulty"], self.cancel)
        worker.signals.finished.connect(self.finish_ai)
        worker.signals.failed.connect(self.ai_failed)
        self.pool.start(worker)

    def _release_ai(self) -> None:
        """AI 收尾的**唯一**出口：停读条、解锁、重绘。

        成功 / 失败 / 超时三条路都走这里 —— 以前解锁散落在各分支，
        多一条路径就多一次状态不一致的机会。
        """
        self._end_thinking()
        self.board.locked = False
        self.refresh()

    # ---- P1-5 双 AI 观战（纯本地；不引网络、不改棋谱/存档格式、不动规则） ----

    def enter_spectate(self) -> None:
        """进入双 AI 演示：原对局整体保留，演示局写在独立 Game 对象上。"""
        if self.spectating or self.network:
            return
        self.cancel.set()
        self._spectate_restore = self.game
        self.cancel = threading.Event()
        demo = Game(
            self.config["profile"],
            self.config.get("rule_options"),
            self.config["initial_minutes"],
            self.config.get("language", "zh-CN"),
            self.current_setup(),
        )
        self.spectating = True
        self._spectate_paused = False
        self._spectate_step_only = False
        self.game = demo
        self._reset_ui_cache()
        self.board.set_game(demo, self.session_color, True)
        self.configure_board()
        self.board.locked = True
        self._reset_taunt_ledger()
        self.refresh()
        self._sync_spectate_controls()
        self._spectate_schedule()

    def exit_spectate(self) -> None:
        """退出观战：还原进入前的对局对象；演示局从未写进原棋谱。"""
        if not self.spectating:
            return
        self._spectate_timer.stop()
        self.cancel.set()
        restore = self._spectate_restore
        self.spectating = False
        self._spectate_paused = False
        self._spectate_step_only = False
        self._spectate_restore = None
        self.cancel = threading.Event()
        if restore is not None:
            self.game = restore
        self._reset_ui_cache()
        human = Color(self.config["human_color"])
        local = self.config.get("game_mode", "ai") == "local"
        self.board.set_game(self.game, human, local)
        self.configure_board()
        self.board.locked = bool(self.network)
        self._reset_taunt_ledger()
        self.refresh()
        self._sync_spectate_controls()

    def _spectate_schedule(self) -> None:
        if not self.spectating or self.game.state.finished or self.game.state.paused:
            return
        if self._spectate_paused:
            return
        self._spectate_timer.start(SPECTATE_SPEED_MS[self._spectate_speed])

    def _spectate_fire(self) -> None:
        if not self.spectating or self.game.state.finished or self._spectate_paused:
            return
        self.start_ai()

    def _spectate_after_move(self) -> None:
        """一手落完后的衔接：单步模式停住；否则按调速排下一手。"""
        if not self.spectating:
            return
        if self._spectate_step_only:
            self._spectate_paused = True
            self._spectate_step_only = False
        self._sync_spectate_controls()
        self._spectate_schedule()

    def toggle_spectate_pause(self) -> None:
        if not self.spectating:
            return
        self._spectate_paused = not self._spectate_paused
        if self._spectate_paused:
            self._spectate_timer.stop()
        else:
            self._spectate_step_only = False
            self._spectate_schedule()
        self._sync_spectate_controls()

    def spectate_step(self) -> None:
        if not self.spectating or self.game.state.finished:
            return
        self._spectate_paused = False
        self._spectate_step_only = True
        self._spectate_schedule()

    def cycle_spectate_speed(self) -> None:
        self._spectate_speed = (self._spectate_speed + 1) % len(SPECTATE_SPEED_MS)
        self._sync_spectate_controls()

    def _sync_spectate_controls(self) -> None:
        """观战控制条显隐与文案：暂停/继续互换，调速按钮显示当前档位。"""
        if not hasattr(self, "spectate_bar"):
            return
        self.spectate_bar.setVisible(self.spectating)
        if not self.spectating:
            return
        self.spectate_pause_btn.setText(dl("继续对局") if self._spectate_paused else dl("暂停"))
        self.spectate_speed_btn.setText(dl(SPECTATE_SPEED_LABELS[self._spectate_speed]))

    def _ai_watchdog(self, generation: int) -> None:
        if getattr(self, "_ai_generation", 0) != generation:
            return  # 这一局已经正常结束了
        if not self.board.locked:
            return
        # 先置取消位：迟到的 worker 结果会在 `finish_ai` 里被丢弃，不会在超时后又走一步。
        self.cancel.set()
        self._release_ai()
        self.notify(
            "AI 思考超时，已解除锁定" if self.config.get("language") != "en" else "AI timed out, board unlocked",
            "warn",
            6000,
        )

    def finish_ai(self, result: tuple[Move | None, threading.Event]) -> None:
        move, cancel = result
        # 读条必须在**每个出口**停掉并归零（成功 / move is None / 取消都一样），
        # 否则条会一直往前爬（预算耗尽也不会自己归零）。
        # 取消路径不进下面的解锁分支，所以这一行不可省（有回归用例盯着）。
        self._end_thinking()
        if cancel.is_set():
            return
        try:
            if move:
                record = self.game.move(move)
                self.board.animate_move(move.target, bool(record.captured), move.source)
                self.play_sound()
                if self.game.state.finished:
                    scene = "victory"
                else:
                    # 优先级：局势波动 > 将军 > 开局寒暄（终局已在上面单列）。
                    scene = self._swing_scene() or (
                        "check"
                        if self.game.rules.in_check(self.game.state, self.game.state.turn)
                        else ("opening" if len(self.game.state.history) <= 2 else None)
                    )
                self.add_ai_taunt(scene)
        except GameError as exc:
            self.ai_failed(str(exc))
            return
        self._release_ai()
        self._spectate_after_move()

    def _append_chat(self, text: str) -> None:
        """聊天区的**唯一**追加入口：超出上限丢最旧的一条。

        换局时清空（`new_game`），但**悔棋/撤销不清空** —— 聊天是历史，
        不该被悔棋回滚。
        """
        self.chat_messages.addItem(text)
        while self.chat_messages.count() > CHAT_HISTORY_LIMIT:
            self.chat_messages.takeItem(0)
        self.chat_messages.scrollToBottom()

    def _reset_taunt_ledger(self) -> None:
        """每局重置台词账本与 AI 评估基线（与 `core.taunts` 的"每局"口径对齐）。"""
        self._taunt_total = 0
        self._taunt_by_scene = {}
        self._taunt_last_ply = None
        self._taunt_last_text = ""
        self._last_ai_eval = 0.0
        game = getattr(self, "game", None)
        if game is not None and self.config.get("game_mode", "ai") == "ai":
            self._last_ai_eval = self._ai_eval(game)

    def _ai_eval(self, game: Game) -> float:
        return ChessAI(Difficulty.BEGINNER)._evaluate(game, Color(self.config["human_color"]).opponent)

    def _swing_scene(self) -> str | None:
        """本步 AI 视角评估变化 ≥2 兵 → check（变好）/ defeat（变差）；并更新基线。"""
        if self.config.get("game_mode", "ai") != "ai":
            return None
        current = self._ai_eval(self.game)
        scene = swing_scene(self._last_ai_eval, current)
        self._last_ai_eval = current
        return scene

    def _resync_ai_eval(self) -> None:
        """悔棋/复活会改变局面但不属于"一手"：只重同步基线，不触发台词。"""
        if self.game and self.config.get("game_mode", "ai") == "ai":
            self._last_ai_eval = self._ai_eval(self.game)

    def add_ai_taunt(self, scene: str | None) -> None:
        if not scene or not self.config.get("taunts", True):
            return
        if not self.game:
            return
        lang = self.config.get("language", "zh-CN")
        plies = len(self.game.state.history)
        text = select_taunt(
            scene,
            lang,
            f"{self.game.profile.id}:{plies}:{scene}:{self._taunt_total}",
            [self._taunt_last_text] if self._taunt_last_text else [],
        )
        allowed, _reason = taunt_allowed(
            scene, plies, self._taunt_total, self._taunt_by_scene, self._taunt_last_ply, self._taunt_last_text, text
        )
        if not allowed or text is None:
            return
        self._taunt_total += 1
        self._taunt_by_scene[scene] = self._taunt_by_scene.get(scene, 0) + 1
        self._taunt_last_ply = plies
        self._taunt_last_text = text
        sender = "Xionghan AI" if lang.startswith("en") else "匈汉棋灵"
        self._append_chat(f"{sender}：{text}")

    def ai_failed(self, result: object) -> None:
        message, cancel = result if isinstance(result, tuple) else (str(result), self.cancel)
        # 取消路径不会走到 `_release_ai`，所以读条必须在这行早退前单独停一次
        # （与 `finish_ai` 同一条纪律）。正常路径由 `_release_ai` 再收尾，重复调用是幂等的。
        self._end_thinking()
        if cancel.is_set():
            return
        self._release_ai()
        QMessageBox.warning(self, dl("AI 异常"), message)

    def _side_button(self, kind: str, text: str) -> QPushButton:
        """图标按钮：不显示文字，说明放 tooltip 与无障碍名，宽度跟随栅格拉伸。"""
        button = QPushButton()
        button.setText("")
        button.setFixedHeight(40)
        button.setMinimumWidth(0)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setIconSize(QSize(22, 22))
        button.setToolTip(text)
        button.setAccessibleName(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _refresh_action_icons(self) -> None:
        """按当前调色板重画图标 —— 换主题后不能留深色底上的深色线条。"""
        buttons = getattr(self, "_action_buttons", [])
        if not buttons:
            return
        color = self.palette().color(QPalette.ColorRole.WindowText)
        paused = getattr(getattr(self, "game", None), "state", None)
        paused = bool(paused.paused) if paused is not None else False
        for button, kind in buttons:
            actual = ("resume" if paused else "pause") if kind == "pause" else kind
            button.setIcon(action_icon(actual, color))
            if kind == "pause":
                label = t("action.resume" if paused else "action.pause", self.config.get("language", "zh-CN"))
                button.setToolTip(label)
                button.setAccessibleName(label)

    def play_sound(self) -> None:
        if not self.game or not self.game.state.history:
            return
        record = self.game.state.history[-1]
        if self.game.state.finished:
            self.audio.play("win" if self.game.state.winner is Color(self.config["human_color"]) else "lose")
        elif self.game.rules.in_check(self.game.state, self.game.state.turn):
            self.audio.play("check")
        else:
            self.audio.play("capture" if record.captured else "move")
            # D3：吃大子额外喊一声。普通吃子（兵/士/相）保持安静 ——
            # 每次都喊等于没喊，只在大子被吃时才值得打断注意力。
            if record.captured and is_big_capture([piece.type.value for piece in record.captured]):
                names = "、".join(
                    t(f"piece_name.{piece.type.value}", self.config.get("language", "zh-CN"))
                    for piece in record.captured
                )
                self.statusBar().showMessage(dlf("吃掉{names}！", names=names), 3000)

    def undo_move(self) -> None:
        if self.spectating:
            return
        if self.network:
            self.send_network("undo_request")
            return
        # S2-7 配套：题目模式下悔棋＝重做这道题，进度一律归零。
        # 必须先重置再悔棋 —— 答错的棋已经被退回过，此时 `undo` 会因无可退而抛错，
        # 若把重置放在后面就会被提前 return 跳过（实测 attempts 会停在 2）。
        # 多步题也适用：退一手后 cursor 必须回到 0，否则之后每一手都判错。
        if self.puzzle_session is not None:
            self.puzzle_session.reset()
        try:
            self.cancel.set()
            plies = 1 if self.config.get("game_mode") == "local" else (2 if len(self.game.state.history) >= 2 else 1)
            self.game.undo(plies)
            self.cancel = threading.Event()
            self.board.locked = False
        except GameError as exc:
            QMessageBox.information(self, dl("悔棋"), str(exc))
            self.refresh()
            return
        self.refresh()
        self._resync_ai_eval()

    def toggle_pause(self) -> None:
        if self.spectating:
            return
        if not self.game or self.game.state.finished:
            return
        if self.network:
            self.send_network("pause", {"paused": not self.game.state.paused})
            return
        try:
            pausing = not self.game.state.paused
            if pausing:
                self.cancel.set()
                self.board.locked = False
            self.game.set_paused(pausing, Color(self.config["human_color"]))
            self.cancel = threading.Event()
            self.refresh()
            if (
                not pausing
                and self.config.get("game_mode") == "ai"
                and self.game.state.turn is not Color(self.config["human_color"])
            ):
                self.start_ai()
        except GameError as exc:
            QMessageBox.information(self, dl("暂停"), str(exc))

    def resign_game(self) -> None:
        if self.spectating:
            return
        if self.network:
            self.send_network("resign")
            return
        # 阶段0 S0-D：认输是「不可逆的破坏性操作」，与同文件 draw_game（提和）保持对称，
        # 也修正与 Web 端已交付「认输二次确认」的行为不一致。误点一下不再毁掉一局。
        if QMessageBox.question(self, dl("认输"), dl("确认认输并结束当前对局？")) != QMessageBox.StandardButton.Yes:
            return
        color = self.game.state.turn if self.config.get("game_mode") == "local" else Color(self.config["human_color"])
        self.game.resign(color)
        self.refresh()

    def draw_game(self) -> None:
        if self.spectating:
            return
        if self.network:
            self.send_network("draw_offer")
            return
        if self.config.get("game_mode") != "ai":
            # 本地双人：没有协商对象，保留"确认即和"的旧语义。
            if QMessageBox.question(self, dl("提和"), dl("确认以和棋结束当前对局？")) == QMessageBox.StandardButton.Yes:
                self.game.state.draw = True
                self.game.state.result_reason = "draw_agreement"
                self.refresh()
            return
        # AI 模式：此前是"点一下立刻和棋"——玩家在任何回合都能单方面终局，且 AI 没有表态。
        # 现在与 Web 端一致：只能在自己回合提和，由 AI 用 core 的唯一判定决定接不接受。
        human = Color(self.config["human_color"])
        try:
            self.game.offer_draw(human)
        except GameError as exc:
            QMessageBox.information(self, dl("提和"), str(exc))
            return
        ai_color = human.opponent
        accept = should_accept_draw(self.game, ai_color)
        self.game.respond_draw(ai_color, accept)
        self.refresh()
        if not accept:
            self.add_ai_taunt("draw_declined")

    def replay_game(self) -> None:
        if not self.game or not self.game.state.history:
            QMessageBox.information(self, dl("复盘"), dl("当前棋局还没有棋谱"))
            return
        ReplayDialog(self.game, self.config, self).exec()

    def resurrect_pawn(self) -> None:
        color = self.game.state.turn if self.config.get("game_mode") == "local" else Color(self.config["human_color"])
        # Read the rank off the profile's own pawn slots instead of hard coding
        # 8/4; `traditional` (10x9) keeps its pawns on row 6.
        row = next(
            (spec.row for spec in self.game.profile.pieces if spec.type is PieceType.PAWN and spec.color is color),
            8 if color is Color.RED else 4,
        )
        for col in range(0, self.game.profile.cols, 2):
            try:
                self.game.resurrect_pawn(color, Position(row, col))
                self.refresh()
                self._resync_ai_eval()
            except GameError:
                continue
            if self.config.get("game_mode", "ai") == "ai":
                self.start_ai()
            return
        QMessageBox.information(self, dl("复活"), dl("当前没有可用的兵卒复活位置"))

    # S1-9：这些设置会改变「规则/对局结构」—— 改了必然要重开一局。
    # 其余设置（主题/字体/语言/音量/翻转/辅助提示…）只是界面差异，应当保留当前对局。
    # 真正的清单放在 config.GAME_BREAKING_KEYS（配置语义，测试与 UI 共用一份）；
    # 这里保留同名类属性仅为向后兼容既有调用方。
    _GAME_BREAKING_KEYS = GAME_BREAKING_KEYS

    def settings(self, tab: int = 0, standalone: bool = False) -> None:
        """打开设置。`standalone=True` 时只显示该页（菜单三个入口走这条）。"""
        dialog = SettingsDialog(self.config, self, initial_tab=int(tab), standalone=standalone)
        if not dialog.exec():
            return
        self._apply_settings(dialog.value())

    def show_piece_atlas(self) -> None:
        """帮助 → 棋子图谱（与设置里「预览三风格」同一个窗口）。"""
        PieceAtlasDialog(self.config, self, self.apply_piece_style, self.new_game).exec()

    def apply_piece_style(self, style: str) -> None:
        """棋子美术风格**即时生效**：不重开对局、不重建界面。

        `piece_style` / `piece_render` 都不在 `GAME_BREAKING_KEYS` 里 —— 它们只影响
        画法，不影响规则。所以这里只做三件事：写配置、重配棋盘（内部预热新风格图片）、
        重绘。走子数 / 时钟 / 悔棋可用性全部原样保留。

        `style == GLYPH_STYLE_DATA`（`"__glyph__"`）表示回到字形渲染：保留
        `piece_style` 原值，只把 `piece_render` 切回 `glyph` —— 与升级前逐像素一致。
        """
        glyph = style == GLYPH_STYLE_DATA
        if glyph:
            self.config["piece_style"] = "glyph"
            self.config["piece_render"] = "glyph"
        else:
            self.config["piece_style"] = style
            self.config["piece_render"] = "image"
        save_config(self.config)
        self.configure_board()
        self.board.update()
        lang = self.config.get("language", "zh-CN")
        name = t("desktop.atlas_glyph_mode", lang) if glyph else t(f"option.piece_{style}", lang)
        self.statusBar().showMessage(t("desktop.atlas_switched", lang, style=name), 5000)

    def _apply_settings(self, new_config: dict[str, object]) -> None:
        """应用新配置（S1-9）：只在「规则会变」时重开对局，否则保留当前对局。

        从 settings() 拆出来，便于**不弹对话框**地验证（桌面端此前没这个能力）。
        原实现无条件 `_build() + new_game()`，改个主题或音量都会丢掉整局。
        """
        previous = self.config
        self.config = new_config
        save_config(self.config)
        self.audio.configure(self.config)
        self.audio.set_sound_pack(str(self.config.get("sound_pack", "classic")), audition=True)
        self.setWindowTitle(t("app.name", self.config.get("language", "zh-CN")))
        breaking = settings_differ_in_game_breaking_keys(previous, self.config)
        preserved = None if breaking else getattr(self, "game", None)
        # 记账/存档/结果弹窗的哨兵必须原样带回，否则 refresh() 会重复记账、重弹结果
        sentinels = (
            getattr(self, "_stats_recorded", False),
            getattr(self, "_autosaved", False),
            getattr(self, "_shown_result", False),
        )
        self.menuBar().clear()
        old = self.centralWidget()
        if old:
            old.deleteLater()
        self._build()
        if preserved is None or preserved.state is None:
            self.new_game()  # 规则变了（或本来就没有对局）→ 必须新开
        else:
            self._reattach_game(preserved, sentinels)

    def _reattach_game(self, game: Game, sentinels: tuple[bool, bool, bool]) -> None:
        """S1-9：UI 重建后把进行中的对局接回新控件 —— 不重开、不重复记账、不重弹结果。"""
        self.game = game
        human = Color(self.config["human_color"])
        local = self.config.get("game_mode", "ai") == "local"
        self._reset_ui_cache()
        self.board.set_game(game, human, local)
        self.configure_board()
        # 联机时棋盘由服务器快照驱动，重建后不应变成可交互
        self.board.locked = bool(self.network)
        self._stats_recorded, self._autosaved, self._shown_result = sentinels
        self.refresh()

    def notify(self, text: str, level: str = DEFAULT_LEVEL, timeout_ms: int = DEFAULT_TIMEOUT_MS) -> None:
        """P1-10：把一条「需要被看见」的反馈送进 `FeedbackBar`。

        与 `statusBar().showMessage()` 的分工（同一条消息**只走一边**）：
        - 需要玩家立刻知情并调整行为的（保存失败 / 断线 / 重连 / 超时 / 已保存）→ 这里；
        - 顺带说一句、错过也无所谓的（吃子播报 / 房间号 / 样式切换 / 首跑引导）→ statusBar。
        后者留在状态栏不是偷懒：把吃一个子也染成黄色横幅，等于教玩家忽略这块区域。
        """
        self.feedback.show_message(text, level, timeout_ms)

    def apply_appearance(self) -> None:
        if not hasattr(self, "board"):
            return
        # P1-J：语言在这里落地 —— 设置变更后 `_apply_settings()` 会重建界面，
        # 重建期间所有 dl()/dlf() 都读这个状态。
        set_language(self.config.get("language", "zh-CN"))
        palette = theme.THEMES.get(self.config.get("theme", "classic"), theme.THEMES["classic"])
        font = theme.FONT_CHOICES.get(self.config.get("font", "system"), theme.UI_FONT)
        QApplication.instance().setFont(QFont(font, 10))
        self.configure_board()
        if hasattr(self, "feedback"):
            # 换主题时反馈条自己重取配色 —— 它不缓存颜色，只缓存"主题名"。
            self.feedback.set_theme(str(self.config.get("theme", "classic")))
        text = "#f3ead7" if self.config.get("theme") == "dark" else "#211b17"
        hover = "#4a433b" if self.config.get("theme") == "dark" else "#f1dfbf"
        self.setStyleSheet(
            f"""QMainWindow,#root{{background:{palette["window"]};color:{text}}}QMenuBar,QMenu,QToolBar{{background:{palette["panel"]};color:{text};border-bottom:1px solid {palette["line"]};padding:5px}}#banner{{background:{palette["banner_bg"]};color:{palette["banner_fg"]};padding:8px;font-weight:bold;font-size:15px}}QListWidget,QLabel,QFrame,QGroupBox,QComboBox,QSpinBox,QLineEdit{{background:{palette["panel"]};color:{text};border:1px solid {palette["line"]};padding:7px}}QPushButton{{min-height:35px;background:{palette["panel"]};color:{text};border:1px solid {palette["line"]}}}QPushButton:disabled{{color:{palette["disabled_fg"]};background:{palette["disabled_bg"]};border:1px solid {palette["line"]}}}QPushButton:hover{{background:{hover}}}QPushButton:focus{{border:2px solid {palette["banner_bg"]}}}QListWidget:focus,QLineEdit:focus,QComboBox:focus{{border:2px solid {palette["banner_bg"]}}}"""
        )

    def _report_audio_failure(self, message: str) -> None:
        """P1-S：音效加载/播放失败时在状态栏说一句。

        不弹模态框：音效缺失不影响下棋，打断对局比听不到提示音更糟。
        """
        prefix = "音效不可用：" if self.config.get("language", "zh-CN") != "en" else "Audio unavailable: "
        self.notify(prefix + message, "warn", 10000)

    def configure_board(self) -> None:
        # 星轨的临时引导态在每次重配棋盘时归零：下面会按 config 重新推导开关，
        # 留着一个 True 会让"恢复原值"在之后误关用户自己开的辅助。
        self._star_intro_temp = False
        self.board.language = self.config.get("language", "zh-CN")
        self.board.set_appearance(
            self.config.get("theme", "classic"),
            str(self.config.get("background", "none")),
            self.config.get("piece_style", "traditional"),
            self.config.get("piece_render", "glyph"),
        )
        self.board.set_assists(
            selection=self.config.get("selection_highlight", True),
            legal_targets=self.config.get("legal_targets", True),
            capture_hints=self.config.get("capture_hints", True),
            animations=self.config.get("animations", True),
            # 计分测验态（题库真题 / 每日一题 / Streak / 闯关）屏蔽：提示会替玩家答题。
            # 复盘态的 BoardWidget 由 ReplayDialog 自建、从不走这里，默认值 False 即屏蔽。
            archer_star_hints=self.config.get("archer_star_hints", False)
            and getattr(self, "puzzle_session", None) is None,
            high_contrast=self.config.get("high_contrast_pieces", False),
            piece_badges=self.config.get("piece_badges", False),
        )
        self.board.set_flipped(self.config.get("flipped", False))

    def current_setup(self) -> dict[str, object]:
        selected = self.config.get("setup_slots", {}).get(self.config["profile"], {})
        return {
            "firstMove": self.config.get("first_move", "red"),
            "redSlots": selected.get("red"),
            "blackSlots": selected.get("black"),
        }

    def configure_handicap(self) -> None:
        selected = self.config.get("setup_slots", {}).get(self.config["profile"])
        dialog = HandicapDialog(self.config["profile"], self.config.get("rule_options", {}), selected, self)
        if dialog.exec():
            self.config.setdefault("setup_slots", {})[self.config["profile"]] = dialog.value()
            save_config(self.config)
            self.new_game()

    def flip_board(self) -> None:
        self.config["flipped"] = not self.config.get("flipped", False)
        save_config(self.config)
        self.board.set_flipped(self.config["flipped"])

    def start_streak(self) -> None:
        """开始连对挑战（一错即止）：从已解锁章节抽题，排除 drill / 当日题。

        题池由 training_store 按优先级排好（未做过→星级<3→随机），池空则提示无题可挑战。
        """
        puzzles = load_puzzles()
        today_puzzle = daily_quiz.pick_daily(puzzles, datetime.date.today())
        pool = training_store.puzzle_pool(self.config, today_puzzle.id if today_puzzle else None, puzzles)
        if not pool:
            lang = self.config.get("language", "zh-CN")
            QMessageBox.information(self, t("training.streak", lang), t("training.streakEmpty", lang))
            return
        self._streak_prev_best = training_store.read(self.config)["streak"]["best"]
        self.streak_session = puzzle_judge.StreakSession(list(pool))
        first = self.streak_session.next_puzzle()
        # 计分态：屏蔽文字提示；星轨层由 configure_board 对所有题态一律关闭。
        self._load_puzzle_into_board(first, scored=True, daily=False, streak=True)

    def show_training(self) -> None:
        dialog = TrainingDialog(self)
        if not dialog.exec():
            return
        # 连对挑战入口（一错即止）
        if getattr(dialog, "started_streak", False):
            self.start_streak()
            return
        if not dialog.selected_game:
            return
        # P1-L：**不要**写 `self.config["profile"]`。训练题自带 profile（可能是
        # traditional 的 10×9），一旦写进全局配置，玩家做完一道题再开新局就会
        # 静默变成那道题的盘型；联机建房、让子设置也会跟着串。
        # 题目的盘型由 `self.game.profile` 承担，与用户自己的偏好配置无关。
        self.close_network()
        self.game = dialog.selected_game
        self.config["game_mode"] = "local"
        self._reset_ui_cache()
        self.board.set_game(self.game, Color.RED, True)
        # S2-7 配套：带上题目本身，之后每一手都要对答案。
        # 必须在 configure_board() **之前**置位：星轨提示读取这个状态决定屏蔽，
        # 放在后面会让整盘测验题带着提示显形（提示会替玩家答题）。
        self.puzzle_session = puzzle_judge.session_for(dialog.selected_puzzle)
        self.configure_board()
        # 只有走「每日一题」入口才更新连续天数；从列表里挑同一道题不算。
        self.puzzle_is_daily = getattr(dialog, "started_daily", False)
        # 章节闯关 scored=False（文字提示可用且计星）；每日一题 scored=True（屏蔽）。
        self.puzzle_scored = self.puzzle_is_daily
        self.streak_session = None
        self.streak_timer.stop()
        self._soft_hint_asked = False
        if self.puzzle_is_daily:
            self._record_daily_start()
        self.hint_button.setText(dl("提示"))
        # 计分态（每日题）隐藏文字提示按钮；章节闯关保留。
        self.hint_button.setVisible(not self.puzzle_scored)
        # 训练棋不是正式对局：既不进战绩，也不往棋谱库塞一条两步的「棋谱」。
        # 这两个标志是 refresh() 里「终局才记账/才自动存」的开关，置 True 即抑制。
        self._stats_recorded = True
        self._autosaved = True
        self.refresh()

    def toggle_fullscreen(self) -> None:
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def toggle_panels(self) -> None:
        self.side.setVisible(not self.side.isVisible())

    def export_game(self) -> None:
        if not self.game:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, dl("导出棋局"), str(games_dir() / dl("当前棋局.xhgame")), dl("匈汉棋谱 (*.xhgame);;JSON (*.json)")
        )
        if not path:
            return
        if not Path(path).suffix:
            path += ".xhgame"
        try:
            save_game(self.game, path)
            self.notify(dlf("棋局已保存：{path}", path=path), "success", 5000)
        except Exception as exc:
            QMessageBox.warning(self, dl("导出失败"), str(exc))

    def import_game(self) -> None:
        # load_game accepts current documents and legacy .fen content.
        path, _ = QFileDialog.getOpenFileName(
            self, dl("导入棋局"), str(games_dir()), dl("匈汉棋谱 (*.xhgame *.fen *.json)")
        )
        if not path:
            return
        self.load_game_path(Path(path))

    def load_game_path(self, path: Path) -> None:
        try:
            game = load_game(path)
            self.close_network()
            self.cancel.set()
            self.cancel = threading.Event()
            self.game = game
            self.puzzle_session = None
            self.puzzle_is_daily = False
            self.puzzle_scored = False
            self.streak_session = None
            self.streak_timer.stop()
            self._reset_ui_cache()
            self.config["profile"] = game.profile.id
            self.config["rule_options"] = asdict(game.options)
            save_config(self.config)
            self.board.set_game(game, Color(self.config["human_color"]), self.config.get("game_mode", "ai") == "local")
            self.configure_board()
            self._stats_recorded = game.state.finished
            self._autosaved = game.state.finished
            self.refresh()
            self.notify(dlf("已载入：{path}", path=path), "success", 5000)
        except Exception as exc:
            QMessageBox.warning(self, dl("导入失败"), str(exc))

    def show_game_library(self) -> None:
        dialog = GameLibraryDialog(games_dir(), self.config, self)
        if dialog.exec() and dialog.selected_path:
            self.load_game_path(dialog.selected_path)

    def open_autosave_folder(self) -> None:
        folder = games_dir()
        try:
            os.startfile(folder)
        except OSError as exc:
            QMessageBox.warning(self, dl("打开目录失败"), str(exc))

    def show_statistics(self) -> None:
        lang = self.config.get("language", "zh-CN")
        stats = load_statistics()
        rate = (stats["wins"] * 100 / stats["games"]) if stats["games"] else 0
        total_seconds = stats["totalTimeMs"] // 1000
        fastest_seconds = stats["fastestWinMs"] // 1000
        details = f"\n{t('statistics.total_time', lang)}：{total_seconds // 60}:{total_seconds % 60:02d}\n{t('statistics.fastest_win', lang)}：{fastest_seconds // 60}:{fastest_seconds % 60:02d}\n{t('statistics.max_streak', lang)}：{stats['winStreak']['max']}"
        box = QMessageBox(self)
        box.setWindowTitle("对局统计" if lang != "en" else "Statistics")
        box.setText(
            f"{t('statistics.total_games', lang)}：{stats['games']}\n{t('statistics.wins', lang)}：{stats['wins']}  {t('statistics.losses', lang)}：{stats['losses']}  {t('statistics.draws', lang)}：{stats['draws']}\n{t('statistics.moves', lang)}：{stats['moves']}\n{t('statistics.win_rate', lang)}：{rate:.1f}%{details}"
        )
        reset = box.addButton(t("action.reset_statistics", lang), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if (
            box.clickedButton() is reset
            and QMessageBox.question(self, "确认" if lang != "en" else "Confirm", t("dialog.confirm_reset_stats", lang))
            == QMessageBox.StandardButton.Yes
        ):
            reset_statistics()

    def show_rules(self) -> None:
        lang = self.config.get("language", "zh-CN")
        if lang == "en":
            DocumentDialog(t("dialog.rules_title", lang), t("docs.rules", lang), self).exec()
            return
        DocumentDialog(t("dialog.rules_title", lang), theme.read_docs("PIECE_RULES.md", dl("规则文档")), self).exec()

    def show_help(self) -> None:
        lang = self.config.get("language", "zh-CN")
        if lang == "en":
            DocumentDialog(t("dialog.help_title", lang), t("docs.help", lang), self).exec()
            return
        DocumentDialog(t("dialog.help_title", lang), theme.read_docs("HELP.md", dl("帮助文档")), self).exec()

    def show_about(self) -> None:
        lang = self.config.get("language", "zh-CN")
        if lang == "en":
            # 版本号走 `{version}` 占位由运行时注入，与中文路径读 ABOUT.md 后替换 `{{VERSION}}` 对齐；
            # 写死在语言包里曾让英文「关于」在 2.2.2 上仍显示 Version 1.7.0（见 AUDIT_2.2.2_2026-12-20 A-01）。
            DocumentDialog(
                t("dialog.about_title", lang),
                t("docs.about", lang, version=__version__),
                self,
            ).exec()
            return
        DocumentDialog(
            t("dialog.about_title", lang),
            theme.read_docs("ABOUT.md", dl("关于文档")).replace("{{VERSION}}", __version__),
            self,
        ).exec()

    def check_updates(self) -> None:
        """帮助 → 检查更新（S2-3）：只查版本、只开下载页，**不做静默自更新**。

        没有代码签名时做自动替换可执行文件，等于给程序开一条可被中间人替换的
        更新通道（签名落地是 S2-1）。所以这里只把用户送到下载页，装哪个包、
        什么时候装，由用户自己决定。

        请求走 `_request_json_async`：GitHub API 在慢网下要几秒，同步调用会把
        菜单卡住。结论一律由 `version_check.evaluate` 算 —— 与单测同一条代码。
        """
        lang = self.config.get("language", "zh-CN")
        english = lang == "en"

        def present(payload: object) -> None:
            result = version_check.evaluate(payload, __version__)
            if result.status == version_check.STATUS_ERROR:
                QMessageBox.warning(
                    self,
                    "检查更新失败" if not english else "Update check failed",
                    ("更新信息无法解析，请稍后再试。" if not english else "Could not read the update manifest."),
                )
                return
            info = result.info
            if result.status == version_check.STATUS_UPDATE and info is not None:
                box = QMessageBox(self)
                box.setWindowTitle("发现新版本" if not english else "Update available")
                box.setText(
                    (
                        f"当前版本 {__version__}，最新版本 {info.label}"
                        if not english
                        else f"Current {__version__}, latest {info.label}"
                    )
                )
                if info.notes:
                    box.setInformativeText(info.notes[:500])
                open_button = box.addButton(
                    "打开下载页" if not english else "Open download page", QMessageBox.ButtonRole.AcceptRole
                )
                box.addButton("以后再说" if not english else "Later", QMessageBox.ButtonRole.RejectRole)
                box.exec()
                if box.clickedButton() is open_button:
                    QDesktopServices.openUrl(QUrl(info.url or version_check.DOWNLOAD_PAGE))
                return
            QMessageBox.information(
                self,
                "已是最新版本" if not english else "Up to date",
                (
                    f"当前版本 {__version__} 已是最新。"
                    if not english
                    else f"You are on the latest version ({__version__})."
                ),
            )

        def failed(message: str) -> None:
            QMessageBox.warning(
                self,
                "检查更新失败" if not english else "Update check failed",
                ("没能连上更新服务器：\n" if not english else "Could not reach the update server:\n") + str(message),
            )

        self._request_json_async(version_check.RELEASES_URL, on_done=present, on_error=failed)

    def account_sync(self) -> None:
        base = self.config.get("server_url", "http://127.0.0.1:8000").rstrip("/")
        token = self.config.get("account_token", "")
        try:
            if not token:
                self._account_login(base)
            else:
                self._account_action(base, token)
        except Exception as exc:
            QMessageBox.warning(self, dl("云同步失败"), str(exc))

    def _account_login(self, base: str) -> None:
        mode, ok = QInputDialog.getItem(self, dl("账号"), dl("选择操作"), [dl("登录"), dl("注册")], 0, False)
        if not ok:
            return
        username, ok = QInputDialog.getText(self, dl("账号"), dl("用户名"))
        if not ok:
            return
        password, ok = QInputDialog.getText(self, dl("账号"), dl("密码"), QLineEdit.EchoMode.Password)
        if not ok:
            return
        display = username
        if mode == dl("注册"):
            display, _ = QInputDialog.getText(
                self, dl("账号"), dl("显示名称"), QLineEdit.EchoMode.Normal, username
            )
        data = self.request_json(
            base + ("/api/auth/register" if mode == dl("注册") else "/api/auth/login"),
            {"username": username, "password": password, "displayName": display},
            "POST",
        )
        cloud_to_desktop = {
            "boardTheme": "theme",
            "pageBackground": "background",
            "pieceStyle": "piece_style",
            "font": "font",
            "language": "language",
            "flipped": "flipped",
            "musicStyle": "music_style",
            "volume": "sound_volume",
            "animation": "animations",
            "selection": "selection_highlight",
            "legalTargets": "legal_targets",
            "captureHints": "capture_hints",
            "autosave": "autosave",
            "initialMinutes": "initial_minutes",
            "countdownSeconds": "countdown_seconds",
        }
        self.config["account_token"] = data["token"]
        self.config["account_display_name"] = data["account"]["displayName"]
        self.config["account_avatar_url"] = data["account"].get("avatarUrl", "")
        # 审计 Q-07：云端偏好只按白名单+类型校验后的映射写入，绝不把
        # 未映射键（尤其 `rule_options`）原样并进本地配置。
        for cloud_key, value in sanitize_preferences(data.get("preferences", {}), strict=False).items():
            local_key = cloud_to_desktop.get(cloud_key)
            if local_key in self.config:
                self.config[local_key] = value
        save_config(self.config)
        QMessageBox.information(self, dl("账号"), dlf("已登录：{name}", name=data["account"]["displayName"]))
        return

    def _account_action(self, base: str, token: str) -> None:
        action, ok = QInputDialog.getItem(
            self,
            dl("云同步"),
            dl("选择操作"),
            [dl("修改资料与头像"), dl("上传当前棋局"), dl("同步外观偏好"), dl("查看云端棋谱"), dl("退出登录")],
            0,
            False,
        )
        if not ok:
            return
        if action == dl("退出登录"):
            self.request_json(base + "/api/auth/logout", {}, "POST", token)
            self.config["account_token"] = ""
            save_config(self.config)
            return
        if action == dl("修改资料与头像"):
            self._edit_account_profile(base, token)
        elif action == dl("上传当前棋局"):
            self._upload_current_game(base, token)
        elif action == dl("同步外观偏好"):
            self._sync_appearance_preferences(base, token)
        else:
            self._show_cloud_games(base, token)

    def _edit_account_profile(self, base: str, token: str) -> None:
        current = self.request_json(base + "/api/me", None, "GET", token)["account"]
        display, ok = QInputDialog.getText(
            self, dl("账号资料"), dl("显示名称"), QLineEdit.EchoMode.Normal, current["displayName"]
        )
        if not ok or not display.strip():
            return
        choices = [
            dl("默认头像"),
            *[dlf("内置头像 {index}", index=index + 1) for index in range(len(BUILTIN_AVATARS))],
            dl("外部 URL"),
        ]
        choice, ok = QInputDialog.getItem(self, dl("账号头像"), dl("选择头像"), choices, 0, False)
        if not ok:
            return
        if choice == dl("外部 URL"):
            avatar, _ = QInputDialog.getText(
                self,
                dl("账号头像"),
                dl("头像 URL"),
                QLineEdit.EchoMode.Normal,
                current.get("avatarUrl", "") if current.get("avatarUrl", "").startswith("http") else "",
            )
        elif choice == dl("默认头像"):
            avatar = ""
        else:
            avatar = f"builtin:{BUILTIN_AVATARS[choices.index(choice) - 1]}"
        updated = self.request_json(
            base + "/api/me/profile",
            {"displayName": display.strip(), "avatarUrl": avatar.strip()},
            "PUT",
            token,
        )["account"]
        self.config["account_display_name"] = updated["displayName"]
        self.config["account_avatar_url"] = updated.get("avatarUrl", "")
        save_config(self.config)
        self.refresh()
        return

    def _upload_current_game(self, base: str, token: str) -> None:
        if not self.game:
            return
        self.request_json(
            base + "/api/me/games",
            {
                "document": game_document(self.game),
                "title": dlf(
                    "{profile} · {plies} 手",
                    profile=self.game.profile.title,
                    plies=len(self.game.state.history),
                ),
            },
            "POST",
            token,
        )
        QMessageBox.information(self, dl("云同步"), dl("当前棋局已上传"))

    def _sync_appearance_preferences(self, base: str, token: str) -> None:
        mapping = {
            "boardTheme": "theme",
            "pageBackground": "background",
            "pieceStyle": "piece_style",
            "font": "font",
            "language": "language",
            "flipped": "flipped",
            "musicStyle": "music_style",
            "volume": "sound_volume",
            "animation": "animations",
            "selection": "selection_highlight",
            "legalTargets": "legal_targets",
            "captureHints": "capture_hints",
            "autosave": "autosave",
            "initialMinutes": "initial_minutes",
            "countdownSeconds": "countdown_seconds",
        }
        preferences = {cloud: self.config.get(local) for cloud, local in mapping.items()}
        self.request_json(base + "/api/me/preferences", {"preferences": preferences}, "PUT", token)
        QMessageBox.information(self, dl("云同步"), dl("偏好设置已同步"))

    def _show_cloud_games(self, base: str, token: str) -> None:
        games = self.request_json(base + "/api/me/games", None, "GET", token)
        DocumentDialog(
            dl("云端棋谱"),
            "\n".join(
                f"{item['title']} · {dl('已收藏') if item['favorite'] else dl('未收藏')}" for item in games
            )
            or dl("暂无云端棋谱"),
            self,
        ).exec()

    @staticmethod
    def request_json(url: str, payload: object = None, method: str = "GET", token: str = "") -> object:
        # ⚠️ 同步阻塞版，仍在 GUI 线程跑。**仅 account_sync 使用**（7 处）。
        # account_sync 是「对话框与多个请求交错的链式流程」，异步化需要把整条链改成
        # 回调（阶段1 的 net/http_client.py + session 抽取，见
        # docs/DESKTOP_ITERATION_PLAN_1.7.0.md S1-1 / S6）。阶段0 已把更常用的
        # 建连三入口（create/join/spectate）与复盘分析迁到线程池。
        # 新代码请用 self._request_json_async(...)。
        # S1-1：阻塞实现已下沉到 net.request_json（可注入 transport，已被单测覆盖）。
        return net.request_json(url, payload, method, token)

    def server_base(self) -> str | None:
        lang = self.config.get("language", "zh-CN")
        value, ok = QInputDialog.getText(
            self,
            "服务器地址" if lang != "en" else "Server URL",
            "FastAPI 服务地址" if lang != "en" else "FastAPI server URL",
            QLineEdit.EchoMode.Normal,
            self.config.get("server_url", "http://127.0.0.1:8000"),
        )
        if not ok:
            return None
        self.config["server_url"] = value.rstrip("/")
        save_config(self.config)
        return self.config["server_url"]

    def _request_json_async(
        self,
        url: str,
        payload: object = None,
        method: str = "GET",
        token: str = "",
        on_done: Callable[[object], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """阶段0 S0-C：把阻塞 HTTP 请求移到 QThreadPool，避免 GUI 冻结（urlopen timeout 15s）。

        on_done(data) / on_error(message) 都经 Signal 回到 **GUI 线程**执行
        （跨线程发射 + AutoConnection，Qt 官方语义）。用法与 start_ai 同一模式。

        ## G2c：为什么必须把 worker 保活到回调落地

        PySide6 里连到 **functor**（lambda / 局部闭包 / 普通函数）的连接，其注册挂在
        **sender 的 Python 侧**。`self.pool.start(worker)` 之后本函数返回，`worker` 的
        Python 包装失去最后一个强引用 —— 注册随之消失，**回调静默不到达**（不报错、
        不打日志、也没有异常）。修复前实测：建了房不进房、加了房不进房、检查更新点了
        没反应、网络失败连提示都没有 —— 四条链路成对失效。

        修法（方案 1：只保活，不重构回调路由）：把 worker 放进 `_pending_http`，
        等它真的落地再摘掉。**不改任何调用点的 `on_done`/`on_error` 契约** ——
        机制没收敛的时候，改得越少越对；方案 2（重构成 QObject 路由）要改 5 个调用点，
        漏一处就是一个新的静默失效。

        连接顺序是**契约的一部分**（见 `_discard_http_worker`）：用户回调在前，
        清理槽在**最后**。
        """
        worker = HttpWorker(url, payload, method, token)
        # 先登记再启动：`pool.start` 一返回 worker 就可能在另一个线程里跑完了，
        # 反过来写会留下一个"已发请求但没登记"的窗口。
        self._pending_http.add(worker)
        if on_done is not None:
            worker.signals.finished.connect(on_done)
        if on_error is not None:
            worker.signals.failed.connect(on_error)
        else:
            # 默认失败回调**也必须是 bound method**：原来这里是 lambda，
            # 它自己和整条链路一起静默失效，等于"网络失败什么都不显示"。
            worker.signals.failed.connect(self._report_request_failure)
        # 清理**最后连**：它释放最后一个强引用，排在前面的槽才有活的 sender 可用。
        worker.signals.finished.connect(self._discard_http_worker)
        worker.signals.failed.connect(self._discard_http_worker)
        self.pool.start(worker)

    def _discard_http_worker(self, *_payload: object) -> None:
        """G2c：worker 落地后把它从保活集合里摘掉。

        三条设计约束 + 一条实测约束：

        1. **必须是 bound method**。连到 QObject 的 bound method 时，连接注册挂在
           **receiver**（本窗口）上，窗口活着就一直在；lambda / 闭包挂在 sender 的
           Python 包装上，包装一扔就没了 —— 用 lambda 做清理等于没写；
        2. **自己绝不抛异常**。清理是收尾动作，不该因为一个异常改变请求的结局
           （整段包在 try/except 里，失败也不改变"这条请求已经结束"的事实）；
        3. **必须连在用户回调之后（最后一个）**。本槽一跑完就把 worker 的最后一个
           强引用放掉，Python 包装析构、`signals` 随之销毁 —— **凡在它之后仍需
           sender 的槽都会掉**（实测：清理先连 + 立即 discard → 用户回调 0 次，
           与"完全没修"逐字相同的症状；QA 在独立 worktree 复现 5/5）；
        4. **不需要把释放 defer 到下一轮事件循环**。跨线程信号是**一条连接一个
           queued 事件**，一条槽抛异常不会吃掉下一条事件 —— 所以"用户回调抛异常会
           跳过清理"不成立（实测：用户回调抛 `RuntimeError`，`_pending_http` 照样
           排空）。排最后就够了，加 `QTimer.singleShot(0, ...)` 只是多一层没人需要的
           时序复杂度。

        用 `self.sender()` 认领是哪一个：`finished`/`failed` 只带载荷、不带 worker 本身，
        而 sender 就是那个 worker 的 `signals`。在飞请求是常数级，线性扫一遍即可。
        """
        try:
            sender = self.sender()
            for worker in self._pending_http:
                if worker.signals is sender:
                    self._pending_http.discard(worker)
                    return
        except Exception:  # noqa: BLE001 —— 清理不许影响调用方
            pass

    def _report_request_failure(self, message: object) -> None:
        """G2c：请求失败又没有专门 `on_error` 时的默认出口。

        从模态 `QMessageBox` 改成 FeedbackBar 的 **error** 级：网络失败是「该被看见
        但不该打断」的典型 —— 玩家正在看棋谱时弹一个必须点确定的框，比让他晚两秒知道
        更烦人。必须点确定的留给「保存/载入失败」那种**阻断型**流程。
        """
        self.notify(dlf("网络请求失败：{detail}", detail=str(message)), "error", 8000)

    def create_online(self) -> None:
        base = self.server_base()
        if not base:
            return
        setup = self.current_setup()
        lang = self.config.get("language", "zh-CN")
        name = self.config.get("account_display_name") or ("桌面玩家" if lang != "en" else "Desktop Player")
        payload = {
            "profileId": self.config["profile"],
            "mode": "online",
            "playerName": name,
            "avatarUrl": self.config.get("account_avatar_url", ""),
            "playerColor": self.config["human_color"],
            "options": self.config.get("rule_options", {}),
            "initialMinutes": self.config["initial_minutes"],
            "language": lang,
            "firstMove": setup["firstMove"],
            "redSlots": setup["redSlots"],
            "blackSlots": setup["blackSlots"],
            "tauntsEnabled": self.config.get("taunts", True),
            "ruleVersion": RULE_VERSION,
        }

        def _created(data: dict[str, object]) -> None:
            self.open_network(base, data)
            QMessageBox.information(
                self,
                "房间已创建" if lang != "en" else "Room created",
                f"{'房间号' if lang != 'en' else 'Room code'}：{data['roomId']}",
            )

        # 阶段0 S0-C：建连请求移到线程池 —— 服务不可达时窗口不再冻结最长 15s
        self._request_json_async(
            base + "/api/rooms",
            payload,
            "POST",
            on_done=_created,
            on_error=lambda message: QMessageBox.warning(
                self, "创建失败" if lang != "en" else "Create failed", str(message)
            ),
        )

    def join_online(self) -> None:
        base = self.server_base()
        if not base:
            return
        lang = self.config.get("language", "zh-CN")
        room, ok = QInputDialog.getText(
            self, "加入房间" if lang != "en" else "Join room", "房间号" if lang != "en" else "Room code"
        )
        if not ok or not room:
            return
        name = self.config.get("account_display_name") or ("桌面玩家" if lang != "en" else "Desktop Player")

        def _joined(data: dict[str, object]) -> None:
            self.open_network(base, data)

        # 阶段0 S0-C：建连请求移到线程池 —— 服务不可达时窗口不再冻结最长 8s
        self._request_json_async(
            f"{base}/api/rooms/{room.strip().upper()}/join",
            {
                "playerName": name,
                "avatarUrl": self.config.get("account_avatar_url", ""),
                "language": lang,
                "ruleVersion": RULE_VERSION,
            },
            "POST",
            on_done=_joined,
            on_error=lambda message: QMessageBox.warning(
                self, "加入失败" if lang != "en" else "Join failed", str(message)
            ),
        )

    def spectate_online(self) -> None:
        base = self.server_base()
        if not base:
            return
        room, ok = QInputDialog.getText(self, dl("观战房间"), dl("房间号"))
        if not ok or not room:
            return

        def _spectating(data: dict[str, object]) -> None:
            self.open_network(base, data, True)

        # 阶段0 S0-C：建连请求移到线程池
        self._request_json_async(
            f"{base}/api/rooms/{room.strip().upper()}/spectate",
            {"displayName": dl("桌面观众")},
            "POST",
            on_done=_spectating,
            on_error=lambda message: QMessageBox.warning(self, dl("观战失败"), str(message)),
        )

    def open_network(self, base: str, data: dict[str, object], spectator: bool = False) -> None:
        self.cancel.set()
        self.network_base = base
        self.room_id = data["roomId"]
        self.token = data["token"]
        self.spectator = spectator
        self.revision = data["snapshot"]["revision"]
        self.network_reconnect_attempts = 0
        self.network_closing = False
        self.apply_network_state(data["snapshot"])
        self._connect_network()

    def _connect_network(self) -> None:
        if not self.room_id or not self.token or not self.network_base:
            return
        lang = self.config.get("language", "zh-CN")
        ws = net.ws_url(self.network_base, self.room_id, self.spectator)
        socket = QWebSocket()
        self.network = socket
        socket.textMessageReceived.connect(self.network_message)
        socket.connected.connect(lambda: self._network_connected(socket))
        socket.disconnected.connect(lambda: self._network_disconnected(socket))
        socket.open(QUrl(ws))
        self.statusBar().showMessage(
            f"{'房间' if lang != 'en' else 'Room'} {self.room_id} · {'正在连接' if lang != 'en' else 'Connecting'}"
        )

    def _network_connected(self, socket: QWebSocket) -> None:
        if socket is not self.network:
            return
        # 首帧必须是 auth（token 不再放 URL）。
        socket.sendTextMessage(net.encode_auth(self.token))
        self.network_reconnect_attempts = 0
        lang = self.config.get("language", "zh-CN")
        self.notify("网络已恢复" if lang != "en" else "Network restored", "success", 5000)

    def _network_disconnected(self, socket: QWebSocket) -> None:
        if socket is not self.network:
            return
        code = int(socket.closeCode())
        socket.deleteLater()
        self.network = None
        lang = self.config.get("language", "zh-CN")
        # S1-1：终止条件判定下沉到 net.should_reconnect（纯函数，已被单测覆盖三种终止码）
        if not net.should_reconnect(code, self.network_closing, self.room_id):
            # 终止分支（会话已结束/不可重连的 close code）**不给超时**：迁移前这条是
            # statusBar 的常驻消息，改成 4–8 秒自动消失等于把"你现在掉线了"这件事
            # 在玩家还没读完时就抽走。timeout=0 → 一直显示，直到「网络已恢复」那条
            # success 把它顶掉（恢复消息照常 5s 自动消失）。
            # 注意：**不是**新增常驻指示 —— 复用的就是同一条反馈条，不碰 banner、不碰侧栏。
            # 口径（team-lead G2c 裁定）：**不得新增常驻信息；既有常驻恢复为常驻不算新增**。
            # 全桌面端共 3 条 timeout=0（本条 / 「自动重连失败，请重新加入房间」/
            # 「网络中断，正在重连 (n/N)」），三者在 `git show efeb61c` 原文里都是
            # showMessage 无 timeout，属恢复迁移前语义；且互相顶替，同时只显示 1 条。
            # 下一个人请勿按「只能有一条常驻」砍掉另外两条。
            self.notify("网络已断开" if lang != "en" else "Network disconnected", "error", 0)
            return
        if self.network_reconnect_attempts >= net.MAX_RECONNECT_ATTEMPTS:
            # 同上：迁移前这条也是**无 timeout** 的 statusBar 消息（放弃重连 = 终态，
            # 玩家必须知道"得重新加入房间"，不该 8 秒后就消失）。
            self.notify(
                "自动重连失败，请重新加入房间" if lang != "en" else "Reconnect failed; join the room again",
                "error",
                0,
            )
            return
        delay = net.reconnect_delay(self.network_reconnect_attempts)
        self.network_reconnect_attempts += 1
        # 迁移前同样是**无 timeout**：状态栏一直显示"正在重连 (n/N)"，直到连上
        # （被「网络已恢复」顶掉）或放弃（被上面那条终态 error 顶掉）。逐次重连时
        # 后一条会覆盖前一条，所以常驻不会堆积。
        self.notify(
            f"{'网络中断，正在重连' if lang != 'en' else 'Disconnected, reconnecting'} ({self.network_reconnect_attempts}/{net.MAX_RECONNECT_ATTEMPTS})",
            "warn",
            0,
        )
        QTimer.singleShot(delay, self._connect_network)

    def network_message(self, text: str) -> None:
        message = net.decode_message(text)
        lang = self.config.get("language", "zh-CN")
        if message["type"] == "error":
            QMessageBox.warning(
                self, "服务器拒绝" if lang != "en" else "Server rejected", message["payload"]["message"]
            )
            self.apply_network_state(message["payload"].get("state", {}))
        elif message["type"] == "chat":
            payload = message["payload"]
            if payload.get("automated") and not self.config.get("taunts", True):
                return
            self._append_chat(f"{payload.get('sender', dl('玩家'))}：{payload.get('text', '')}")
        elif message["type"] == "state":
            snapshot = message["payload"]
            game_data = snapshot["game"]
            self.apply_network_state(snapshot)
            draw_key = (game_data.get("pendingDrawOffer"), len(game_data.get("history", [])))
            if draw_key[0] and draw_key[0] != self.session_color.value and draw_key != self._handled_draw_offer:
                self._handled_draw_offer = draw_key
                self.send_network(
                    "draw_response",
                    {
                        "accept": QMessageBox.question(self, t("action.draw", lang), t("dialog.pending_draw", lang))
                        == QMessageBox.StandardButton.Yes
                    },
                )
            undo_key = (game_data.get("pendingUndoOffer"), len(game_data.get("history", [])))
            if undo_key[0] and undo_key[0] != self.session_color.value and undo_key != self._handled_undo_offer:
                self._handled_undo_offer = undo_key
                self.send_network(
                    "undo_response",
                    {
                        "accept": QMessageBox.question(self, t("action.undo", lang), t("dialog.pending_undo", lang))
                        == QMessageBox.StandardButton.Yes
                    },
                )

    def apply_network_state(self, snapshot: dict[str, object] | None) -> None:
        if not snapshot:
            return
        if not should_accept_snapshot(self.room_id, self.revision, snapshot.get("roomId"), snapshot["revision"]):
            return
        game_data = snapshot["game"]
        self.revision = snapshot["revision"]
        self.config["human_color"] = snapshot.get("youAre") or self.config["human_color"]
        self.network_players = {item["color"]: item for item in snapshot.get("players", [])}
        self.puzzle_session = None
        self.puzzle_is_daily = False
        self.puzzle_scored = False
        self.streak_session = None
        self.game = Game.from_state(
            GameState.from_dict(game_data), game_data["profile"]["options"], game_data.get("setup")
        )
        self._reset_ui_cache()
        replay = game_data.get("replay", [])
        self.game._snapshots = [item for item in replay[:-1] if isinstance(item, dict)]
        self.board.set_game(self.game, Color(self.config["human_color"]), False)
        self.board.interactive = not self.spectator
        self.configure_board()
        self.board.locked = False
        if not self.game.state.history:
            self._stats_recorded = False
            self._autosaved = False
            self._autosave_notify_failed = False
        lang = self.config.get("language", "zh-CN")
        self.statusBar().showMessage(
            f"{'房间' if lang != 'en' else 'Room'} {snapshot['roomId']} · {'状态版本' if lang != 'en' else 'revision'} {self.revision}"
        )
        self.refresh()

    def send_network(self, type_: str, payload: object = None) -> None:
        if not self.network or not self.network.isValid():
            QMessageBox.information(self, dl("网络"), dl("连接尚未建立"))
            return
        self.network.sendTextMessage(net.encode_message(type_, self.room_id, self.revision, payload))

    def send_chat(self, quick: bool = False) -> None:
        if not self.network:
            QMessageBox.information(self, dl("聊天"), dl("聊天仅在联机房间中可用"))
            return
        text = self.chat_quick.currentData() if quick else self.chat_input.text().strip()
        if not text:
            return
        self.send_network("chat", {"text": text, "quick": bool(quick)})
        if not quick:
            self.chat_input.clear()

    def close_network(self) -> None:
        self.network_closing = True
        socket = self.network
        self.network = None
        self.room_id = None
        self.token = None
        self.network_base = None
        self.spectator = False
        self.network_reconnect_attempts = 0
        if socket:
            socket.close()
            socket.deleteLater()
        if hasattr(self, "board"):
            self.board.interactive = True

    def refresh(self) -> None:
        """按需刷新界面（250ms 定时器回调）。

        P1-B：此前这里是 12 件事的大杂烩 —— 每 tick 无条件 `history.clear()+addItems`、
        重拼阵亡文本、全盘重绘，还把战绩落盘／自动存档／终局弹窗三个副作用混在中间。
        现在拆成若干只做一件事的小方法，并对**没变化**的部分跳过重建；
        三个副作用集中到 `_settle_finished()`，由哨兵保证各只发生一次。
        """
        if not self.game:
            return
        if not self.network:
            self.game.tick()
        state = self.game.state
        lang = self.config.get("language", "zh-CN")
        history_key = tuple(record.notation for record in state.history)
        self._drop_stale_hint(state)
        self._restore_star_intro_if_deselected()
        self._update_banner(state, lang)
        self._pulse_check_if_needed(state)
        self._update_player_labels(state, lang)
        self._update_clock_warning(state)
        self._update_history(history_key)
        self._update_captured(state, lang)
        self._update_board_if_needed(state, history_key)
        self._update_controls(state, lang)
        self._settle_finished(state, lang)

    def _drop_stale_hint(self, state: GameState) -> None:
        """棋谱一旦变长，就撤掉提示留下的高亮。

        `_apply_move_hint` 把推荐着法放进了 `board.legal` —— 那是**活的**落子通道：
        玩家点落点会真的走那一步。所以局面一变（AI 应着、悔棋、换局），这条高亮
        必须立刻作废，否则点下去就是一步非法棋 + 一个「非法走棋」弹框。
        """
        if self._hint_plies is None:
            return
        if len(state.history) == self._hint_plies:
            return
        self._hint_plies = None
        self.board.selected = None
        self.board.legal = []
        self.board.capturable = set()
        self.board.victims = set()
        self.board.update()

    def _update_banner(self, state: GameState, lang: str) -> None:
        # 优先级**写死**：终局 > 暂停 > 将军 > 行棋。
        # 将军前缀只在 `state.turn` 的一方被将时出现，判断走 `_check_state()` 的
        # 盘面指纹缓存 —— 解开将军后的第一次 refresh 就已经是 False，不会残留一帧。
        if state.finished:
            text = t("status.game_over", lang)
        elif state.paused:
            text = t("status.paused", lang)
        else:
            text = t("status.turn", lang, color=t("common.red" if state.turn is Color.RED else "common.black", lang))
            # 将军提到横幅：盘内那两个字在九宫附近常被棋子盖住，横幅是最稳的位置。
            # 用现成的 `status.check` + `status.turn` 拼接（两词条中英都已存在）。
            if self._check_state(state):
                text = f"{t('status.check', lang)} · {text}"
        # S2-7 配套：题目模式下横幅要说明「在练哪道题、走到第几手」——
        # 否则玩家分不清这是普通对局还是残局训练。
        session = getattr(self, "puzzle_session", None)
        if session is not None:
            step = min(session.cursor + 1, session.total)
            text += (
                f"　·　训练《{session.puzzle.title}》第 {step}/{session.total} 手"
                if lang != "en"
                else f"　·　Puzzle “{session.puzzle.title}” step {step}/{session.total}"
            )
        if self.banner.text() != text:
            self.banner.setText(text)
        # 将军时横幅**加粗 + 换警示色**（与棋盘外框脉冲、王格红圈同一时刻出现）。
        # `_check_state` 有局面指纹缓存，这里再调一次不会重复算 `in_check`。
        checking = (not state.finished) and self._check_state(state)
        # 横幅底色是 `#7f1d1d`（U-15 的 danger-surface）。原先把文字也写成深红 `#b21f1f`，
        # 实测 1.48:1 —— 深红压深红，四个浅色主题全不达标。改用主题里的 `banner_fg`
        # （浅色白字 10.02:1 / 暗色 #410002 10.03:1）。
        # 用 `.get("banner_fg")` 再兜底到 classic 的同一个键：不写字面量颜色，
        # 否则裸色禁令会给它记一条新账（进度条只该往下走）。
        banner_fg = (
            theme.THEMES.get(self.config.get("theme", "classic"), theme.THEMES["classic"]).get("banner_fg")
            or theme.THEMES["classic"]["banner_fg"]
        )
        style = f"font-weight:700; color:{banner_fg};" if checking else ""
        if self.banner.styleSheet() != style:
            self.banner.setStyleSheet(style)

    def _check_state(self, state: GameState) -> bool:
        """轮到的一方是否被将（**同一局面只算一次**，横幅与脉冲共用）。

        `in_check()` 是全盘扫描（`capturable_squares`），不能每 250ms 跑一次：
        只在「局面可能变了」（走子数 / 轮到谁 / 棋子数 / 暂停 / 终局）时才真的去算。
        横幅和棋盘脉冲都要这个结论，所以收成一个入口，避免算两遍。
        """
        # 签名里必须含**盘面指纹**（不能只看走子数/子数）：将军可能在"子数不变、
        # 走子数不变"的情况下被解开（例如同一次结算里挪动了子、或回放/编辑直接改盘面）。
        # `position_key` 是纯字符串拼接，62 枚子约 20µs，远低于 `in_check` 的 0.4ms。
        signature = (self.game.rules.position_key(state), state.paused, state.finished)
        if signature != self._last_check_signature:
            self._last_check_signature = signature
            self._last_check_value = not state.finished and self.game.rules.in_check(state, state.turn)
            # 只在「新局面上第一次判定为将军」时闪一次，同一局面反复 refresh 不重复触发。
            if self._last_check_value:
                self.board.pulse_check()
        return self._last_check_value

    def _pulse_check_if_needed(self, state: GameState) -> None:
        """将军时闪一下棋盘（判定与缓存都在 `_check_state` 里）。"""
        self._check_state(state)

    def _update_player_labels(self, state: GameState, lang: str) -> None:
        for color, label in ((Color.RED, self.red), (Color.BLACK, self.black)):
            player = getattr(self, "network_players", {}).get(color.value, {}) if self.network else {}
            name = player.get("name") or t("common.red" if color is Color.RED else "common.black", lang)
            asset = avatar_asset_name(player.get("avatarUrl", "") if player else "")
            prefix = (
                (f'<img src="{theme.resource("avatars", asset).as_posix()}" width="34" height="34"> ') if asset else ""
            )
            text = f"{prefix}{name}  {self._clock(state.clocks_ms[color])}"
            # 时钟每 250ms 被读一次，但只有「秒数变了」才会真的不同 —— 不比对的话
            # 每秒要做 4 次富文本 setText（会触发重新布局）。
            if label.text() != text:
                label.setText(text)

    def _update_clock_warning(self, state: GameState) -> None:
        threshold = max(0, int(self.config.get("countdown_seconds", 30))) * 1000
        danger_fg = (
            theme.THEMES.get(self.config.get("theme", "classic"), theme.THEMES["classic"]).get("danger")
            or theme.THEMES["classic"]["danger"]
        )
        for color, label in ((Color.RED, self.red), (Color.BLACK, self.black)):
            warn = bool(threshold) and state.clocks_ms[color] <= threshold and not state.paused
            # 时钟告警压在**面板底**上，用 danger（浅底深红 / 深底浅红）：
            # 原来写死 `#b21f1f`，在 dark 主题的面板底上只有 2.28:1。
            style = f"color:{danger_fg};font-weight:bold" if warn else ""
            if label.styleSheet() != style:
                label.setStyleSheet(style)

    def _update_history(self, history_key: tuple[str, ...]) -> None:
        """棋谱列表只在走子序列变化时重建。

        P1-B 的重点：原来是每 tick `clear()+addItems(全部)`，一局 200 手时
        每秒重建 4 次列表，滚动位置也会被打断。
        """
        if history_key == self._last_history_key:
            return
        self._last_history_key = history_key
        self.history.clear()
        self.history.addItems(list(history_key))

    def _update_captured(self, state: GameState, lang: str) -> None:
        red = tuple(theme.NAMES[p.color][p.type] for p in state.captured[Color.RED])
        black = tuple(theme.NAMES[p.color][p.type] for p in state.captured[Color.BLACK])
        key = (red, black, lang)
        if key == self._last_captured_key:
            return
        self._last_captured_key = key
        self.captured.setText(
            f"{t('common.red', lang)}：" + " ".join(red) + f"\n{t('common.black', lang)}：" + " ".join(black)
        )

    def _update_board_if_needed(self, state: GameState, history_key: tuple[str, ...]) -> None:
        """棋盘只在「画面可能不同」时重绘。

        走子动画有自己的 25ms 定时器并自行 `update()`，不需要这里代劳；
        这里负责的是落子、吃子、暂停/锁定遮罩、终局这类由状态驱动的整盘重绘。
        """
        key = (history_key, len(state.pieces), state.turn.value, state.paused, self.board.locked, state.finished)
        if key == self._last_board_key:
            return
        self._last_board_key = key
        self.board.update()

    def _update_controls(self, state: GameState, lang: str) -> None:
        # 图标按钮不显示文字：状态变化只更新 tooltip 与无障碍名（否则 34px 按钮会被文字撑开）
        pause_text = t("action.resume" if state.paused else "action.pause", lang)
        if self.pause.toolTip() != pause_text:
            self.pause.setToolTip(pause_text)
            self.pause.setAccessibleName(pause_text)
            self._refresh_action_icons()
        self.pause.setEnabled(not state.finished)
        self.undo.setEnabled(bool(state.history) and not state.paused)
        self.draw.setEnabled(not state.finished and not state.paused)
        self.resign.setEnabled(not state.finished)
        # 「复活兵卒」分两层判据：
        #   **可见性** = 规则允许吗（`UI_ACTION_REQUIRES`，来自 core，网页同源）；
        #   **可用性** = 现在能点吗（轮到我 / 未终局 / 未暂停）。
        # 规则关掉时按钮直接消失而不是置灰 —— 置灰还要玩家自己猜"为什么不能点"。
        visible = action_visible(self.game.options, "resurrect")
        self.resurrect.setVisible(visible)
        action = getattr(self, "resurrect_action", None)
        if action is not None:
            action.setVisible(visible)
        self.resurrect.setEnabled(visible and not state.finished and not state.paused)
        again_text = t("action.play_again", lang)
        if self.again.toolTip() != again_text:
            self.again.setToolTip(again_text)
            self.again.setAccessibleName(again_text)
        self.again.setEnabled(self.can_play_again() and not self._play_again_pending)

    def can_play_again(self) -> bool:
        """「再来一局」是否可用。

        只有两种局面不给入口：**残局题**（重开会丢掉题目会话）、
        **联机局**（新局要双方重新进房，不是本地能决定的）。
        **未终局也允许**——用户要的是"随时重开"，未结束时由 `trigger_play_again`
        弹一次确认，避免误点丢棋。
        """
        if self.game is None:
            return False
        if self.puzzle_session is not None:
            return False
        if self.network:
            return False
        return True

    def _confirm_restart_unfinished(self) -> bool:
        """未终局时重开的二次确认（单独成方法，便于测试 patch）。"""
        lang = self.config.get("language", "zh-CN")
        title = "确认" if lang != "en" else "Confirm"
        return (
            QMessageBox.question(
                self,
                title,
                t("dialog.confirm_restart", lang),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )

    def trigger_play_again(self) -> None:
        """「再来一局」的唯一入口：右键、结果弹窗、Enter 都走这里。

        - 连点保护：`_play_again_pending` 立刻置位，第二次点击直接被吃掉；
        - **延迟到事件循环**再开新局：结果弹窗是在 `refresh()` 链上弹的，
          直接在弹窗回调里 `new_game()` 会重入刷新。
        """
        if self._play_again_pending or not self.can_play_again():
            return
        if self.game is not None and not self.game.state.finished:
            if not self._confirm_restart_unfinished():
                return
        self._play_again_pending = True
        self.again.setEnabled(False)
        QTimer.singleShot(0, self._play_again_now)

    def _play_again_now(self) -> None:
        self._play_again_pending = False
        self.new_game()

    def keyPressEvent(self, event: object) -> None:
        """Enter / Return = 再来一局（仅终局、且没有模态框时）。

        为什么不是 Ctrl+R：那是「复盘」的快捷键；Ctrl+N 仍是菜单的「新建」。
        """
        key = getattr(event, "key", lambda: None)()
        if (
            key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self.game is not None
            and self.game.state.finished
            and QApplication.activeModalWidget() is None
        ):
            self.trigger_play_again()
            event.accept()
            return
        super().keyPressEvent(event)

    def _settle_finished(self, state: GameState, lang: str) -> None:
        """终局三件事：战绩落盘、自动存档、结果弹窗。各只发生一次。

        `_stats_recorded` / `_autosaved` / `_shown_result` 是三个哨兵 —— 它们
        原先散落在 `refresh()` 末尾，和界面刷新混在一起，看不出「只在第一次
        终局时执行」这层意思。集中到这里之后，`refresh()` 可以按需重复调用。
        """
        if not state.finished:
            self._shown_result = False
            return
        if not self._stats_recorded:
            try:
                record_result(self.game, self.session_color.value)
            except Exception as exc:
                # 本函数跑在 250ms 定时器槽上：异常穿出 refresh() 会让哨兵保持 False，
                # 于是每 250ms 重试一次并抛一次，同时把后面的结果弹窗整段饿死 ——
                # 用户看到的只是「终局什么都不发生」。与自动存档那段同型处理：
                # 失败也要置位（不再重试），并留一条可见的 error 反馈。
                self.notify(dlf("战绩保存失败：{detail}", detail=str(exc)), "error", 8000)
            self._stats_recorded = True
        if self.config.get("autosave", True) and not self._autosaved:
            try:
                path = autosave_game(self.game)
            except Exception as exc:
                # 不只要捕 OSError：序列化层的 TypeError/ValueError 同样会穿出定时器槽，
                # 产生与战绩落盘同型的 250ms 报错循环。失败**不**置位 `_autosaved` ——
                # 磁盘短暂占用这类问题是可恢复的，下一轮应当重试。
                # 但重试每 250ms 一次，所以提示只发一次，避免反馈条刷屏。
                if not self._autosave_notify_failed:
                    self._autosave_notify_failed = True
                    self.notify(
                        ("自动保存失败：" if lang != "en" else "Auto-save failed: ") + f"{exc}", "error", 8000
                    )
            else:
                self._autosaved = True
                self.notify(
                    ("棋谱已自动保存：" if lang != "en" else "Replay auto-saved: ") + f"{path}", "success", 8000
                )
        if not self._shown_result:
            self._shown_result = True
            winner = (
                t("result.draw", lang)
                if state.draw
                else t(
                    "result.victory", lang, color=t("common.red" if state.winner is Color.RED else "common.black", lang)
                )
            )
            if show_result_dialog(
                self, t("dialog.result_title", lang), winner, lang, allow_again=self.can_play_again()
            ):
                # 延迟一帧再开新局：本函数在 refresh 链上，直接调会重入
                QTimer.singleShot(0, self.trigger_play_again)

    def _reset_ui_cache(self) -> None:
        """换了对局之后清掉刷新快照。

        不做的话，两局若「走子数、棋子数、轮到谁」恰好相同，棋盘会被判定成
        「没变化」而不重绘 —— 屏幕上留着上一局的子。所有替换 `self.game` 的地方
        都要调它。
        """
        self._last_check_signature = None
        self._last_check_value = False
        self._last_history_key = None
        self._last_captured_key = None
        self._last_board_key = None

    @staticmethod
    def _clock(ms: int) -> str:
        seconds = max(0, ms // 1000)
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def closeEvent(self, event: object) -> None:
        self.cancel.set()
        self.close_network()
        # G2c：窗口要走就别再替在飞请求保活 —— 放到这里，进程退出前也不留悬挂引用。
        self._pending_http.clear()
        self._hint_workers.clear()
        self.audio.stop()
        save_config(self.config)
        super().closeEvent(event)


def run() -> None:
    # windowed 构建没有控制台：先装崩溃日志，再起 QApplication，启动期崩溃也能留证。
    crashlog.install()
    app = QApplication(sys.argv)
    app.setApplicationName(t("app.name"))
    icon_path = theme.resource("icon.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    theme.load_bundled_fonts()
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    run()
