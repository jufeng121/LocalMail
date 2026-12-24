"""视觉主题：颜色令牌、图标字符与全局样式表。

设计依据（开源多账户邮件客户端设计系统的通行做法）：
1. 不设顶部品牌横幅，竖向空间全部让给邮件；
2. 单一蓝色族承担主操作、焦点、未读、活动导航，不引入第二个竞争强调色；
3. 侧栏用冷灰画布，列表与阅读面用纯白，分隔线细而可见；
4. 文本按主/次/弱三级，弱色只用于时间戳与元信息。
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

# ---------------------------------------------------------------- 颜色令牌

BG_APP = "#F6F7F9"
BG_SIDEBAR = "#F6F7F9"
BG_CONTENT = "#FFFFFF"
BG_HOVER = "#ECEEF2"
BG_SELECTED = "#E3EBFB"
BG_INPUT = "#FFFFFF"

BORDER = "#E7EAEE"
BORDER_STRONG = "#D9DDE3"

TEXT_PRIMARY = "#16181A"
TEXT_SECONDARY = "#5C6570"
TEXT_MUTED = "#9AA3AD"

ACCENT = "#2762E9"
ACCENT_HOVER = "#1D53CC"
ACCENT_SOFT = "#E3EBFB"

DANGER = "#D93025"
SUCCESS = "#1E8E3E"
WARNING = "#B06000"

UNREAD_BAR = "#2762E9"

AVATAR_COLORS = [
    "#4C7DF0", "#E0736B", "#4CAF7D", "#B27CE0",
    "#E0A03C", "#4CB8C4", "#D96FA0", "#7B8FA8",
]

# 账户头像用平台专属色，便于一眼区分收件箱归属
PLATFORM_COLORS = {
    "qq": "#3D7BF7",
    "163": "#3FA876",
    "gmail": "#E06C60",
    "outlook": "#2B7CD3",
}

# ---------------------------------------------------------------- 图标

ICON_FONT = "Segoe MDL2 Assets"
UI_FONT = "Microsoft YaHei UI"

I_MAIL = "\uE715"
I_EDIT = "\uE70F"
I_REPLY = "\uE97A"
I_FORWARD = "\uE72A"
I_DELETE = "\uE74D"
I_REFRESH = "\uE72C"
I_SETTINGS = "\uE713"
I_SEARCH = "\uE721"
I_ATTACH = "\uE723"
I_STAR = "\uE734"
I_STAR_FILL = "\uE735"
I_INBOX = "\uE715"
I_SEND = "\uE724"
I_DRAFT = "\uE70F"
I_MARK_UNREAD = "\uE7A8"
I_CHEVRON = "\uE76C"
I_CHECK = "\uE73E"
I_INFO = "\uE946"
I_MENU = "\uE700"
I_FOLDER = "\uE8B7"


def icon_font(size: int = 10) -> QFont:
    font = QFont(ICON_FONT)
    font.setPointSize(size)
    return font


def text_icon(char: str) -> str:
    """把图标字符包一层，供 QLabel 等富文本场景使用。"""
    return f'<span style="font-family:{ICON_FONT};">{char}</span>'


def avatar_pixmap(text: str, size: int = 32, color: str | None = None) -> QPixmap:
    """生成首字母圆形头像。"""
    pixmap = QPixmap(size, size)
    pixmap.setDevicePixelRatio(1.0)
    pixmap.fill(Qt.transparent)

    seed = sum(ord(c) for c in (text or "?")) % len(AVATAR_COLORS)
    fill = QColor(color or AVATAR_COLORS[seed])

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setBrush(fill)
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(QRectF(0.5, 0.5, size - 1, size - 1))

    letter = (text or "?").strip()[:1].upper()
    font = QFont(UI_FONT)
    font.setPointSize(max(9, int(size * 0.42)))
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, letter)
    painter.end()
    return pixmap


def avatar_icon(text: str, size: int = 20, color: str | None = None) -> QIcon:
    return QIcon(avatar_pixmap(text, size, color))


def glyph_icon(char: str, color: str = TEXT_SECONDARY, size: int = 18) -> QIcon:
    """把图标字体字符渲染成 QIcon，供 QTreeWidget / QAction 使用。"""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    font = QFont(ICON_FONT)
    font.setPixelSize(int(size * 0.8))
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, char)
    painter.end()
    return QIcon(pixmap)


def dot_pixmap(color: str, size: int = 8) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def dot_icon(color: str, canvas: int = 18, dot: int = 8) -> QIcon:
    """在透明画布中央画一个实心圆点，用作账户/状态标记。"""
    pixmap = QPixmap(canvas, canvas)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setBrush(QColor(color))
    painter.setPen(Qt.NoPen)
    offset = (canvas - dot) / 2
    painter.drawEllipse(QRectF(offset, offset, dot, dot))
    painter.end()
    return QIcon(pixmap)


# ---------------------------------------------------------------- 样式表

APP_QSS = f"""
QWidget {{
    font-family: "{UI_FONT}", "Segoe UI", sans-serif;
    font-size: 13px;
    color: {TEXT_PRIMARY};
}}
QMainWindow, QDialog {{ background: {BG_CONTENT}; }}

/* 侧栏 */
QWidget#sidebar {{ background: {BG_SIDEBAR}; border-right: 1px solid {BORDER}; }}
QTreeWidget#sidebarTree {{
    background: transparent; border: none; outline: 0; show-decoration-selected: 1;
}}
QTreeWidget#sidebarTree::item {{
    height: 32px; border-radius: 7px; margin: 1px 10px; padding-left: 2px;
    color: {TEXT_SECONDARY};
}}
QTreeWidget#sidebarTree::item:hover {{ background: {BG_HOVER}; }}
QTreeWidget#sidebarTree::item:selected {{
    background: {BG_SELECTED}; color: {ACCENT};
}}
QTreeWidget#sidebarTree::branch {{ background: transparent; }}

/* 按钮 */
QPushButton {{
    padding: 7px 16px; border-radius: 8px;
    border: 1px solid {BORDER_STRONG}; background: {BG_CONTENT};
    color: {TEXT_PRIMARY};
}}
QPushButton:hover {{ background: {BG_HOVER}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: {TEXT_MUTED}; background: {BG_SIDEBAR}; border-color: {BORDER}; }}
QPushButton:default {{
    background: {ACCENT}; color: #FFFFFF; border: 1px solid {ACCENT};
}}
QPushButton:default:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}

QPushButton#composeButton {{
    background: {ACCENT}; color: #FFFFFF; border: none; border-radius: 9px;
    padding: 10px 16px; font-weight: 600; text-align: left;
}}
QPushButton#composeButton:hover {{ background: {ACCENT_HOVER}; }}

QPushButton#flatButton {{
    border: none; background: transparent; padding: 5px 10px;
    border-radius: 7px; color: {TEXT_SECONDARY};
}}
QPushButton#flatButton:hover {{ background: {BG_HOVER}; }}
QPushButton#flatButton:pressed {{ background: {BORDER}; }}

/* 输入 */
QLineEdit, QTextEdit, QPlainTextEdit {{
    border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 10px;
    background: {BG_INPUT}; selection-background-color: {ACCENT_SOFT};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit#searchBox {{
    border: none; background: {BG_SIDEBAR}; border-radius: 8px; padding: 6px 10px;
}}
QLineEdit#searchBox:focus {{ background: {BG_CONTENT}; border: 1px solid {ACCENT}; }}

/* 撰写窗口：无边框字段行 */
QLineEdit#fieldEdit {{
    border: none; border-bottom: 1px solid transparent; border-radius: 0;
    padding: 9px 2px; background: transparent;
}}
QLineEdit#fieldEdit:focus {{ border-bottom: 1px solid {ACCENT}; }}
QPlainTextEdit#bodyEdit {{
    border: none; border-radius: 0; padding: 14px 22px;
    background: transparent; font-size: 14px;
}}
QComboBox#fieldCombo {{
    border: none; border-radius: 0; padding: 8px 4px; background: transparent;
}}
QComboBox#fieldCombo::drop-down {{ border: none; width: 20px; }}
QListWidget#accountList {{
    border: 1px solid {BORDER}; border-radius: 8px; background: #FBFCFD; outline: 0;
}}
QListWidget#accountList::item {{ padding: 8px 10px; border-radius: 6px; margin: 2px 4px; }}
QListWidget#accountList::item:selected {{ background: {BG_SELECTED}; color: {ACCENT}; }}
QComboBox {{ border: 1px solid {BORDER}; border-radius: 8px; padding: 5px 10px; background: #fff; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QSpinBox {{ border: 1px solid {BORDER}; border-radius: 8px; padding: 5px 8px; background: #fff; }}

/* 列表 */
QTableView {{
    border: none; background: {BG_CONTENT}; outline: 0;
    selection-background-color: transparent; gridline-color: transparent;
}}
QTableView::item {{ border: none; }}
QHeaderView {{ background: {BG_CONTENT}; }}
QHeaderView::section {{
    background: {BG_CONTENT}; border: none; border-bottom: 1px solid {BORDER};
    padding: 0px; color: {TEXT_MUTED}; font-size: 12px;
}}

/* 阅读器 */
QTextBrowser {{ border: none; background: {BG_CONTENT}; }}

/* 滚动条 */
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{
    background: #CBD1D8; border-radius: 5px; min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background: #AEB6BF; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #CBD1D8; border-radius: 5px; min-width: 32px; }}

QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}

/* 状态栏 */
QStatusBar {{
    background: {BG_CONTENT}; border-top: 1px solid {BORDER};
    color: {TEXT_MUTED}; font-size: 12px;
}}
QStatusBar::item {{ border: none; }}

/* 分组与表单 */
QGroupBox {{
    border: 1px solid {BORDER}; border-radius: 10px; margin-top: 14px;
    padding: 14px 12px 10px 12px; background: {BG_CONTENT};
}}
QGroupBox::title {{
    subcontrol-origin: margin; left: 12px; padding: 0 5px;
    color: {TEXT_SECONDARY}; font-weight: 600;
}}
QLabel[role="muted"] {{ color: {TEXT_SECONDARY}; }}
QLabel[role="error"] {{ color: {DANGER}; }}
QLabel[role="banner"] {{
    color: {WARNING}; background: #FEF7E6; border: 1px solid #F5E2B8;
    border-radius: 8px; padding: 8px 12px;
}}

QToolTip {{
    background: #2B2F35; color: #FFFFFF; border: none;
    padding: 5px 8px; border-radius: 6px;
}}
"""
