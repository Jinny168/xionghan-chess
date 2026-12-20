"""桌面端的 6 个对话框（阶段1 S1-2 从 app.py 抽出，约 300 行）。

- `SettingsDialog`      —— 设置（对局设置 / 棋子规则 / 界面 / 声音 四个 tab）
- `HandicapDialog`      —— 等量让子（摆子）
- `ReplayDialog`        —— 复盘 + AI 分析（分析已异步化，见 workers.AnalysisWorker）
- `TrainingDialog`      —— 残局与排局训练
- `GameLibraryDialog`   —— 本地棋谱库
- `DocumentDialog`      —— 纯文本弹窗（规则/帮助/关于/分析结果复用）

**合成一个模块而不是拆 6 个文件**：结构审计与主程序的方案都指出
「Dialog 拆开只是文件变多，收益有限」，而 `ReplayDialog` 依赖 `DocumentDialog`；
合在一个模块里既省掉跨文件导入，也避免拆完再拼。
"""

from __future__ import annotations

import os
import threading
from dataclasses import asdict
from datetime import date
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from xionghan_chess.core import daily as daily_quiz
from xionghan_chess.core import puzzle_explanations as explanations
from xionghan_chess.core import puzzles as puzzle_chapters
from xionghan_chess.core.ai import PUBLIC_DIFFICULTIES, normalize_difficulty
from xionghan_chess.core.game import Game
from xionghan_chess.core.model import Color, GameState, Move, PieceType
from xionghan_chess.core.profiles import (
    OPTION_DEPENDS_ON,
    PIECE_OPTION_GROUPS,
    PROFILES,
    display_value,
    profile_rule_values,
    stored_value,
)
from xionghan_chess.core.setup import profile_slots
from xionghan_chess.core.storage import game_from_document
from xionghan_chess.core.training_progress import is_defense_puzzle, is_feature_puzzle
from xionghan_chess.i18n import normalize_language, t

from .. import training_store
from ..puzzle_store import available_puzzles, install_puzzles
from ..sandbox import build_sandbox_game, undo_sandbox_move
from ..storage import load_game
from ..texts import TRAINING_THEME_LABELS, difficulty_alias_hint, dl, dlf
from . import piece_assets, theme
from .board_widget import BoardWidget
from .report import build_report
from .workers import AnalysisWorker

# 「棋子美术风格」下拉里的回退项：选中它 = 回到 1.7.0 的字形棋子（`piece_render="glyph"`）。
GLYPH_STYLE_DATA = "glyph"  # 四值之一，见 config.PIECE_STYLES

# 训练主题筛选。主题与难度是**互斥的两个视图**（见 `TrainingDialog._on_*_changed`）：
# 窗口旧注释担心"再加一个筛选项会让人想两个筛选项怎么叠加"，所以这里不是并列 AND，
# 而是选主题就把难度切到「全部难度」，选回具体难度就把主题清空。
TRAINING_THEME_ALL = "all"
TRAINING_THEMES: tuple[tuple[str, str], ...] = (
    (TRAINING_THEME_ALL, TRAINING_THEME_LABELS["all"]),
    ("siege", TRAINING_THEME_LABELS["siege"]),
    ("defense", TRAINING_THEME_LABELS["defense"]),
    ("archer", TRAINING_THEME_LABELS["archer"]),
    ("theme_pawn_resurrection", TRAINING_THEME_LABELS["theme_pawn_resurrection"]),
    ("palace_rush", TRAINING_THEME_LABELS["palace_rush"]),
    ("triple_capture", TRAINING_THEME_LABELS["triple_capture"]),
)


def _puzzle_tags(puzzle: object) -> set[str]:
    return {str(tag) for tag in (getattr(puzzle, "tags", ()) or ())}


def puzzle_matches_theme(puzzle: object, theme: str) -> bool:
    """按受控标签筛主题；识别函数复用 `core.training_progress`，不复制判定口径。

    题库里暂时没有「兵复活 / 入宫速胜 / 三连吃」的专题标签（补题是后续批次的事），
    所以这三项会筛出空列表并由界面给出明确空态，而不是靠标题文字猜题。
    """
    if theme == TRAINING_THEME_ALL:
        return True
    tags = _puzzle_tags(puzzle)
    if theme == "siege":
        return any(tag.startswith("mate") for tag in tags) or "counter" in tags
    if theme == "defense":
        return is_defense_puzzle(puzzle)
    # 标签是题库里的**数据键**（core/puzzles.py::PUZZLE_THEME_TAGS），
    # 与界面语言无关：英文模式下也按原值匹配，不能跟着下拉文案翻译。
    if theme == "archer":
        return puzzle_chapters.PUZZLE_THEME_TAGS["archer"][0] in tags or (
            is_feature_puzzle(puzzle) and "feature:archer" in tags
        )
    # 后三项目前只预留受控标签；后续补题时按同一口径落 tag，界面代码不用再改。
    expected = puzzle_chapters.PUZZLE_THEME_TAGS.get(theme, ())
    return any(tag in tags for tag in expected)


def _fit_to_content(dialog: QDialog, ratio: float = 1.2) -> None:
    """把初始窗口收到"内容 × ratio"，减少大片空白（几何审计 §4：最大 87% 是空的）。

    为什么不在构造里直接算 `sizeHint()`：`__init__` 阶段的 sizeHint 还没把
    子控件的样式/字体算进去（`load_bundled_fonts` 之后还会变），量出来偏小。
    所以排到事件循环第一拍再收 —— 那时布局已完成，`sizeHint()` 是真实需求。

    **不动 `setMinimumSize`**：最小尺寸是另一套判据（审计 §3，且有守卫测试）。
    """
    from PySide6.QtCore import QTimer

    def apply() -> None:
        hint = dialog.sizeHint()
        width = max(dialog.minimumWidth(), min(dialog.width(), int(hint.width() * ratio)))
        height = max(dialog.minimumHeight(), min(dialog.height(), int(hint.height() * ratio)))
        dialog.resize(width, height)

    # 带 context 对象：对话框销毁后定时器自动断开，回调不会再摸已删除的 C++ 对象。
    QTimer.singleShot(0, dialog, apply)


class SettingsDialog(QDialog):
    def __init__(
        self, config: dict, parent: QWidget | None = None, initial_tab: int = 0, standalone: bool = False
    ) -> None:
        super().__init__(parent)
        self.language = normalize_language(config.get("language"))
        self.setWindowTitle(t("settings.desktop_title", self.language))
        self.resize(720, 760)
        _fit_to_content(self)
        self._config = config
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)
        self._create_game_controls(config)
        self._create_sound_controls(config)
        self._create_appearance_controls(config)
        self._create_toggle_controls(config)
        game_tab = self._build_game_tab()
        appearance_tab = self._build_appearance_tab()
        sound_tab = self._build_sound_tab()
        self._active_profile_id = config["profile"]
        self._profile_values = {profile_id: profile_rule_values(profile_id) for profile_id in PROFILES}
        self._profile_values[self._active_profile_id] = profile_rule_values(
            self._active_profile_id, config.get("rule_options", {})
        )
        self.checks = {}
        options = PROFILES[self._active_profile_id].options.merged(self._profile_values[self._active_profile_id])
        rule_page = self._build_rule_page(options)
        # tab 顺序是产品口径，别随手调：对局设置 → 棋子规则 → 界面 → 声音。
        # 每页都能通过菜单独立打开（`standalone=True`），所以顺序只影响
        # 默认构造（多标签形态）与 `Ctrl+,` 落在哪一页。
        tabs.addTab(game_tab, t("settings.game_tab", self.language))
        tabs.addTab(rule_page, t("settings.piece_rules_tab", self.language))
        tabs.addTab(appearance_tab, t("settings.appearance_tab", self.language))
        tabs.addTab(sound_tab, t("settings.sound_tab", self.language))
        self.profile.currentIndexChanged.connect(self._profile_changed)
        self._update_piece_availability()
        self._sync_option_dependencies()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(t("action.confirm", self.language))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("action.cancel", self.language))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        tabs.setCurrentIndex(max(0, min(tabs.count() - 1, int(initial_tab))))
        self.tabs = tabs
        if standalone:
            # 拆成独立窗口：只留当前页。标签栏一藏，它就是一个普通的设置窗口，
            # 菜单里四个入口各开各的，不用先开总设置再找标签。
            tabs.tabBar().setVisible(False)
            self.setWindowTitle(tabs.tabText(tabs.currentIndex()))
            self.resize(560, min(700, max(360, self.sizeHint().height())))

    def _create_game_controls(self, config: dict) -> None:
        self.profile = QComboBox()
        [self.profile.addItem(t(f"profile.{p.id}", self.language), p.id) for p in PROFILES.values()]
        self.profile.setCurrentIndex(max(0, self.profile.findData(config["profile"])))
        self.language_select = QComboBox()
        self.language_select.addItem(t("language.zh-CN", self.language), "zh-CN")
        self.language_select.addItem(t("language.en", self.language), "en")
        self.language_select.setCurrentIndex(max(0, self.language_select.findData(self.language)))
        self.game_mode = QComboBox()
        self.game_mode.addItem(t("mode.ai", self.language), "ai")
        self.game_mode.addItem(t("mode.local_full", self.language), "local")
        self.game_mode.setCurrentIndex(max(0, self.game_mode.findData(config.get("game_mode", "ai"))))
        # ⚠️ 口径：`difficulty.*` 文案里凡写"每手约 N 秒"，数字来源必须是**实测完成时刻**，
        # 而不是 `CONFIGS[d].time_limit`。hard=12 就是教训：12 是配置上限，而玩家实际等待
        # 将来会变成"提前返回时刻"，两者不再相等。当前文案仍是 12 秒（本版本确实跑满 12s），
        # 等"提前收手"落地后要连同大师档一起改（大师不吃提前收手，"与高级同预算"会说谎）。
        self.difficulty = QComboBox()
        for value in PUBLIC_DIFFICULTIES:
            self.difficulty.addItem(t(f"difficulty.{value.value}", self.language), value.value)
        # 旧档（easy/expert/master）**不是未知**：归一后落到三档，并在顶部插一条
        # 不可选提示「已并入入门/高级」。真正不认识的值才走「未知档位 + 回落默认」，
        # 绝不允许静默落到第 0 项——那会把高级玩家无声降级。
        raw_difficulty = str(config["difficulty"])
        normalized = normalize_difficulty(raw_difficulty)
        alias_hint = difficulty_alias_hint(raw_difficulty) if normalized != raw_difficulty.strip().lower() else None
        self._unknown_difficulty = self.difficulty.findData(normalized) < 0
        if self._unknown_difficulty:
            self.difficulty.insertItem(0, dlf("未知档位「{name}」，已回落到默认", name=raw_difficulty), raw_difficulty)
            self.difficulty.model().item(0).setEnabled(False)
            self.difficulty.setCurrentIndex(max(0, self.difficulty.findData("medium")))
        else:
            if alias_hint:
                self.difficulty.insertItem(0, alias_hint, raw_difficulty)
                self.difficulty.model().item(0).setEnabled(False)
            self.difficulty.setCurrentIndex(max(0, self.difficulty.findData(normalized)))
        self.color = QComboBox()
        self.color.addItem(t("option.red_first", self.language), "red")
        self.color.addItem(t("option.black_second", self.language), "black")
        self.color.setCurrentIndex(max(0, self.color.findData(config["human_color"])))
        self.first_move = QComboBox()
        self.first_move.addItem(t("desktop.first_red", self.language), "red")
        self.first_move.addItem(t("desktop.first_black", self.language), "black")
        self.first_move.addItem(t("desktop.first_random", self.language), "random")
        self.first_move.setCurrentIndex(max(0, self.first_move.findData(config.get("first_move", "red"))))
        self.minutes = QSpinBox()
        self.minutes.setRange(1, 180)
        self.minutes.setValue(config["initial_minutes"])
        self.countdown = QComboBox()
        [
            (self.countdown.addItem(t("option.last_seconds", self.language, count=value), value))
            for value in (10, 30, 60)
        ]
        self.countdown.addItem(t("option.off", self.language), 0)
        self.countdown.setCurrentIndex(max(0, self.countdown.findData(config.get("countdown_seconds", 30))))

    def _create_sound_controls(self, config: dict) -> None:
        self.sound = QCheckBox(t("settings.sound_effects", self.language))
        self.sound.setChecked(config["sound"])
        self.music = QCheckBox(t("settings.music", self.language))
        self.music.setChecked(config.get("music", False))
        self.music_style = QComboBox()
        self.music_style.addItem(t("option.music_fc", self.language), "fc")
        self.music_style.addItem(t("option.music_qq", self.language), "qq")
        self.music_style.setCurrentIndex(max(0, self.music_style.findData(config.get("music_style", "fc"))))
        self.sound_volume = QSlider(Qt.Orientation.Horizontal)
        self.sound_volume.setRange(0, 100)
        self.sound_volume.setValue(config.get("sound_volume", 70))
        self.sound_pack = QComboBox()
        self.sound_pack.addItem(dl("经典"), "classic")
        self.sound_pack.addItem(dl("网页合成"), "web")
        self.sound_pack.setCurrentIndex(max(0, self.sound_pack.findData(str(config.get("sound_pack", "classic")))))
        self.music_volume = QSlider(Qt.Orientation.Horizontal)
        self.music_volume.setRange(0, 100)
        self.music_volume.setValue(config.get("music_volume", 40))

    def _create_appearance_controls(self, config: dict) -> None:
        self.theme = QComboBox()
        [
            (self.theme.addItem(t(f"option.theme_{value}", self.language), value))
            for value in ("classic", "green", "blue", "purple", "dark")
        ]
        self.theme.setCurrentIndex(max(0, self.theme.findData(config.get("theme", "classic"))))
        self.font = QComboBox()
        [
            (self.font.addItem(text, value))
            for value, text in (
                ("system", dl("微软雅黑")),
                ("kaiti", dl("楷体")),
                ("songti", dl("宋体")),
                ("fangsong", dl("仿宋")),
            )
        ]
        self.font.setCurrentIndex(max(0, self.font.findData(config.get("font", "system"))))
        # 背景只保留 5 张图（「原色（无背景图片）」已下线；老配置的 "none" 由 config 迁移到 "1"）
        self.background = QComboBox()
        [(self.background.addItem(dlf("背景 {index}", index=index), str(index))) for index in range(1, 6)]
        self.background.setCurrentIndex(max(0, self.background.findData(str(config.get("background", "1")))))
        # 「棋子美术风格」下拉的第一项是**回退项**：选中它 = `piece_render="glyph"`。
        # 没有它就成了单向门 —— 用户切到图片风格后再也回不到 1.7.0 的字形棋子。
        # 只有四个值：字形 + 三套美术（`piece_render` 由它派生，不再单独让用户选）
        self.piece_style = QComboBox()
        self.piece_style.addItem(t("desktop.atlas_glyph_mode_default", self.language), GLYPH_STYLE_DATA)
        [
            (self.piece_style.addItem(t(f"option.piece_{value}", self.language), value))
            for value in ("traditional", "modern", "cartoon")
        ]
        current = config.get("piece_style", "glyph")
        if current not in ("glyph", "traditional", "modern", "cartoon"):
            current = "glyph"
        self.piece_style.setCurrentIndex(max(0, self.piece_style.findData(current)))
        # 整套风格资源缺失（目录被改名的极端情况）时，该风格在下拉里**不可选** ——
        # 与图谱的「该风格资源缺失」保持一致；棋盘另有字形回退，所以程序不崩。
        for _index in range(1, self.piece_style.count()):
            _data = self.piece_style.itemData(_index)
            if _data and piece_assets.preload(_data) == 0:
                _item = self.piece_style.model().item(_index)
                if _item is not None:
                    _item.setEnabled(False)

    def _create_toggle_controls(self, config: dict) -> None:
        self.animations = QCheckBox(t("settings.animation", self.language))
        self.animations.setChecked(config.get("animations", True))
        self.selection_highlight = QCheckBox(t("settings.selection", self.language))
        self.selection_highlight.setChecked(config.get("selection_highlight", True))
        self.legal_targets = QCheckBox(t("settings.legal_targets", self.language))
        self.legal_targets.setChecked(config.get("legal_targets", True))
        self.capture_hints = QCheckBox(t("settings.capture_hints", self.language))
        self.capture_hints.setChecked(config.get("capture_hints", True))
        self.archer_star_hints = QCheckBox(t("settings.star_hints", self.language))
        self.archer_star_hints.setChecked(config.get("archer_star_hints", False))
        self.archer_star_hints.setToolTip(t("settings.star_hints_hint", self.language))
        self.high_contrast = QCheckBox(t("settings.high_contrast_pieces", self.language))
        self.high_contrast.setChecked(config.get("high_contrast_pieces", False))
        self.high_contrast.setObjectName("firstScreenHighContrast")
        self.piece_badges = QCheckBox(t("settings.piece_badges", self.language))
        self.piece_badges.setChecked(config.get("piece_badges", False))
        self.piece_badges.setObjectName("firstScreenPieceBadges")
        self.taunts = QCheckBox("棋灵挑衅短语" if self.language != "en" else "AI taunts")
        self.taunts.setChecked(config.get("taunts", True))
        self.autosave = QCheckBox(t("settings.autosave_desktop", self.language))
        self.autosave.setChecked(config.get("autosave", True))

    def _build_game_tab(self) -> QWidget:
        game_tab = QWidget()
        game_layout = QVBoxLayout(game_tab)
        # 高对比 / 徽记从「界面」页提到默认设置页首屏：它们是玩家找得到才会用的线索，
        # 藏在字体和背景下面等于默认态永远无人问津。两个既有开关只换位置，不改默认值。
        shortcuts = QGroupBox(dl("首屏显示开关"))
        shortcut_layout = QHBoxLayout(shortcuts)
        shortcut_layout.addWidget(self.high_contrast)
        shortcut_layout.addWidget(self.piece_badges)
        shortcut_layout.addStretch()
        game_layout.addWidget(shortcuts)
        game_form = QFormLayout()
        game_form.addRow(t("settings.game_mode", self.language), self.game_mode)
        game_form.addRow(t("settings.profile", self.language), self.profile)
        game_form.addRow(t("difficulty.label", self.language), self.difficulty)
        game_form.addRow(t("settings.human_color", self.language), self.color)
        game_form.addRow(t("settings.initial_minutes", self.language), self.minutes)
        game_form.addRow(t("settings.countdown", self.language), self.countdown)
        game_form.addRow(t("desktop.first_move", self.language), self.first_move)
        game_layout.addLayout(game_form)
        game_layout.addWidget(self.autosave)
        game_layout.addStretch()
        return game_tab

    def _build_appearance_tab(self) -> QWidget:
        appearance_tab = QWidget()
        appearance_form = QFormLayout(appearance_tab)
        appearance_form.addRow(t("language.label", self.language), self.language_select)
        appearance_form.addRow(t("settings.board_theme", self.language), self.theme)
        appearance_form.addRow(t("settings.font", self.language), self.font)
        appearance_form.addRow(t("settings.background", self.language), self.background)
        # 「预览三风格」与菜单「帮助 → 棋子图谱」打开的是**同一个**窗口（同一实现）。
        piece_row = QWidget()
        piece_row_layout = QHBoxLayout(piece_row)
        piece_row_layout.setContentsMargins(0, 0, 0, 0)
        piece_row_layout.addWidget(self.piece_style, 1)
        preview = QPushButton(dl("预览三风格"))
        preview.clicked.connect(self.open_piece_atlas)
        piece_row_layout.addWidget(preview)
        appearance_form.addRow(t("settings.piece_style", self.language), piece_row)
        appearance_form.addRow(t("settings.animation", self.language), self.animations)
        appearance_form.addRow(t("settings.selection", self.language), self.selection_highlight)
        appearance_form.addRow(t("settings.legal_targets", self.language), self.legal_targets)
        appearance_form.addRow(t("settings.capture_hints", self.language), self.capture_hints)
        appearance_form.addRow(t("settings.star_hints", self.language), self.archer_star_hints)
        appearance_form.addRow("棋灵挑衅" if self.language != "en" else "AI taunts", self.taunts)
        return appearance_tab

    def _build_sound_tab(self) -> QWidget:
        sound_tab = QWidget()
        sound_form = QFormLayout(sound_tab)
        sound_form.addRow(t("settings.sound_effects", self.language), self.sound)
        sound_form.addRow(t("settings.sound_volume", self.language), self.sound_volume)
        sound_form.addRow(dl("音效风格"), self.sound_pack)
        sound_form.addRow(t("settings.music", self.language), self.music)
        sound_form.addRow(t("settings.music_style", self.language), self.music_style)
        sound_form.addRow(t("settings.music_volume", self.language), self.music_volume)
        return sound_tab

    def _build_rule_page(self, options: object) -> QWidget:
        # 通用裁定（自我将军 / 三次重复）属于**规则**，不属于「开一局怎么开」——
        # 它们留在对局设置页会让「这局判定变了」和「我设了时间」混在一处。
        rule_page = QWidget()
        rule_layout = QVBoxLayout(rule_page)
        general = QGroupBox(t("settings.general_rules", self.language))
        general_layout = QVBoxLayout(general)
        for key in ("enforce_self_check", "threefold_draw"):
            check = QCheckBox(t(f"rule.{key}", self.language))
            check.setChecked(display_value(key, getattr(options, key)))
            self.checks[key] = check
            general_layout.addWidget(check)
        rule_layout.addWidget(general)

        # 这里只留展示元数据（标题 / 说明键）；规则开关键来自 core 的共享分组表。
        piece_definitions = {
            PieceType.KING: ("piece.king_label", "piece_rule.king_long"),
            PieceType.ROOK: ("piece.rook_label", "piece_rule.rook_long"),
            PieceType.HORSE: ("piece.horse_label", "piece_rule.horse_long"),
            PieceType.ELEPHANT: ("piece.elephant_label", "piece_rule.elephant_long"),
            PieceType.ADVISOR: ("piece.advisor_label", "piece_rule.advisor_long"),
            PieceType.CANNON: ("piece.cannon_label", "piece_rule.cannon_long"),
            PieceType.PAWN: ("piece.pawn_label", "piece_rule.pawn_long"),
            PieceType.GUARD: ("piece.guard_label", "piece_rule.guard_long"),
            PieceType.ARCHER: ("piece.archer_label", "piece_rule.archer_long"),
            PieceType.THUNDER: ("piece.thunder_label", "piece_rule.thunder_long"),
            PieceType.PATROL: ("piece.patrol_label", "piece_rule.patrol_long"),
        }
        content = QWidget()
        content_layout = QVBoxLayout(content)
        self.piece_groups = {}
        for kind, (title_key, description_key) in piece_definitions.items():
            rules = PIECE_OPTION_GROUPS.get(kind, ())
            group = QGroupBox(t(title_key, self.language))
            group_layout = QVBoxLayout(group)
            self.piece_groups[kind] = group
            detail = QLabel(t(description_key, self.language))
            detail.setWordWrap(True)
            detail.setStyleSheet(f"color:{theme.secondary(str(self._config.get('theme', 'classic')))}")
            group_layout.addWidget(detail)
            appear_key = f"{kind.value}_appear"
            appear = QCheckBox(t("settings.piece_appear", self.language))
            appear.setChecked(bool(getattr(options, appear_key)))
            self.checks[appear_key] = appear
            group_layout.addWidget(appear)
            for key in rules:
                check = QCheckBox(t(f"rule.{key}_short", self.language))
                check.setChecked(display_value(key, getattr(options, key)))
                check._option_key = key
                self.checks[key] = check
                group_layout.addWidget(check)
            content_layout.addWidget(group)
        content_layout.addStretch()
        self.checks["king_appear"].setChecked(True)
        self.checks["king_appear"].setEnabled(False)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)
        rule_layout.addWidget(scroll, 1)
        return rule_page

    def open_piece_atlas(self) -> None:
        """打开棋子图谱（与应用菜单「帮助 → 棋子图谱」同一个窗口）。

        图谱里点「使用此风格」会即时改 `piece_style` —— 这里把主窗口的
        `apply_piece_style` 传下去，棋盘立刻重绘；返回后下拉框跟随新值，
        点「确定」不会把它改回去。
        """
        from .piece_atlas import PieceAtlasDialog

        parent = self.parent()
        applier = getattr(parent, "apply_piece_style", None)
        PieceAtlasDialog(self._config, parent or self, applier).exec()
        # 图谱里可能选了风格，也可能选回「书法字形」—— 下拉框按 `piece_render`
        # 决定停在哪一项，否则点「确定」会把刚切过去的画法又覆盖掉。
        current = (
            GLYPH_STYLE_DATA
            if self._config.get("piece_render", "glyph") == "glyph"
            else self._config.get("piece_style", "traditional")
        )
        self.piece_style.setCurrentIndex(max(0, self.piece_style.findData(current)))

    def _update_piece_availability(self) -> None:
        profile = PROFILES[self.profile.currentData()]
        for kind in PieceType:
            # 软删的兵种（甲/楯）不在弹窗里，没有对应复选框 → 跳过而不是 KeyError
            check = self.checks.get(f"{kind.value}_appear")
            if check is None:
                continue
            available = kind in profile.enabled_piece_types
            self.piece_groups[kind].setEnabled(available)
            check.setEnabled(available and kind is not PieceType.KING)
            if not available:
                check.setChecked(False)
            elif kind is PieceType.KING:
                check.setChecked(True)

    def _capture_profile_values(self) -> None:
        # 界面勾选 = 正向增强；写回配置前必须换回存储语义（见 NEGATED_OPTIONS）
        values = {key: stored_value(key, check.isChecked()) for key, check in self.checks.items()}
        values["king_appear"] = True
        self._profile_values[self._active_profile_id] = values

    def _profile_changed(self) -> None:
        self._capture_profile_values()
        self._active_profile_id = self.profile.currentData()
        values = self._profile_values[self._active_profile_id]
        for key, check in self.checks.items():
            check.setChecked(display_value(key, values.get(key, False)))
        self._update_piece_availability()
        self._sync_option_dependencies()

    def _sync_option_dependencies(self) -> None:
        """上游关掉时，把"必然失效"的下游开关置灰并说明原因。

        引擎侧本来就有 `and` 守卫（如 `straight and advisor_can_leave_palace and ...`），
        所以置灰只是**把真相显式说出来**，不改任何判定结果；关掉上游时下游的勾选值保留，
        重新开启上游即恢复原设置。
        """
        for child, parents in OPTION_DEPENDS_ON.items():
            box = self.checks.get(child)
            if box is None:
                continue
            sources = [self.checks[p] for p in parents if p in self.checks]
            if not sources:
                continue
            if not hasattr(box, "_dependency_sources"):
                # 只接一次信号，避免 profile 切换时重复连接
                for source in sources:
                    source.toggled.connect(
                        lambda _checked=False, target=box, group=sources: self._apply_dependency(target, group)
                    )
                box._dependency_sources = sources
            self._apply_dependency(box, sources)

    def _apply_dependency(self, box, sources) -> None:
        enabled = True
        for source in sources:
            key = getattr(source, "_option_key", None)
            checked = source.isChecked()
            enabled = enabled and (checked if key is None else stored_value(key, checked))
        if box.isEnabled() != enabled:
            box.setEnabled(enabled)
        box.setToolTip("" if enabled else t("rule.depends_disabled", self.language))

    def value(self) -> dict:
        self._capture_profile_values()
        values = self._profile_values[self._active_profile_id]
        previous = self.parent().config if self.parent() else {}
        # 画法就是一个字段：选中「书法字形」= `piece_style="glyph"`（不再保留旧美术偏好，
        # 四个值互斥才不会有"风格是现代但画法是字形"这种自相矛盾的配置）。
        choice = self.piece_style.currentData()
        piece_style = choice if choice in ("glyph", "traditional", "modern", "cartoon") else "glyph"
        piece_render = "glyph" if piece_style == GLYPH_STYLE_DATA else "image"
        return {
            "profile": self.profile.currentData(),
            "language": self.language_select.currentData(),
            "game_mode": self.game_mode.currentData(),
            "difficulty": self.difficulty.currentData(),
            "human_color": self.color.currentData(),
            "first_move": self.first_move.currentData(),
            "initial_minutes": self.minutes.value(),
            "countdown_seconds": self.countdown.currentData(),
            "sound": self.sound.isChecked(),
            "music": self.music.isChecked(),
            "music_style": self.music_style.currentData(),
            "sound_volume": self.sound_volume.value(),
            "sound_pack": self.sound_pack.currentData(),
            "music_volume": self.music_volume.value(),
            "theme": self.theme.currentData(),
            "font": self.font.currentData(),
            "background": self.background.currentData(),
            "piece_style": piece_style,
            "piece_render": piece_render,
            "flipped": previous.get("flipped", False),
            "setup_slots": previous.get("setup_slots", {}),
            "account_token": previous.get("account_token", ""),
            "animations": self.animations.isChecked(),
            "selection_highlight": self.selection_highlight.isChecked(),
            "legal_targets": self.legal_targets.isChecked(),
            "capture_hints": self.capture_hints.isChecked(),
            "archer_star_hints": self.archer_star_hints.isChecked(),
            "high_contrast_pieces": self.high_contrast.isChecked(),
            "piece_badges": self.piece_badges.isChecked(),
            "taunts": self.taunts.isChecked(),
            "autosave": self.autosave.isChecked(),
            "server_url": previous.get("server_url", "http://127.0.0.1:8000"),
            "rule_options": values,
        }


class HandicapDialog(QDialog):
    def __init__(
        self, profile_id: str, options: dict, selected: dict | None = None, parent: QWidget | None = None
    ) -> None:
        lang = parent.config.get("language", "zh-CN") if parent and hasattr(parent, "config") else "zh-CN"
        super().__init__(parent)
        self.language = lang
        self.setWindowTitle(t("desktop.handicap_title", lang))
        self.resize(720, 620)
        self.setMinimumSize(520, 480)
        _fit_to_content(self)
        profile = PROFILES[profile_id]
        active = profile.options.merged(options)
        slots = profile_slots(profile, active)
        defaults = {color: [slot["id"] for slot in slots if slot["color"] == color] for color in ("red", "black")}
        self.selected = {color: list((selected or {}).get(color, defaults[color])) for color in defaults}
        self.checks = {}
        layout = QVBoxLayout(self)
        note = QLabel(t("desktop.handicap_note", lang))
        layout.addWidget(note)
        columns = QHBoxLayout()
        layout.addLayout(columns, 1)
        for color, title in (("red", dl("红方")), ("black", dl("黑方"))):
            group = QGroupBox(title)
            group_layout = QVBoxLayout(group)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            content = QWidget()
            items = QVBoxLayout(content)
            for slot in (item for item in slots if item["color"] == color):
                check = QCheckBox(
                    f"{theme.NAMES[Color(color)][PieceType(slot['type'])]}  {slot['type']}  ({slot['row'] + 1},{slot['col'] + 1})"
                )
                check.setChecked(slot["id"] in self.selected[color])
                check.setProperty("slot_id", slot["id"])
                check.setProperty("color", color)
                if slot["type"] == "king":
                    check.setChecked(True)
                    check.setEnabled(False)
                check.toggled.connect(self._update_counts)
                self.checks[slot["id"]] = check
                items.addWidget(check)
            items.addStretch()
            scroll.setWidget(content)
            group_layout.addWidget(scroll)
            columns.addWidget(group)
        self.counts = QLabel()
        layout.addWidget(self.counts)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Reset
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(t("action.confirm", lang))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("action.cancel", lang))
        buttons.button(QDialogButtonBox.StandardButton.Reset).setText(t("action.reset", lang))
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(lambda: self._set_all(True))
        layout.addWidget(buttons)
        self._update_counts()

    def _set_all(self, checked: bool) -> None:
        for check in self.checks.values():
            check.setChecked(checked)
        self._update_counts()

    def _update_counts(self) -> None:
        counts = {
            color: sum(check.isChecked() and check.property("color") == color for check in self.checks.values())
            for color in ("red", "black")
        }
        self.counts.setText(dlf("红方 {red} 枚 · 黑方 {black} 枚", red=counts["red"], black=counts["black"]))

    def _accept(self) -> None:
        result = self.value()
        if len(result["red"]) != len(result["black"]):
            QMessageBox.warning(
                self, t("desktop.invalid_setup", self.language), t("desktop.equal_setup", self.language)
            )
            return
        self.accept()

    def value(self) -> dict:
        return {
            color: [
                slot_id
                for slot_id, check in self.checks.items()
                if check.property("color") == color and check.isChecked()
            ]
            for color in ("red", "black")
        }


class ReplayDialog(QDialog):
    def __init__(self, game: Game, config: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.language = normalize_language(config.get("language"))
        self.setWindowTitle(t("dialog.replay_title", self.language))
        self.resize(960, 820)
        self.setMinimumSize(820, 560)
        _fit_to_content(self)
        # 复盘分析的取消信号：关窗即置位，让后台分析在下一手前退出
        # （否则关窗后还要等 `40 手 × 每手预算` 才停得下来）。
        self._analysis_cancel = threading.Event()
        self.snapshots = [GameState.from_dict(item) for item in game._snapshots] + [game.state.clone()]
        self.options = asdict(game.options)
        self.setup = game.setup.to_dict()
        # 推演沙盘：源只能是快照，绝不持有权威 Game 的可变引用。
        self._sandbox_active = False
        self._sandbox_game: Game | None = None
        self._sandbox_source_history: int | None = None
        self._sandbox_trial = False  # 关键手试走：只走一步看看，不提供沙盘内悔棋
        self._sandbox_source_step = -1
        self._key_move_buttons: list[QPushButton] = []
        layout = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.info)
        split = QSplitter()
        layout.addWidget(split, 1)
        self.board = BoardWidget()
        self.board.interactive = False
        self.board.set_appearance(
            config.get("theme", "classic"),
            str(config.get("background", "none")),
            config.get("piece_style", "traditional"),
            config.get("piece_render", "glyph"),
        )
        split.addWidget(self.board)
        side = QWidget()
        side_layout = QVBoxLayout(side)
        self.tabs = QTabWidget()
        self.moves = QListWidget()
        self.moves.addItem(f"0. {t('desktop.opening', self.language)}")
        self.moves.addItems([f"{index}. {record.notation}" for index, record in enumerate(game.state.history, 1)])
        self.moves.currentRowChanged.connect(self.set_step)
        self.tabs.addTab(self.moves, t("desktop.replay_moves", self.language))
        sandbox_panel = QWidget()
        sandbox_layout = QVBoxLayout(sandbox_panel)
        self.sandbox_hint = QLabel(t("desktop.sandbox_hint", self.language))
        self.sandbox_hint.setWordWrap(True)
        sandbox_layout.addWidget(self.sandbox_hint)
        self.sandbox_enter = QPushButton(t("desktop.sandbox_enter", self.language))
        self.sandbox_undo = QPushButton(t("desktop.sandbox_undo", self.language))
        self.sandbox_reset = QPushButton(t("desktop.sandbox_reset", self.language))
        self.sandbox_exit = QPushButton(t("desktop.sandbox_exit", self.language))
        self.sandbox_enter.clicked.connect(self._sandbox_enter)
        self.sandbox_undo.clicked.connect(self._sandbox_undo)
        self.sandbox_reset.clicked.connect(self._sandbox_reset)
        self.sandbox_exit.clicked.connect(self._sandbox_exit)
        for button in (self.sandbox_enter, self.sandbox_undo, self.sandbox_reset, self.sandbox_exit):
            sandbox_layout.addWidget(button)
        sandbox_layout.addStretch(1)
        self.tabs.addTab(sandbox_panel, t("desktop.sandbox_tab", self.language))
        self.tabs.currentChanged.connect(self._on_sandbox_tab)
        side_layout.addWidget(self.tabs, 1)
        # 分析完成后才填这组档位标签：点它以该手**之前**的局面进沙盘试走。
        self.key_move_panel = QGroupBox(dl("关键手试走（浅层参考）"))
        key_panel_layout = QVBoxLayout(self.key_move_panel)
        key_hint = QLabel(dl("点档位标签：从该手之前的局面试走，不写回棋谱"))
        key_hint.setWordWrap(True)
        key_panel_layout.addWidget(key_hint)
        self._key_move_layout = QVBoxLayout()
        key_panel_layout.addLayout(self._key_move_layout)
        self.key_move_panel.setVisible(False)
        side_layout.addWidget(self.key_move_panel)
        split.addWidget(side)
        split.setSizes([700, 230])
        controls = QHBoxLayout()
        for text, callback in (
            ("|<", lambda: self.set_step(0)),
            ("<", lambda: self.set_step(self.slider.value() - 1)),
            (">", lambda: self.set_step(self.slider.value() + 1)),
            (">|", lambda: self.set_step(len(self.snapshots) - 1)),
        ):
            button = QPushButton(text)
            button.clicked.connect(callback)
            controls.addWidget(button)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, len(self.snapshots) - 1)
        self.slider.valueChanged.connect(self.show_step)
        controls.addWidget(self.slider, 1)
        self.play = QPushButton(t("desktop.play", self.language))
        self.play.clicked.connect(self.toggle_play)
        controls.addWidget(self.play)
        close = QPushButton(t("dialog.exit_replay", self.language))
        close.clicked.connect(self.accept)
        controls.addWidget(close)
        layout.addLayout(controls)
        self.timer = QTimer(self)
        self.timer.setInterval(900)
        self.timer.timeout.connect(self.next_step)
        self.set_step(len(self.snapshots) - 1)

        analyze = QPushButton(t("desktop.analysis", self.language))
        analyze.clicked.connect(self.show_analysis)
        controls.insertWidget(0, analyze)

        # 只轮询界面状态（AI 是否开始思考 / 对局是否已前进），不做任何后台计算。
        self.sandbox_poll = QTimer(self)
        self.sandbox_poll.setInterval(250)
        self.sandbox_poll.timeout.connect(self._refresh_sandbox_status)
        self.sandbox_poll.start()
        self._refresh_sandbox_status()

    def closeEvent(self, event: object) -> None:
        self._analysis_cancel.set()  # 关窗即取消后台分析
        self.sandbox_poll.stop()
        super().closeEvent(event)

    # ── 推演沙盘（复盘侧栏第二标签）─────────────────────────────────────────
    def _ai_thinking(self) -> bool:
        """只读地看主窗口的 AI 思考态；单测里没有 parent 时按空闲处理。"""
        timer = getattr(self.parent(), "thinking_timer", None)
        return bool(timer is not None and timer.isActive())

    def _sandbox_source(self, step: int = -1) -> Game | None:
        """G5：从指定快照取源（默认最后节点），绝不把权威 Game 交出去。

        关键手试走传 `ply - 1`：复盘快照 `step` 是"第 step 手走完之后"，所以
        "该手之前"就是前一格。这里只选源，真正的沙盘仍由 `build_sandbox_game()`
        统一构造 —— 不为历史局面另开一条构造路径。
        """
        if not self.snapshots:
            return None
        index = step if step >= 0 else len(self.snapshots) + step
        if index < 0 or index >= len(self.snapshots):
            return None
        return Game.from_state(self.snapshots[index].clone(), self.options, setup=self.setup)

    def _sandbox_build_failed(self, exc: Exception) -> None:
        """沙盘副本构造失败：把原因告诉用户，并把状态行还给"进入沙盘"提示。"""
        QMessageBox.warning(self, dl("沙盘不可用"), dlf("无法构造沙盘：{reason}", reason=exc))
        self._refresh_sandbox_status()

    def _build_sandbox(self, step: int = -1, *, silent: bool = False) -> Game | None:
        """按既有 `build_sandbox_game()` 路径造副本；失败时返回 None。

        `silent=True` 只用于给关键手入口做可达性预检：构造不了的条目要灰掉，
        不能在分析刚结束时连弹几个警告框。
        """
        try:
            source = self._sandbox_source(step)
            return None if source is None else build_sandbox_game(source)
        except Exception as exc:  # noqa: BLE001 —— 只读副本构造，失败必须说明原因
            if not silent:
                self._sandbox_build_failed(exc)
            return None

    def _on_sandbox_tab(self, index: int) -> None:
        if index == 1:
            self._sandbox_enter()
        else:
            self._sandbox_exit()

    def _activate_sandbox(self, sandbox: Game, *, step: int, trial: bool) -> None:
        """唯一的"棋盘改指向沙盘"入口；普通沙盘与关键手试走只差 trial 标记。"""
        self._sandbox_game = sandbox
        self._sandbox_active = True
        self._sandbox_trial = trial
        self._sandbox_source_step = step
        authoritative = getattr(self.parent(), "game", None)
        self._sandbox_source_history = len(authoritative.state.history) if authoritative else None
        # 信号层隔离：复盘棋盘在这条链路上只发给沙盘自己的 move()，不碰 app.human_move。
        # 进入路径都有 `_sandbox_active` 守卫，退出路径负责断开，无需在这里猜着 disconnect。
        self.board.move_requested.connect(self._sandbox_move)
        self.board.set_game(sandbox, Color.RED, True)
        self.board.interactive = True
        self.slider.setEnabled(False)
        self.moves.setEnabled(False)
        self.play.setEnabled(False)
        # 关键手试走明确不做沙盘内悔棋：隐藏 + 禁用，底层 API 原样留给普通沙盘。
        self.sandbox_undo.setVisible(not trial)
        self.sandbox_undo.setEnabled(not trial)
        self._refresh_sandbox_status()

    def _sandbox_enter(self) -> None:
        if self._sandbox_active or self._ai_thinking():
            self._refresh_sandbox_status()
            return
        sandbox = self._build_sandbox()
        if sandbox is None:
            self._refresh_sandbox_status()
            return
        self._activate_sandbox(sandbox, step=-1, trial=False)

    def _try_key_move(self, ply: int) -> None:
        """从关键手**之前**的快照试走；关掉入口时既不写谱也不碰权威局。"""
        if self._sandbox_active or self._ai_thinking():
            self._refresh_sandbox_status()
            return
        step = ply - 1
        sandbox = self._build_sandbox(step)
        if sandbox is None:
            self._refresh_sandbox_status()
            return
        self._activate_sandbox(sandbox, step=step, trial=True)
        self.tabs.setCurrentIndex(1)  # 试走入口在复盘侧栏，切过去才能落子

    def _sandbox_exit(self) -> None:
        if not self._sandbox_active:
            return
        try:
            self.board.move_requested.disconnect(self._sandbox_move)
        except (RuntimeError, TypeError):
            pass
        self._sandbox_active = False
        self._sandbox_game = None
        self._sandbox_source_history = None
        self._sandbox_trial = False
        self._sandbox_source_step = -1
        self.sandbox_undo.setVisible(True)
        self.board.interactive = False
        self.slider.setEnabled(True)
        self.moves.setEnabled(True)
        self.play.setEnabled(True)
        # 退出后才放行复盘控制面：按滑块当前位置回到复盘局面。
        # set_step 在滑块值未变时不会发 valueChanged，必须补一次 show_step，
        # 否则棋盘仍指向刚丢弃的沙盘 Game —— 退出即污染，最难查的那一种。
        self.set_step(self.slider.value())
        self.show_step(self.slider.value())
        self._refresh_sandbox_status()

    def _sandbox_reset(self) -> None:
        if not self._sandbox_active:
            return
        sandbox = self._build_sandbox(self._sandbox_source_step)
        if sandbox is None:
            return  # 构造失败时保持当前沙盘不动（_build_sandbox 已提示原因）
        self._sandbox_game = sandbox
        self.board.set_game(self._sandbox_game, Color.RED, True)
        self.board.interactive = True
        self._refresh_sandbox_status()

    def _sandbox_move(self, move: Move) -> None:
        if not self._sandbox_active or self._sandbox_game is None:
            return
        self._sandbox_game.move(move)
        self._refresh_sandbox_status()

    def _sandbox_undo(self) -> None:
        if self._sandbox_trial or not self._sandbox_active or self._sandbox_game is None:
            return
        if not undo_sandbox_move(self._sandbox_game):
            self.sandbox_hint.setText(t("desktop.sandbox_no_undo", self.language))

    def _refresh_sandbox_status(self) -> None:
        """G2/G6/G7：AI 思考中置灰；对局已前进则冻结并提示，绝不自动跟随。"""
        thinking = self._ai_thinking()
        self.sandbox_enter.setEnabled(bool(self.snapshots) and not thinking and not self._sandbox_active)
        self.sandbox_undo.setEnabled(self._sandbox_active and not thinking and not self._sandbox_trial)
        self.sandbox_reset.setEnabled(self._sandbox_active and not thinking)
        self.sandbox_exit.setEnabled(self._sandbox_active)
        stale = False
        if self._sandbox_active:
            authoritative = getattr(self.parent(), "game", None)
            history = getattr(getattr(authoritative, "state", None), "history", None)
            stale = (
                self._sandbox_source_history is not None
                and history is not None
                and len(history) != self._sandbox_source_history
            )
            self.board.interactive = not thinking and not stale
        if thinking:
            text = t("desktop.sandbox_thinking", self.language)
        elif stale:
            text = t("desktop.sandbox_stale", self.language)
        elif self._sandbox_active:
            text = t("desktop.sandbox_active", self.language)
        else:
            text = t("desktop.sandbox_hint", self.language)
        self.sandbox_hint.setText(text)

    def _rebuild_key_move_entries(self, key_moves: list[dict[str, object]]) -> None:
        """把报告的关键手档位转成可点标签；构造不了的条目灰掉而不是硬开。"""
        while self._key_move_layout.count():
            item = self._key_move_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._key_move_buttons = []

        for move in key_moves:
            ply = int(move.get("ply", 0))
            quality = str(move.get("quality_label", ""))
            button = QPushButton(dlf("第 {ply} 手 · {quality} · 试走", ply=ply, quality=quality))
            button.setObjectName(f"keyMoveTrial{ply}")
            reachable = (
                1 <= ply < len(self.snapshots)
                and not self._ai_thinking()
                and self._build_sandbox(ply - 1, silent=True) is not None
            )
            button.setEnabled(reachable)
            button.setToolTip(
                dl("从该手之前的局面试走；不写回棋谱")
                if reachable
                else dl("该手之前局面无法构造沙盘，暂不可试走")
            )
            button.clicked.connect(lambda _checked=False, p=ply: self._try_key_move(p))
            self._key_move_layout.addWidget(button)
            self._key_move_buttons.append(button)
        self.key_move_panel.setVisible(bool(self._key_move_buttons))

    def show_analysis(self) -> None:
        # 阶段0 S0-C：analyze_game 原先在 GUI 线程同步跑，复盘窗直接冻结。
        # 移到线程池，完成后经 Signal 回到 GUI 线程弹结果；手数上限见
        # workers.ANALYSIS_PLY_CAP（与 web/webapp 同值）。
        game = Game.from_state(self.snapshots[-1].clone(), self.options)
        game._snapshots = [item.to_dict() for item in self.snapshots[:-1]]
        worker = AnalysisWorker(game, self._analysis_cancel)
        worker.signals.finished.connect(self._show_analysis_result)
        worker.signals.finished.connect(self._restore_analysis_info)
        worker.signals.failed.connect(self._analysis_failed)
        # QDialog 没有 statusBar()，进度落在对话框自己的 QLabel 上；线程池取全局
        # 实例，不依赖 parent 是否为 QMainWindow（复盘窗常被无 parent 地构造）。
        self.info.setText(dl("正在分析对局…"))
        QThreadPool.globalInstance().start(worker)

    def _restore_analysis_info(self) -> None:
        """分析结束/失败后把提示行还给复盘步信息；沙盘态不打断试走。"""
        if not self._sandbox_active:
            self.show_step(self.slider.value())

    def _analysis_failed(self, message: object) -> None:
        self._restore_analysis_info()
        QMessageBox.warning(self, dl("分析失败"), str(message))

    def _show_analysis_result(self, result: object) -> None:
        labels = {
            "best": dl("最佳"),
            "good": dl("良好"),
            "inaccuracy": dl("欠准"),
            "mistake": dl("失误"),
            "blunder": dl("严重失误"),
        }
        lines = ["  ".join(f"{labels[key]} {value}" for key, value in result["summary"].items())]
        # webapp 同口径：满上限时补一句「（仅分析前 N 手）」，不让玩家以为全谱都看过了。
        capped = int(result.get("cappedPlies", 0))
        if capped:
            lines.append(dlf("（仅分析前 {n} 手）", n=capped))
        lines.append("")
        report = build_report(result)
        self._rebuild_key_move_entries(report.key_moves)
        lines.extend(report.lines)
        lines.append("")
        # 呈现轻量非权威（P0-1）：逐手只留档位，不显示分值。
        lines.append(dl("逐手档位（浅层参考）："))
        lines.extend(
            dlf(
                "{ply}. {notation} · {quality}",
                ply=item["ply"],
                notation=item["notation"],
                quality=labels[item["quality"]],
            )
            for item in result["moves"]
        )
        DocumentDialog(t("desktop.analysis_title", self.language), "\n".join(lines), self).exec()

    def set_step(self, step: int) -> None:
        # 沙盘态拖滑块会把棋盘指向过期 Game —— 最隐蔽的污染路径，入口直接挡掉。
        if self._sandbox_active:
            return
        self.slider.setValue(max(0, min(len(self.snapshots) - 1, step)))

    def show_step(self, step: int) -> None:
        if self._sandbox_active:
            return
        state = self.snapshots[step].clone()
        replay = Game.from_state(state, self.options)
        self.board.set_game(replay, Color.RED, True)
        self.board.interactive = False
        notation = state.history[-1].notation if state.history else t("desktop.opening", self.language)
        self.info.setText(
            dlf("第 {step} / {total} 步 · {notation}", step=step, total=len(self.snapshots) - 1, notation=notation)
        )
        self.moves.blockSignals(True)
        self.moves.setCurrentRow(step)
        self.moves.blockSignals(False)

    def toggle_play(self) -> None:
        if self.timer.isActive():
            self.timer.stop()
            self.play.setText(t("desktop.play", self.language))
        else:
            if self.slider.value() >= self.slider.maximum():
                self.set_step(0)
            self.timer.start()
            self.play.setText(t("action.pause", self.language))

    def next_step(self) -> None:
        if self._sandbox_active:
            return
        if self.slider.value() >= self.slider.maximum():
            self.timer.stop()
            self.play.setText(t("desktop.play", self.language))
            return
        self.set_step(self.slider.value() + 1)


class TrainingDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        lang = parent.config.get("language", "zh-CN") if parent and hasattr(parent, "config") else "zh-CN"
        super().__init__(parent)
        self.language = lang
        self.setWindowTitle(t("desktop.training_title", lang))
        self.resize(760, 560)
        self.setMinimumSize(560, 420)
        _fit_to_content(self)
        self.selected_game = None
        self.selected_puzzle = None
        self.config = getattr(parent, "config", None) or {}
        layout = QVBoxLayout(self)
        # 每日一题：**固定在最上方**、不随难度筛选变化。它是"今天为什么打开这个窗口"的入口，
        # 藏在难度下拉后面就失去了意义（`daily` 的连续天数也只在这条路径上更新）。
        self.started_daily = False
        self.started_streak = False
        self.daily_puzzles = []
        self.daily_puzzle = None
        self.daily_button = QPushButton(t("desktop.daily", lang))
        self.daily_button.clicked.connect(self.start_daily)
        # 它是这个窗口的主入口，别做成和下拉框一样矮的一条（实测默认只有 20px 高）
        self.daily_button.setMinimumHeight(34)
        layout.addWidget(self.daily_button)
        # 批次 A：连对挑战（一错即止）副入口。每日一题仍是唯一实心主操作，连对用边框按钮，
        # 标题下带一行小字副标题"一错即止"，与既有 winStreak（对局胜局）严格区分。
        streak_state = training_store.read(self.config)
        best = streak_state["streak"]["best"]
        streak_label = f"{t('training.streak', lang)} · {t('training.streakSub', lang)}"
        if best:
            streak_label += f" · {t('training.streakBest', lang, count=best)}"
        self.streak_button = QPushButton(streak_label)
        self.streak_button.clicked.connect(self.start_streak)
        self.streak_button.setObjectName("streakEntry")  # 稳定选择器，供测试与样式定位
        layout.addWidget(self.streak_button)
        filters = QHBoxLayout()
        self.level = QComboBox()
        self.level.addItem(t("desktop.beginner", lang), "beginner")
        self.level.addItem(t("desktop.advanced", lang), "advanced")
        self.level.addItem(t("desktop.master", lang), "master")
        # 主题筛选时把难度切到「全部难度」；索引 0 仍是 beginner，兼容既有导入题测试。
        self.level.addItem(dl("全部难度（按主题）"), None)
        self.level.setObjectName("trainingDifficulty")
        self.theme = QComboBox()
        for data, label in TRAINING_THEMES:
            self.theme.addItem(dl(label), data)
        self.theme.setObjectName("trainingTheme")
        filters.addWidget(self.level)
        filters.addWidget(self.theme)
        import_button = QPushButton(t("desktop.import_puzzles", lang))
        import_button.clicked.connect(self.import_puzzles)
        filters.addWidget(import_button)
        layout.addLayout(filters)
        hint = QLabel(dl("主题与难度二选一：选主题后难度不限；改回难度会清空主题"))
        hint.setObjectName("trainingFilterHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _: self.start_selected())
        layout.addWidget(self.list, 1)
        actions = QHBoxLayout()
        self.hint = QPushButton(t("desktop.hint", lang))
        self.hint.clicked.connect(self.show_hint)
        start = QPushButton(t("desktop.start_training", lang))
        start.clicked.connect(self.start_selected)
        close = QPushButton(t("common.close", lang))
        close.clicked.connect(self.reject)
        actions.addWidget(self.hint)
        actions.addStretch()
        actions.addWidget(start)
        actions.addWidget(close)
        layout.addLayout(actions)
        self._updating_filters = False
        self._last_difficulty_index = 0
        self.level.currentIndexChanged.connect(self._on_level_changed)
        self.theme.currentIndexChanged.connect(self._on_theme_changed)
        self.puzzles = []
        self.reload()

    def _on_theme_changed(self, _index: int) -> None:
        """主题生效时难度让位；切回「全部主题」则恢复上一次的具体难度。"""
        if self._updating_filters:
            return
        self._updating_filters = True
        try:
            if self.theme.currentData() != TRAINING_THEME_ALL:
                self.level.setCurrentIndex(self.level.findData(None))
            elif self.level.currentData() is None:
                self.level.setCurrentIndex(self._last_difficulty_index)
        finally:
            self._updating_filters = False
        self.reload()

    def _on_level_changed(self, _index: int) -> None:
        """选回具体难度就清空主题，始终只有一个筛选维度在生效。"""
        if self._updating_filters:
            return
        self._updating_filters = True
        try:
            if self.level.currentData() is not None:
                self._last_difficulty_index = self.level.currentIndex()
                self.theme.setCurrentIndex(self.theme.findData(TRAINING_THEME_ALL))
        finally:
            self._updating_filters = False
        self.reload()

    def reload(self) -> None:
        # P1-K：随包题库 + 用户导入的题库（见 desktop/puzzle_store.py）。
        all_puzzles, warning = available_puzzles()
        self.daily_puzzles = all_puzzles
        self.daily_puzzle = daily_quiz.pick_daily(all_puzzles, date.today())
        difficulty = self.level.currentData()
        theme = self.theme.currentData()
        self.puzzles = [
            item
            for item in all_puzzles
            if (difficulty is None or item.difficulty == difficulty) and puzzle_matches_theme(item, theme)
        ]
        self.list.clear()
        # 批次 A：解锁状态与星级从 training_store 读（章节顺序仍从 core.CHAPTERS）。
        state = training_store.read(self.config)
        unlocked = state["unlocked"]
        stars = state["stars"]
        summaries = {row["chapter"]: row for row in training_store.summary(self.config, all_puzzles)}
        # A2：按战役章节分组。**用不可选的分组标题**而不是新加一个下拉框 ——
        # 窗口已经有一个难度筛选，再加一个"章节"会让人先想"这两个筛选项怎么叠加"。
        grouped = {}
        for puzzle in self.puzzles:
            grouped.setdefault(puzzle.chapter, []).append(puzzle)
        for chapter in sorted(grouped, key=puzzle_chapters.chapter_order):
            if chapter:
                info = summaries.get(chapter, {})
                label = f"{chapter}　★{info.get('stars', 0)}/{info.get('max', 0)}"
                if chapter not in unlocked:
                    prev = self._prev_chapter(chapter)
                    label += f"　🔒 {t('training.locked', self.language, chapter=prev)}"
            else:
                # 自由练习：13 条 drill，不限序、不计星、不进解锁。
                label = f"{t('desktop.drills', self.language)}　·　{t('training.freeHint', self.language)}"
            header = QListWidgetItem(f"—— {label} ——")
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(header)
            locked = bool(chapter) and chapter not in unlocked
            for puzzle in grouped[chapter]:
                earned = stars.get(puzzle.id, 0)
                rating = ("★" * earned + "☆" * (3 - earned)) if earned else ""
                title = f"{puzzle.title}  ·  {puzzle.description}"
                if rating:
                    title = f"{rating}  {title}"
                if locked:
                    title = f"🔒 {title}"
                item = QListWidgetItem(title)
                # 记住 id：分组标题插入后行号不再等于 self.puzzles 的下标
                item.setData(Qt.ItemDataRole.UserRole, puzzle.id)
                if locked:
                    # 锁定题不可选（flags 保持非 NoItemFlags，仍带 id，满足分组测试契约）
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                self.list.addItem(item)
        if not self.puzzles and theme != TRAINING_THEME_ALL:
            name = next(label for data, label in TRAINING_THEMES if data == theme)
            note = QListWidgetItem(
                dlf("题库暂无「{theme}」主题的题；切回「全部主题」可看全部题目", theme=dl(name))
            )
            note.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(note)
        if warning:
            # 自定义题库坏了不该让窗口打不开 —— 但要让人知道它被忽略了
            note = QListWidgetItem("⚠ " + warning)
            note.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(note)
        self._refresh_daily_button()

    def _prev_chapter(self, chapter: str) -> str:
        """前一章名（锁文案用"先走完〈前一章〉"）。"""
        order = puzzle_chapters.CHAPTERS
        index = order.index(chapter) if chapter in order else -1
        return order[index - 1] if index > 0 else order[0]

    def _daily_record(self) -> daily_quiz.DailyRecord:
        """从主窗口的配置里读今日记录；拿不到就当空记录（第一次运行）。"""
        config = getattr(self.parent(), "config", None)
        return daily_quiz.DailyRecord.from_dict((config or {}).get("daily"))

    def _refresh_daily_button(self) -> None:
        if self.daily_puzzle is None:
            self.daily_button.setText(t("desktop.daily", self.language))
            self.daily_button.setEnabled(False)
            return
        self.daily_button.setEnabled(True)
        today = date.today()
        record = self._daily_record()
        done = record.day == today.isoformat() and record.done
        # 打开当天的记录会惰性归零（昨天没做完就断了），所以这里的 streak 已经是"有效值"
        streak = daily_quiz.start_today(record, today, self.daily_puzzle).streak
        label = t("desktop.daily", self.language)
        if done:
            label = f"{label} · {t('desktop.daily_done', self.language)}"
        elif streak:
            label = f"{label} · {t('desktop.daily_streak', self.language, count=streak + 1)}"
        self.daily_button.setText(label)

    def start_daily(self) -> None:
        """直接开当天的题 —— 不经过难度筛选，也不需要先选中列表项。"""
        puzzle = self.daily_puzzle
        if puzzle is None:
            return
        self.selected_puzzle = puzzle
        self.selected_game = game_from_document(puzzle.document)
        self.started_daily = True
        self.accept()

    def start_streak(self) -> None:
        """连对挑战入口（一错即止）：不选题、直接 accept，由主窗口按题池开第一题。"""
        self.started_streak = True
        self.selected_game = None
        self.accept()

    def current(self) -> object:
        """按 item 上记的 id 取题 —— 分组标题会让行号与 `self.puzzles` 失配。"""
        item = self.list.currentItem()
        if item is None:
            return None
        puzzle_id = item.data(Qt.ItemDataRole.UserRole)
        return next((puzzle for puzzle in self.puzzles if puzzle.id == puzzle_id), None)

    def show_hint(self) -> None:
        puzzle = self.current()
        parts: list[str] = []
        if puzzle and puzzle.hints:
            parts.append(puzzle.hints[0])
        if puzzle:
            # 解析跟在原有指路提示之后，作为最后一条；drill 没有解析就不追加。
            explanation = explanations.hint_for(puzzle.id)
            if explanation:
                parts.append(explanation)
        QMessageBox.information(
            self,
            t("desktop.hint", self.language),
            "\n\n".join(parts) if parts else t("desktop.select_puzzle", self.language),
        )

    def start_selected(self) -> None:
        puzzle = self.current()
        # 锁章的题不可闯（双击/回车也可能触发）：再守一道，防止绕过 disabled 状态。
        if puzzle and puzzle.chapter and puzzle.chapter not in training_store.read(self.config)["unlocked"]:
            return
        # S2-7 配套：除了载入局面，还要把题目本身交出去 —— 主窗口要靠它的
        # `solution` 判对错。此前只 `accept()`，解法字段在桌面端形同废纸。
        if puzzle:
            self.selected_puzzle = puzzle
            self.selected_game = game_from_document(puzzle.document)
            self.accept()

    def import_puzzles(self) -> None:
        """P1-K：真的把外部题库并入用户题库，而不是只弹一句「已选择」。"""
        path, _ = QFileDialog.getOpenFileName(self, dl("导入题库"), "", "JSON (*.json)")
        if not path:
            return
        try:
            result = install_puzzles(Path(path))
        except Exception as exc:  # 非法题库：给出原因，不写坏存储
            QMessageBox.warning(self, dl("题库导入失败"), dlf("{exc}\n\n文件：{path}", exc=exc, path=path))
            return
        QMessageBox.information(self, dl("题库导入"), result.summary)
        self.reload()


class GameLibraryDialog(QDialog):
    def __init__(self, folder: Path, config: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(dl("本地棋谱库"))
        self.resize(700, 520)
        self.setMinimumSize(560, 380)
        _fit_to_content(self)
        self.folder = folder
        self.config = config
        self.selected_path: Path | None = None
        self.folder.mkdir(parents=True, exist_ok=True)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(dlf("棋谱目录：{path}", path=self.folder)))
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        files = sorted(
            (*self.folder.glob("*.xhgame"), *self.folder.glob("*.fen"), *self.folder.glob("*.json")),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for path in files:
            item = QListWidgetItem(f"{path.stem}    {path.stat().st_size // 1024 + 1} KB")
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.list.addItem(item)
        if not files:
            self.list.addItem(dl("暂无本地棋谱；结束对局后将自动保存到这里"))
        actions = QHBoxLayout()
        replay = QPushButton(dl("复盘"))
        resume = QPushButton(dl("继续对局"))
        open_folder = QPushButton(dl("打开目录"))
        close = QPushButton(dl("关闭"))
        replay.clicked.connect(self.replay_selected)
        resume.clicked.connect(self.resume_selected)
        open_folder.clicked.connect(self.open_folder)
        close.clicked.connect(self.reject)
        for button in (replay, resume, open_folder, close):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.list.itemDoubleClicked.connect(lambda _: self.replay_selected())

    def current_path(self) -> Path | None:
        item = self.list.currentItem()
        value = item.data(Qt.ItemDataRole.UserRole) if item else None
        return Path(value) if value else None

    def replay_selected(self) -> None:
        path = self.current_path()
        if not path:
            return
        try:
            ReplayDialog(load_game(path), self.config, self).exec()
        except Exception as exc:
            QMessageBox.warning(self, dl("棋谱读取失败"), str(exc))

    def resume_selected(self) -> None:
        path = self.current_path()
        if path:
            self.selected_path = path
            self.accept()

    def open_folder(self) -> None:
        try:
            os.startfile(self.folder)
        except OSError as exc:
            QMessageBox.warning(self, dl("打开目录失败"), str(exc))


class DocumentDialog(QDialog):
    def __init__(self, title: str, content: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 680)
        self.setMinimumSize(420, 360)
        _fit_to_content(self)
        layout = QVBoxLayout(self)
        browser = QTextBrowser()
        browser.setHtml(content) if content.lstrip().startswith("<") else browser.setMarkdown(content)
        layout.addWidget(browser)
        lang = getattr(parent, "config", {}).get("language", "zh-CN") if parent else "zh-CN"
        close = QPushButton(t("common.close", lang))
        close.clicked.connect(self.accept)
        layout.addWidget(close)
