# -*- coding: utf-8 -*-
"""PySide6 界面主题：深色调色板 + 全局 QSS + 字体选择。

设计取向：
    - 中性深灰底（#16171a / #1d1f24），不做纯黑，久看不累；
    - 单一强调色（#5aa9ff），只用在主操作、选中、进度上；
    - 状态色只用于状态：成功 #4cc38a、警告 #f0b45a、错误 #f2707a；
    - 控件全部扁平、1px 边框、8–12px 圆角，不用立体阴影。

QSS 里全是 { }，所以用 string.Template 的 $name 占位，不用 f-string。
"""

from __future__ import annotations

from string import Template

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication

PALETTE = {
    "bg": "#16171a",
    "bg_alt": "#1d1f24",
    "card": "#22252b",
    "card_hi": "#282c33",
    "line": "#31353d",
    "line_hi": "#3f444e",
    "fg": "#e8eaed",
    "fg_dim": "#9aa0a8",
    "fg_mute": "#6d737c",
    "accent": "#5aa9ff",
    "accent_hi": "#7cbcff",
    "accent_dim": "#2f6da8",
    "ok": "#4cc38a",
    "warn": "#f0b45a",
    "err": "#f2707a",
}

UI_FAMILY_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Segoe UI",
)

MONO_FAMILY_CANDIDATES = (
    "Cascadia Mono",
    "Consolas",
    "JetBrains Mono",
    "DejaVu Sans Mono",
    "Courier New",
)


def pick_family(candidates, fallback: str = "") -> str:
    """挑第一个系统里真有的字体，避免 Qt 静默回退成难看的默认字体。"""
    try:
        available = set(QFontDatabase.families())
    except Exception:
        return fallback or (candidates[0] if candidates else "")
    for name in candidates:
        if name in available:
            return name
    return fallback or (candidates[0] if candidates else "")


def ui_font(size: int = 10, bold: bool = False) -> QFont:
    font = QFont(pick_family(UI_FAMILY_CANDIDATES, "sans-serif"))
    font.setPointSize(size)
    font.setBold(bold)
    return font


def mono_font(size: int = 9, bold: bool = False) -> QFont:
    font = QFont(pick_family(MONO_FAMILY_CANDIDATES, "monospace"))
    font.setPointSize(size)
    font.setBold(bold)
    font.setStyleHint(QFont.Monospace)
    return font


QSS_TEMPLATE = """
QWidget { background: $bg; color: $fg; }
QLabel { background: transparent; }
QMainWindow, QDialog { background: $bg; }

QFrame#Sidebar { background: $bg_alt; border-right: 1px solid $line; }
QLabel#Brand { color: $fg; font-size: 15pt; font-weight: 700; padding: 18px 18px 2px 18px; }
QLabel#BrandSub { color: $fg_mute; font-size: 8pt; padding: 0 18px 14px 18px; }
QPushButton#NavButton { background: transparent; color: $fg_dim; text-align: left;
    padding: 10px 14px; margin: 2px 10px; border: 0; border-radius: 9px; font-size: 10pt; }
QPushButton#NavButton:hover { background: $card; color: $fg; }
QPushButton#NavButton:checked { background: $accent_dim; color: #ffffff; font-weight: 600; }

QFrame#Card { background: $card; border: 1px solid $line; border-radius: 12px; }
QLabel#CardTitle { color: $fg; font-size: 11pt; font-weight: 600; }
QLabel#CardHint { color: $fg_mute; font-size: 8.5pt; }
QLabel#PageTitle { color: $fg; font-size: 16pt; font-weight: 700; }
QLabel#PageSub { color: $fg_mute; font-size: 9pt; }

QFrame#StatTile { background: $bg_alt; border: 1px solid $line; border-radius: 10px; }
QLabel#StatLabel { color: $fg_mute; font-size: 8.5pt; }
QLabel#StatValue { color: $fg; font-size: 18pt; font-weight: 700; }
QLabel#StatValueOk { color: $ok; font-size: 18pt; font-weight: 700; }
QLabel#StatValueAccent { color: $accent; font-size: 18pt; font-weight: 700; }

QPushButton { background: $card_hi; color: $fg; border: 1px solid $line;
    border-radius: 9px; padding: 8px 16px; font-size: 9.5pt; }
QPushButton:hover { background: $line; border-color: $line_hi; }
QPushButton:pressed { background: $line_hi; }
QPushButton:disabled { color: $fg_mute; background: $bg_alt; border-color: $line; }
QPushButton#Primary { background: $accent; color: #0c1319; border: 0; font-weight: 700; }
QPushButton#Primary:hover { background: $accent_hi; }
QPushButton#Primary:disabled { background: $accent_dim; color: $fg_mute; }
QPushButton#Danger { color: $err; }
QPushButton#Danger:hover { background: #3a262a; border-color: $err; }
QPushButton#Ghost { background: transparent; border: 1px solid $line; color: $fg_dim; }
QPushButton#Ghost:hover { color: $fg; border-color: $line_hi; }

QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit { background: $bg;
    border: 1px solid $line; border-radius: 8px; padding: 7px 10px; color: $fg;
    selection-background-color: $accent_dim; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus { border-color: $accent; }
QLineEdit:disabled, QSpinBox:disabled { color: $fg_mute; }
QComboBox::drop-down { border: 0; width: 18px; }
QComboBox QAbstractItemView { background: $card; border: 1px solid $line;
    selection-background-color: $accent_dim; outline: 0; }
QCheckBox { color: $fg_dim; spacing: 8px; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid $line_hi;
    border-radius: 4px; background: $bg; }
QCheckBox::indicator:checked { background: $accent; border-color: $accent; }

QTableWidget, QTableView { background: $card; alternate-background-color: $bg_alt;
    border: 1px solid $line; border-radius: 10px; gridline-color: $line;
    selection-background-color: $accent_dim; selection-color: #ffffff; }
QHeaderView::section { background: $bg_alt; color: $fg_dim; border: 0;
    border-bottom: 1px solid $line; padding: 7px 8px; font-size: 8.5pt; }
QTableWidget::item { padding: 5px 6px; }
QTableCornerButton::section { background: $bg_alt; border: 0; }

QProgressBar { background: $bg; border: 1px solid $line; border-radius: 7px;
    height: 14px; text-align: center; color: $fg_dim; font-size: 8pt; }
QProgressBar::chunk { background: $accent; border-radius: 6px; }

QPlainTextEdit#LogView { background: #101114; border: 1px solid $line;
    border-radius: 10px; padding: 8px; color: $fg_dim; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $line_hi; border-radius: 4px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: $fg_mute; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $line_hi; border-radius: 4px; min-width: 30px; }

QStatusBar { background: $bg_alt; color: $fg_mute; border-top: 1px solid $line; }
QStatusBar::item { border: 0; }
QSplitter::handle { background: $line; }
QSplitter::handle:hover { background: $accent_dim; }
QToolTip { background: $card; color: $fg; border: 1px solid $line_hi; padding: 6px; }
QMenu { background: $card; border: 1px solid $line; padding: 4px; }
QMenu::item { padding: 6px 22px; border-radius: 6px; }
QMenu::item:selected { background: $accent_dim; }
QMessageBox { background: $card; }
QMessageBox QLabel { color: $fg; }
"""


def build_qss() -> str:
    """把调色板灌进 QSS 模板。"""
    return Template(QSS_TEMPLATE).safe_substitute(PALETTE)


def apply_theme(app: QApplication) -> None:
    """装配调色板 + QSS + 默认字体，只在启动时调一次。"""
    p = PALETTE
    app.setStyle("Fusion")
    app.setFont(ui_font(10))
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(p["bg"]))
    palette.setColor(QPalette.WindowText, QColor(p["fg"]))
    palette.setColor(QPalette.Base, QColor(p["card"]))
    palette.setColor(QPalette.AlternateBase, QColor(p["bg_alt"]))
    palette.setColor(QPalette.Text, QColor(p["fg"]))
    palette.setColor(QPalette.Button, QColor(p["card_hi"]))
    palette.setColor(QPalette.ButtonText, QColor(p["fg"]))
    palette.setColor(QPalette.Highlight, QColor(p["accent"]))
    palette.setColor(QPalette.HighlightedText, QColor("#0c1319"))
    palette.setColor(QPalette.ToolTipBase, QColor(p["card"]))
    palette.setColor(QPalette.ToolTipText, QColor(p["fg"]))
    app.setPalette(palette)
    app.setStyleSheet(build_qss())
