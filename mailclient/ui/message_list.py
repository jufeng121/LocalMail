"""邮件列表：自绘行委托（头像 + 发件人 + 主题 + 摘要）。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
)

from ..storage.repository import MessageRow
from .theme import (
    BG_CONTENT,
    BG_HOVER,
    BG_SELECTED,
    BORDER,
    I_ATTACH,
    I_STAR_FILL,
    ICON_FONT,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    UI_FONT,
    UNREAD_BAR,
    avatar_pixmap,
)

ROW_HEIGHT = 76
AVATAR_SIZE = 34


@dataclass
class Entry:
    account_id: str
    account_title: str
    row: MessageRow
    folder_display: str = ""
    # 已发送/草稿等文件夹里，列表应展示收件人而不是发件人
    show_recipient: bool = False

    @property
    def key(self) -> tuple[str, str, int]:
        return (self.account_id, self.row.folder, self.row.uid)

    @property
    def display_name(self) -> str:
        if self.show_recipient:
            return self.row.display_to or "(无收件人)"
        return self.row.display_from

    @property
    def avatar_text(self) -> str:
        return self.display_name or "?"


def format_date(ts: int) -> str:
    if not ts:
        return ""
    now = time.localtime()
    t = time.localtime(ts)
    if (t.tm_year, t.tm_yday) == (now.tm_year, now.tm_yday):
        return time.strftime("%H:%M", t)
    if t.tm_year == now.tm_year:
        return time.strftime("%m月%d日", t)
    return time.strftime("%Y/%m/%d", t)


class MessageTableModel(QAbstractTableModel):
    """单列模型：排版全部交给委托，模型只提供数据。"""

    show_account_label = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entries: list[Entry] = []

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._entries)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 1

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        entry = self._entries[index.row()]
        if role == Qt.UserRole:
            return entry
        if role == Qt.DisplayRole:
            return entry.row.subject
        if role == Qt.ToolTipRole:
            return f"{entry.display_name}\n{entry.row.subject}\n{entry.row.snippet}"
        if role == Qt.AccessibleTextRole:
            return f"{entry.display_name} {entry.row.subject}"
        return None

    def set_entries(self, entries: list[Entry]) -> None:
        self.beginResetModel()
        self._entries = entries
        self.endResetModel()

    def append_entries(self, entries: list[Entry]) -> None:
        if not entries:
            return
        start = len(self._entries)
        self.beginInsertRows(QModelIndex(), start, start + len(entries) - 1)
        self._entries.extend(entries)
        self.endInsertRows()

    def entry_at(self, row: int) -> Entry | None:
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def entries(self) -> list[Entry]:
        return list(self._entries)

    def update_entry(self, account_id: str, folder: str, uid: int, **changes) -> None:
        for i, entry in enumerate(self._entries):
            r = entry.row
            if entry.account_id == account_id and r.folder == folder and r.uid == uid:
                for key, value in changes.items():
                    setattr(r, key, value)
                idx = self.index(i, 0)
                self.dataChanged.emit(idx, idx)
                return

    def remove_entry(self, account_id: str, folder: str, uid: int) -> None:
        for i, entry in enumerate(self._entries):
            r = entry.row
            if entry.account_id == account_id and r.folder == folder and r.uid == uid:
                self.beginRemoveRows(QModelIndex(), i, i)
                self._entries.pop(i)
                self.endRemoveRows()
                return


class MessageDelegate(QStyledItemDelegate):
    show_account_label = False

    def __init__(self, parent=None):
        super().__init__(parent)
        self._font_from = QFont(UI_FONT)
        self._font_from.setPointSize(10)
        self._font_from_bold = QFont(self._font_from)
        self._font_from_bold.setBold(True)
        self._font_subject = QFont(UI_FONT)
        self._font_subject.setPointSize(10)
        self._font_snippet = QFont(UI_FONT)
        self._font_snippet.setPointSize(9)
        self._font_meta = QFont(UI_FONT)
        self._font_meta.setPointSize(9)
        self._font_icon = QFont(ICON_FONT)
        self._font_icon.setPointSize(9)

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:
        return QSize(0, ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        entry: Entry | None = index.data(Qt.UserRole)
        if entry is None:
            return
        row = entry.row
        rect = option.rect

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        if selected:
            painter.fillRect(rect, QColor(BG_SELECTED))
        elif hovered:
            painter.fillRect(rect, QColor(BG_HOVER))
        else:
            painter.fillRect(rect, QColor(BG_CONTENT))

        if not row.seen:
            painter.setBrush(QColor("#1D53CC" if selected else UNREAD_BAR))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(
                QRectF(rect.left() + 1, rect.top() + 16, 3, rect.height() - 32), 1.5, 1.5
            )

        avatar = avatar_pixmap(entry.avatar_text, AVATAR_SIZE)
        avatar_y = rect.top() + (rect.height() - AVATAR_SIZE) // 2
        painter.drawPixmap(rect.left() + 15, avatar_y, avatar)

        text_left = rect.left() + 15 + AVATAR_SIZE + 12
        text_right = rect.right() - 14
        width = max(40, text_right - text_left)
        top = rect.top() + 12

        time_text = format_date(row.date)
        painter.setFont(self._font_meta)
        meta_fm = QFontMetrics(self._font_meta)
        time_w = meta_fm.horizontalAdvance(time_text) + 10

        painter.setFont(self._font_from_bold if not row.seen else self._font_from)
        painter.setPen(QColor(TEXT_PRIMARY if not row.seen else TEXT_SECONDARY))
        from_fm = QFontMetrics(painter.font())
        painter.drawText(
            QRectF(text_left, top, width - time_w, 18),
            Qt.AlignLeft | Qt.AlignVCenter,
            from_fm.elidedText(entry.display_name, Qt.ElideRight, int(width - time_w)),
        )

        painter.setFont(self._font_meta)
        painter.setPen(QColor(TEXT_MUTED))
        painter.drawText(
            QRectF(text_left, top, width, 18),
            Qt.AlignRight | Qt.AlignVCenter,
            time_text,
        )

        painter.setFont(self._font_subject)
        painter.setPen(QColor(TEXT_PRIMARY if not row.seen else TEXT_SECONDARY))
        subj_fm = QFontMetrics(self._font_subject)
        painter.drawText(
            QRectF(text_left, rect.top() + 32, width, 17),
            Qt.AlignLeft | Qt.AlignVCenter,
            subj_fm.elidedText(row.subject or "(无主题)", Qt.ElideRight, int(width)),
        )

        third_y = rect.top() + 50
        right_edge = text_right
        painter.setFont(self._font_icon)

        if row.flagged:
            star_w = QFontMetrics(self._font_icon).horizontalAdvance(I_STAR_FILL) + 4
            painter.setPen(QColor("#E8A33D"))
            painter.drawText(
                QRectF(right_edge - star_w, third_y, star_w, 15),
                Qt.AlignRight | Qt.AlignVCenter,
                I_STAR_FILL,
            )
            right_edge -= star_w + 8

        if row.has_attachment:
            att_w = QFontMetrics(self._font_icon).horizontalAdvance(I_ATTACH) + 4
            painter.setPen(QColor(TEXT_MUTED))
            painter.drawText(
                QRectF(right_edge - att_w, third_y, att_w, 15),
                Qt.AlignRight | Qt.AlignVCenter,
                I_ATTACH,
            )
            right_edge -= att_w + 8

        mark_w = int(text_right - right_edge)

        bits: list[str] = []
        if self.show_account_label:
            bits.append(entry.account_title)
        if row.snippet:
            bits.append(row.snippet)
        snippet = "  ·  ".join(bits)

        if snippet:
            painter.setFont(self._font_snippet)
            painter.setPen(QColor(TEXT_MUTED))
            snip_fm = QFontMetrics(self._font_snippet)
            avail = int(max(40, width - mark_w))
            painter.drawText(
                QRectF(text_left, third_y, avail, 15),
                Qt.AlignLeft | Qt.AlignVCenter,
                snip_fm.elidedText(snippet, Qt.ElideRight, avail),
            )

        painter.setPen(QColor(BORDER))
        painter.drawLine(rect.left() + 15, rect.bottom(), rect.right() - 14, rect.bottom())

        painter.restore()


class MessageTableView(QTableView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMouseTracking(True)
        self.setFrameShape(QTableView.NoFrame)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.horizontalHeader().setVisible(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setItemDelegate(MessageDelegate(self))
