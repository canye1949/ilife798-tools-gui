# -*- coding: utf-8 -*-
"""可复用的界面零件：卡片、指标块、日志面板、表格工厂。

这里只放「长得一样、到处都要用」的东西，业务逻辑一律不进来。
"""

from __future__ import annotations

import html
import time
from typing import Iterable, List, Optional, Sequence, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ilife798_gui_theme import PALETTE, mono_font, ui_font


class Card(QFrame):
    """圆角卡片容器：标题 + 可选提示 + 内容区。"""

    def __init__(self, title: str = "", hint: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 16)
        outer.setSpacing(10)

        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("CardTitle")
        self.title_label.setVisible(bool(title))
        self.header.addWidget(self.title_label)
        self.header.addStretch(1)
        outer.addLayout(self.header)

        self.hint_label = QLabel(hint)
        self.hint_label.setObjectName("CardHint")
        self.hint_label.setWordWrap(True)
        self.hint_label.setVisible(bool(hint))
        outer.addWidget(self.hint_label)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(10)
        outer.addLayout(self.body, 1)

    def add_header_widget(self, widget: QWidget) -> None:
        self.header.addWidget(widget)

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self.body.addWidget(widget, stretch)

    def add_layout(self, layout, stretch: int = 0) -> None:
        self.body.addLayout(layout, stretch)

    def set_hint(self, text: str) -> None:
        self.hint_label.setText(text)
        self.hint_label.setVisible(bool(text))


class StatTile(QFrame):
    """一个数字 + 一行说明，用在页头汇总。"""

    def __init__(self, label: str, value: str = "-", tone: str = "normal",
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatTile")
        self.setMinimumWidth(120)
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 10, 14, 12)
        box.setSpacing(2)
        self.label = QLabel(label)
        self.label.setStyleSheet("background: transparent;")
        self.label.setObjectName("StatLabel")
        self.value = QLabel(value)
        self.value.setStyleSheet("background: transparent;")
        self.value.setObjectName("StatValue")
        box.addWidget(self.label)
        box.addWidget(self.value)
        self.set_tone(tone)

    def set_value(self, value: str, tone: Optional[str] = None) -> None:
        self.value.setText(value)
        if tone:
            self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
        name = {
            "ok": "StatValueOk",
            "accent": "StatValueAccent",
        }.get(tone, "StatValue")
        self.value.setObjectName(name)
        self.value.style().unpolish(self.value)
        self.value.style().polish(self.value)


class PageHeader(QWidget):
    """页面顶部：大标题 + 一行说明 + 右侧操作区。"""

    def __init__(self, title: str, subtitle: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("PageTitle")
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("PageSub")
        self.subtitle.setVisible(bool(subtitle))
        left.addWidget(self.title)
        left.addWidget(self.subtitle)
        row.addLayout(left)
        row.addStretch(1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        row.addLayout(self.actions)

    def add_action(self, widget: QWidget) -> None:
        self.actions.addWidget(widget)

    def set_subtitle(self, text: str) -> None:
        self.subtitle.setText(text)
        self.subtitle.setVisible(bool(text))


class LogView(QPlainTextEdit):
    """只读日志面板：带级别配色、最大行数、自动滚动。"""

    MAX_BLOCKS = 4000

    COLORS = {
        "info": PALETTE["fg_dim"],
        "ok": PALETTE["ok"],
        "warn": PALETTE["warn"],
        "err": PALETTE["err"],
        "accent": PALETTE["accent"],
        "fg": PALETTE["fg"],
        "fg_dim": PALETTE["fg_dim"],
    }

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("LogView")
        self.setReadOnly(True)
        self.setFont(mono_font(9))
        self.setMaximumBlockCount(self.MAX_BLOCKS)
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth)  # 长行折行，别让人横着拖
        self._auto_scroll = True
        self.setPlaceholderText("跑批、登录、查询的输出都会出现在这里")

    def append(self, text: str, level: str = "info") -> None:
        """追加一行；level 决定颜色，未知级别按 info。"""
        stamp = time.strftime("%H:%M:%S")
        color = self.COLORS.get(level, self.COLORS["info"])
        safe = html.escape(text).replace(" ", "&nbsp;")
        html_line = (
            f'<span style="color:{PALETTE["fg_mute"]}">{stamp}</span>&nbsp;'
            f'<span style="color:{color}">{safe}</span>'
        )
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.End)
        self.setTextCursor(cursor)
        self.appendHtml(html_line)
        if self._auto_scroll:
            bar = self.verticalScrollBar()
            bar.setValue(bar.maximum())

    def append_block(self, lines: Iterable[str], level: str = "info") -> None:
        for line in lines:
            self.append(line, level)

    def clear_log(self) -> None:
        self.clear()


class LogWindow(QWidget):
    """独立日志窗：主窗不再挤一块日志区，日志单独呼出。

    - 关掉只是隐藏，历史不丢（QWidget.close 默认 hide），再点按钮就回来；
    - 窗口位置/大小由调用方用 QSettings 记住；
    - 未读计数由调用方通过 bump() 累加，呼出时清零。
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("ILife798 · 日志")
        self.setObjectName("LogWindow")
        self.resize(900, 460)
        self.unread = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("运行日志")
        title.setObjectName("CardTitle")
        header.addWidget(title)
        self.counter = QLabel("")
        self.counter.setObjectName("CardHint")
        header.addWidget(self.counter)
        header.addStretch(1)
        self.pin_check = QCheckBox("置顶")
        header.addWidget(self.pin_check)
        clear_button = ghost_button("清空")
        clear_button.clicked.connect(self.clear_log)
        header.addWidget(clear_button)
        self.export_button = ghost_button("导出")
        header.addWidget(self.export_button)
        root.addLayout(header)

        self.view = LogView()
        root.addWidget(self.view, 1)

    # ------------------------------------------------------------ 转发

    def append(self, text: str, level: str = "info") -> None:
        self.view.append(text, level)
        if not self.isVisible():
            self.bump()

    def clear_log(self) -> None:
        self.view.clear_log()
        self.unread = 0
        self.update_counter()

    def bump(self, count: int = 1) -> None:
        self.unread += count
        self.update_counter()

    def update_counter(self) -> None:
        self.counter.setText("" if not self.unread else "未读 %d 条" % self.unread)

    def show_window(self) -> None:
        self.unread = 0
        self.update_counter()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def apply_pin(self) -> None:
        flags = self.windowFlags()
        if self.pin_check.isChecked():
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()


def nav_button(text: str) -> QPushButton:
    """侧边栏导航按钮（可选中）。"""
    button = QPushButton(text)
    button.setObjectName("NavButton")
    button.setCheckable(True)
    button.setAutoExclusive(True)
    button.setCursor(Qt.PointingHandCursor)
    button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    return button


def primary_button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Primary")
    button.setCursor(Qt.PointingHandCursor)
    button.setMinimumHeight(34)
    return button


def ghost_button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Ghost")
    button.setCursor(Qt.PointingHandCursor)
    return button


def danger_button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Danger")
    button.setCursor(Qt.PointingHandCursor)
    return button


def make_table(headers: Sequence[str], stretch_column: int = 1) -> QTableWidget:
    """统一风格的只读表格：整行选择、斑马纹、表头不可点。"""
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(list(headers))
    table.verticalHeader().setVisible(False)
    # 行高统一 26px：以前按字体自动算，中文挤在一起、扫一列很累
    table.verticalHeader().setDefaultSectionSize(26)
    table.setAlternatingRowColors(True)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setSelectionMode(QAbstractItemView.SingleSelection)
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setSortingEnabled(False)
    header = table.horizontalHeader()
    header.setHighlightSections(False)
    header.setSectionResizeMode(QHeaderView.ResizeToContents)
    header.setStretchLastSection(False)
    if 0 <= stretch_column < len(headers):
        header.setSectionResizeMode(stretch_column, QHeaderView.Stretch)
    return table


def set_row(table: QTableWidget, row: int, values: Sequence[str],
            colors: Optional[Sequence[Optional[str]]] = None,
            tooltip: str = "") -> None:
    """写一整行；colors 里给某几列上色（hex 或调色板键名，如 fg / fg_dim / ok / warn）。"""
    for column, value in enumerate(values):
        item = QTableWidgetItem(str(value))
        item.setTextAlignment(int(Qt.AlignVCenter | (Qt.AlignLeft if column in (0, 1) else Qt.AlignRight)))
        if colors and column < len(colors) and colors[column]:
            key = colors[column] or ""
            hex_color = PALETTE.get(key, key)
            item.setForeground(QColor(hex_color))
        if tooltip:
            item.setToolTip(tooltip)
        table.setItem(row, column, item)


def set_cell(table: QTableWidget, row: int, column: int, value: str,
             tone: Optional[str] = None) -> None:
    """只改一个格子（回填增量这类原地更新用）：不动其它列，也不改行序。"""
    item = table.item(row, column)
    if item is None:
        item = QTableWidgetItem("")
        item.setTextAlignment(int(Qt.AlignVCenter | Qt.AlignRight))
        table.setItem(row, column, item)
    item.setText(str(value))
    if tone:
        item.setForeground(QColor(PALETTE.get(tone, tone)))


def fill_table(table: QTableWidget, rows: Sequence[Sequence[str]],
               colors: Optional[Sequence[Sequence[Optional[str]]]] = None,
               tooltips: Optional[Sequence[str]] = None) -> None:
    """整体重填：先断排序/选择信号，填完再恢复，避免闪。"""
    table.setUpdatesEnabled(False)
    table.clearContents()
    table.setRowCount(len(rows))
    for index, values in enumerate(rows):
        row_colors = colors[index] if colors and index < len(colors) else None
        tip = tooltips[index] if tooltips and index < len(tooltips) else ""
        set_row(table, index, values, row_colors, tip)
    table.setUpdatesEnabled(True)


def selected_row(table: QTableWidget) -> int:
    """当前选中行号，没有选中返回 -1。"""
    rows = table.selectionModel().selectedRows() if table.selectionModel() else []
    return rows[0].row() if rows else -1
