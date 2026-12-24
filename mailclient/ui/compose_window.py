"""撰写窗口：无边框字段行 + 独立正文区。"""

from __future__ import annotations

import mimetypes
import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..providers.base import Draft, OutgoingAttachment
from .theme import (
    ACCENT,
    BORDER,
    DANGER,
    I_ATTACH,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    glyph_icon,
)


def _divider() -> QFrame:
    line = QFrame()
    line.setFixedHeight(1)
    line.setStyleSheet(f"background:{BORDER};")
    return line


class ComposeWindow(QDialog):
    def __init__(self, accounts, current_account=None, parent=None,
                 reply_to=None, forward_of=None):
        super().__init__(parent)
        self.accounts = accounts
        self._attachments: list[OutgoingAttachment] = []
        self._dirty = False

        self.setWindowTitle("写邮件")
        self.resize(780, 640)
        self.setMinimumSize(620, 480)

        # ---------------- 顶栏
        top = QWidget()
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(22, 14, 18, 12)
        top_layout.setSpacing(8)

        self.top_title = QLabel("写邮件")
        self.top_title.setStyleSheet(f"font-size:15px; font-weight:600; color:{TEXT_PRIMARY};")
        top_layout.addWidget(self.top_title)
        top_layout.addStretch(1)

        cancel_btn = QPushButton("取消")
        cancel_btn.setAutoDefault(False)
        cancel_btn.clicked.connect(self.reject)
        self.send_btn = QPushButton("发送")
        self.send_btn.setDefault(True)
        self.send_btn.setAutoDefault(True)
        self.send_btn.clicked.connect(self._on_send)
        top_layout.addWidget(cancel_btn)
        top_layout.addWidget(self.send_btn)

        # ---------------- 字段区
        fields = QWidget()
        fields_layout = QVBoxLayout(fields)
        fields_layout.setContentsMargins(22, 2, 22, 2)
        fields_layout.setSpacing(0)

        self.account_box = QComboBox()
        self.account_box.setObjectName("fieldCombo")
        for acc in accounts:
            self.account_box.addItem(f"{acc.title}  <{acc.email}>", acc.id)
        if current_account:
            idx = self.account_box.findData(current_account.id)
            if idx >= 0:
                self.account_box.setCurrentIndex(idx)

        self.to_edit = QLineEdit()
        self.to_edit.setPlaceholderText("收件人，多个地址用逗号分隔")
        self.cc_edit = QLineEdit()
        self.cc_edit.setPlaceholderText("抄送（可选）")
        self.subject_edit = QLineEdit()
        self.subject_edit.setPlaceholderText("主题")

        for edit in (self.to_edit, self.cc_edit, self.subject_edit):
            edit.setObjectName("fieldEdit")

        for label_text, widget in (
            ("发件人", self.account_box),
            ("收件人", self.to_edit),
            ("抄送", self.cc_edit),
            ("主题", self.subject_edit),
        ):
            row = QHBoxLayout()
            row.setSpacing(10)
            label = QLabel(label_text)
            label.setFixedWidth(50)
            label.setStyleSheet(f"color:{TEXT_MUTED}; font-size:12px;")
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            row.addWidget(label)
            row.addWidget(widget, 1)
            fields_layout.addLayout(row)
            fields_layout.addWidget(_divider())

        # ---------------- 正文
        self.body_edit = QPlainTextEdit()
        self.body_edit.setObjectName("bodyEdit")
        self.body_edit.setPlaceholderText("正文…")

        # ---------------- 底栏
        bottom = QWidget()
        bottom_layout = QHBoxLayout(bottom)
        bottom_layout.setContentsMargins(22, 10, 18, 12)
        bottom_layout.setSpacing(8)

        attach_btn = QPushButton("添加附件")
        attach_btn.setIcon(glyph_icon(I_ATTACH, TEXT_SECONDARY, 16))
        attach_btn.setIconSize(QSize(16, 16))
        attach_btn.clicked.connect(self._add_attachments)

        clear_btn = QPushButton("清空附件")
        clear_btn.setObjectName("flatButton")
        clear_btn.clicked.connect(self._clear_attachments)

        self.attach_label = QLabel("")
        self.attach_label.setStyleSheet(f"color:{TEXT_MUTED}; font-size:12px;")
        self.attach_label.setWordWrap(True)

        self.hint = QLabel("")
        self.hint.setStyleSheet(f"color:{DANGER}; font-size:12px;")
        self.hint.setWordWrap(True)

        bottom_layout.addWidget(attach_btn)
        bottom_layout.addWidget(clear_btn)
        bottom_layout.addWidget(self.attach_label, 1)

        hint_row = QWidget()
        hint_layout = QHBoxLayout(hint_row)
        hint_layout.setContentsMargins(22, 0, 22, 6)
        hint_layout.addWidget(self.hint)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(top)
        root.addWidget(_divider())
        root.addWidget(fields)
        root.addWidget(self.body_edit, 1)
        root.addWidget(hint_row)
        root.addWidget(_divider())
        root.addWidget(bottom)

        if reply_to is not None:
            self._prefill_reply(reply_to)
        elif forward_of is not None:
            self._prefill_forward(forward_of)

        self.to_edit.textChanged.connect(self._mark_dirty)
        self.subject_edit.textChanged.connect(self._mark_dirty)
        self.body_edit.textChanged.connect(self._mark_dirty)

    # -------------------------------------------------- 预填

    def _prefill_reply(self, entry) -> None:
        row = entry.row
        self.to_edit.setText(row.from_addr)
        subject = row.subject
        if not subject.lower().startswith("re:"):
            subject = "Re: " + subject
        self.subject_edit.setText(subject)
        self.body_edit.setPlainText(
            f"\n\n\n----- 原邮件 -----\n发件人：{row.display_from}\n主题：{row.subject}\n"
        )
        self.top_title.setText("回复")
        self.setWindowTitle("回复邮件")
        self.body_edit.setFocus()

    def _prefill_forward(self, entry) -> None:
        row = entry.row
        subject = row.subject
        if not subject.lower().startswith("fwd:"):
            subject = "Fwd: " + subject
        self.subject_edit.setText(subject)
        self.body_edit.setPlainText(
            f"\n\n\n----- 转发邮件 -----\n发件人：{row.display_from}\n主题：{row.subject}\n"
        )
        self.top_title.setText("转发")
        self.setWindowTitle("转发邮件")
        self.to_edit.setFocus()

    # -------------------------------------------------- 附件

    def _add_attachments(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "选择附件")
        cap = self.selected_preset().max_attachment_mb
        for path in paths:
            try:
                size_mb = os.path.getsize(path) / (1024 * 1024)
            except OSError:
                continue
            current = sum(len(a.data) for a in self._attachments) / (1024 * 1024)
            if current + size_mb > cap:
                QMessageBox.warning(
                    self, "附件超出上限",
                    f"{self.selected_preset().label} 单封邮件附件上限为 {cap} MB，"
                    f"当前已选 {current:.1f} MB，无法再加入 {os.path.basename(path)}"
                    f"（{size_mb:.1f} MB）。",
                )
                continue
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError as exc:
                QMessageBox.critical(self, "读取失败", str(exc))
                continue
            ctype, _ = mimetypes.guess_type(path)
            self._attachments.append(
                OutgoingAttachment(
                    filename=os.path.basename(path),
                    data=data,
                    content_type=ctype or "application/octet-stream",
                )
            )
        self._refresh_attach_label()
        self._mark_dirty()

    def _clear_attachments(self) -> None:
        self._attachments.clear()
        self._refresh_attach_label()
        self._mark_dirty()

    def _refresh_attach_label(self) -> None:
        if not self._attachments:
            self.attach_label.setText("")
            return
        total = sum(len(a.data) for a in self._attachments) / (1024 * 1024)
        names = "、".join(a.filename for a in self._attachments)
        self.attach_label.setText(f"{len(self._attachments)} 个附件 · {total:.1f} MB　{names}")

    # -------------------------------------------------- 取值

    def selected_preset(self):
        return self.selected_account().preset

    def selected_account(self):
        account_id = self.account_box.currentData()
        return next((a for a in self.accounts if a.id == account_id), self.accounts[0])

    def _mark_dirty(self) -> None:
        self._dirty = True

    def _parse_addrs(self, text: str) -> list[str]:
        return [item.strip() for item in text.replace(";", ",").split(",") if item.strip()]

    # -------------------------------------------------- 发送

    def _on_send(self) -> None:
        to = self._parse_addrs(self.to_edit.text())
        if not to:
            self.hint.setText("请至少填写一个收件人。")
            self.to_edit.setFocus()
            return
        for addr in to + self._parse_addrs(self.cc_edit.text()):
            if "@" not in addr:
                self.hint.setText(f"收件人地址格式不正确：{addr}")
                return
        cap = self.selected_preset().max_attachment_mb
        total = sum(len(a.data) for a in self._attachments) / (1024 * 1024)
        if total > cap:
            self.hint.setText(f"附件总大小 {total:.1f} MB 超过该平台上限 {cap} MB。")
            return
        self.hint.setText("")
        self._dirty = False
        self.accept()

    def build_draft(self) -> Draft:
        return Draft(
            to=self._parse_addrs(self.to_edit.text()),
            cc=self._parse_addrs(self.cc_edit.text()),
            subject=self.subject_edit.text().strip(),
            body_text=self.body_edit.toPlainText(),
            attachments=list(self._attachments),
        )

    def closeEvent(self, event) -> None:
        if self._dirty:
            answer = QMessageBox.question(
                self, "放弃这封邮件？",
                "邮件尚未发送，关闭后内容会丢失。",
                QMessageBox.Discard | QMessageBox.Cancel,
                QMessageBox.Cancel,
            )
            if answer != QMessageBox.Discard:
                event.ignore()
                return
        super().closeEvent(event)
