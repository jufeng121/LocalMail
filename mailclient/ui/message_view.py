"""邮件阅读器：顶部动作条 + 发件人卡片 + 正文 + 附件。"""

from __future__ import annotations

import base64
import os
import re
from urllib.parse import unquote_to_bytes

from PySide6.QtCore import Qt, QObject, QTimer, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QTextDocument
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkProxy,
    QNetworkReply,
    QNetworkRequest,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..providers.base import Attachment, Message
from ..security.proxy import parse_proxy
from .message_list import Entry, format_date
from .theme import (
    ACCENT,
    BORDER,
    I_DELETE,
    I_FORWARD,
    I_MAIL,
    I_MARK_UNREAD,
    I_REPLY,
    I_STAR,
    I_STAR_FILL,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    WARNING,
    avatar_pixmap,
    glyph_icon,
    icon_font,
    ICON_FONT,
)

_IMG_TAG = re.compile(r"<img\b[^>]*>", re.I)
_REMOTE_SRC = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["'](https?://[^"']+)""", re.I)
_DATA_IMG = re.compile(r"^data:image/([a-zA-Z0-9.+-]+)(;base64)?,(.*)$", re.S)

# 阻止远程图片时的占位：保留在原位置，避免正文排版塌陷
_IMG_PLACEHOLDER = "<span style='color:#9AA3AD;'>[图片]</span>"

# 必须剔除的标签：
# <link rel=stylesheet> 会让 QTextDocument 在主线程同步拉取外部 CSS，
# 遇到 //fonts.googleapis.com 这类协议相对地址会阻塞约 20 秒，整个界面假死。
# <script>/<iframe> 既无意义又可能触发外部请求。
_STRIP_TAGS = (
    re.compile(r"<script\b[^>]*>.*?</script>", re.S | re.I),
    re.compile(r"<iframe\b[^>]*>.*?</iframe>", re.S | re.I),
    re.compile(r"<link\b[^>]*>", re.I),
)


def sanitize_html(html: str) -> str:
    for pattern in _STRIP_TAGS:
        html = pattern.sub("", html)
    return html


def extract_remote_image_urls(html: str) -> list[str]:
    """正文里所有 http(s) 图片地址（去重保序）。"""
    seen: list[str] = []
    for url in _REMOTE_SRC.findall(html or ""):
        if url not in seen:
            seen.append(url)
    return seen


def image_from_data_uri(raw: str) -> QImage | None:
    """把 data:image/...;base64,xxx 直接还原成图片（无需联网）。"""
    match = _DATA_IMG.match((raw or "").strip())
    if not match:
        return None
    try:
        payload = match.group(3)
        data = base64.b64decode(payload) if match.group(2) else unquote_to_bytes(payload)
        image = QImage.fromData(data)
        return None if image.isNull() else image
    except Exception:
        return None


def _qt_proxy(text: str) -> QNetworkProxy:
    try:
        cfg = parse_proxy(text)
    except ValueError:
        return QNetworkProxy(QNetworkProxy.NoProxy)
    if cfg is None:
        return QNetworkProxy(QNetworkProxy.NoProxy)
    kind = QNetworkProxy.Socks5Proxy if cfg.is_socks else QNetworkProxy.HttpProxy
    proxy = QNetworkProxy(kind, cfg.host, cfg.port, cfg.username, cfg.password)
    return proxy


class _ImageLoader(QObject):
    """异步下载远程图片。

    QTextBrowser 默认的 loadResource 会**同步**拉网络资源（实测能把界面卡死 20 秒），
    所以图片一律交给这里异步取，取到后再让正文重渲染一次。
    """

    ready = Signal(str)

    MAX_PENDING = 8
    MAX_BYTES = 8 * 1024 * 1024
    CACHE_LIMIT = 120
    TIMEOUT_MS = 8000

    def __init__(self, parent=None):
        super().__init__(parent)
        self._nam = QNetworkAccessManager(self)
        self._cache: dict[str, QImage] = {}
        self._pending: dict[str, QNetworkReply] = {}
        self._failed: set[str] = set()
        self._proxy_text = "\x00"  # 强制首次 set_proxy 生效

    def set_proxy(self, text: str) -> None:
        text = (text or "").strip()
        if text == self._proxy_text:
            return
        self._proxy_text = text
        self._nam.setProxy(_qt_proxy(text))
        self._failed.clear()

    def cached(self, url: str) -> QImage | None:
        return self._cache.get(url)

    def request(self, url: str) -> None:
        if url in self._cache or url in self._failed or url in self._pending:
            return
        if len(self._pending) >= self.MAX_PENDING:
            return
        request = QNetworkRequest(QUrl(url))
        request.setHeader(
            QNetworkRequest.UserAgentHeader,
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LocalMail/1.0",
        )
        request.setAttribute(
            QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.NoLessSafeRedirectPolicy
        )
        try:
            request.setTransferTimeout(self.TIMEOUT_MS)
        except AttributeError:  # pragma: no cover - 老版本 Qt
            pass
        reply = self._nam.get(request)
        self._pending[url] = reply
        reply.finished.connect(lambda u=url: self._on_finished(u))

    def _on_finished(self, url: str) -> None:
        reply = self._pending.pop(url, None)
        if reply is None:
            return
        try:
            if reply.error() == QNetworkReply.NoError:
                data = bytes(reply.readAll().data())
                if 0 < len(data) <= self.MAX_BYTES:
                    image = QImage.fromData(data)
                    if not image.isNull():
                        self._cache[url] = image
                        while len(self._cache) > self.CACHE_LIMIT:
                            self._cache.pop(next(iter(self._cache)))
                        self.ready.emit(url)
                        return
            self._failed.add(url)
        finally:
            reply.deleteLater()


class _BodyView(QTextBrowser):
    """只从缓存/内嵌 data URI 取图，永远不在这里发起同步网络请求。"""

    def __init__(self, loader: _ImageLoader, parent=None):
        super().__init__(parent)
        self._loader = loader
        self.allow_remote = False

    def loadResource(self, resource_type, url):  # noqa: N802 (Qt 命名)
        if resource_type == QTextDocument.ImageResource:
            raw = url.toString()
            image = self._loader.cached(raw)
            if image is not None:
                return image
            if raw.startswith("data:image/"):
                return image_from_data_uri(raw) or QImage()
            if raw.startswith(("http://", "https://")):
                if self.allow_remote:
                    self._loader.request(raw)
                return QImage()
        return super().loadResource(resource_type, url)

_BASE_CSS = (
    "<style>"
    # 行高必须用像素：无单位倍数会把 <img> 所在行也乘上去（120px 图变 198px，图下大片空白）
    "body,p,div,span,td,li{color:#16181A;font-size:14px;line-height:23px;}"
    "h1,h2,h3,h4,h5,h6{color:#16181A;font-weight:600;}"
    "a{color:#2762E9;}"
    "blockquote{border-left:3px solid #E7EAEE;margin-left:0;padding-left:12px;color:#5C6570;}"
    "</style>"
)

_ATTACH_QSS = """
QPushButton {
    border: 1px solid #E7EAEE; border-radius: 8px; padding: 7px 12px;
    background: #FBFCFD; text-align: left; color: #16181A;
}
QPushButton:hover { background: #F1F3F5; border-color: #D9DDE3; }
"""


class MessageView(QWidget):
    reply_requested = Signal()
    forward_requested = Signal()
    delete_requested = Signal()
    flag_requested = Signal()
    unread_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._message: Message | None = None
        self._entry: Entry | None = None
        self._body_html = ""
        self._body_text = ""
        self._remote_urls: list[str] = []
        self._allow_images = False
        self._allowed_keys: set[tuple] = set()
        self._auto_remote = False
        self._proxy_resolver = lambda _account_id: ""
        self._loader = _ImageLoader(self)
        self._loader.ready.connect(self._on_image_ready)
        self._repaint = QTimer(self)
        self._repaint.setSingleShot(True)
        self._repaint.timeout.connect(self._render_body)
        self.setStyleSheet(f"MessageView {{ background: #FFFFFF; }}")

        # ---------------- 动作条
        self.action_bar = QWidget()
        action_layout = QHBoxLayout(self.action_bar)
        action_layout.setContentsMargins(14, 9, 16, 9)
        action_layout.setSpacing(4)

        self.btn_reply = self._icon_button(I_REPLY, "回复 (R)")
        self.btn_reply.clicked.connect(self.reply_requested.emit)
        self.btn_forward = self._icon_button(I_FORWARD, "转发")
        self.btn_forward.clicked.connect(self.forward_requested.emit)
        self.btn_flag = self._icon_button(I_STAR, "加星标")
        self.btn_flag.clicked.connect(self.flag_requested.emit)
        self.btn_unread = self._icon_button(I_MARK_UNREAD, "标为未读")
        self.btn_unread.clicked.connect(self.unread_requested.emit)
        self.btn_delete = self._icon_button(I_DELETE, "删除 (Delete)")
        self.btn_delete.clicked.connect(self.delete_requested.emit)

        action_layout.addWidget(self.btn_reply)
        action_layout.addWidget(self.btn_forward)
        action_layout.addSpacing(14)
        action_layout.addWidget(self.btn_flag)
        action_layout.addWidget(self.btn_unread)
        action_layout.addStretch(1)
        action_layout.addWidget(self.btn_delete)

        action_line = QFrame()
        action_line.setFrameShape(QFrame.HLine)
        action_line.setStyleSheet(f"color: {BORDER}; background: {BORDER}; max-height:1px;")

        # ---------------- 头部
        self.header = QWidget()
        header_layout = QVBoxLayout(self.header)
        header_layout.setContentsMargins(26, 18, 26, 12)
        header_layout.setSpacing(14)

        self.subject_label = QLabel("")
        self.subject_label.setStyleSheet(
            f"font-size:18px; font-weight:600; color:{TEXT_PRIMARY};"
        )
        self.subject_label.setWordWrap(True)

        sender_row = QHBoxLayout()
        sender_row.setSpacing(10)
        self.avatar_label = QLabel()
        self.avatar_label.setFixedSize(36, 36)
        sender_row.addWidget(self.avatar_label, 0, Qt.AlignTop)

        sender_text = QVBoxLayout()
        sender_text.setSpacing(2)
        self.sender_label = QLabel("")
        self.sender_label.setStyleSheet(f"font-size:13px; color:{TEXT_PRIMARY};")
        self.meta_label = QLabel("")
        self.meta_label.setStyleSheet(f"font-size:12px; color:{TEXT_MUTED};")
        sender_text.addWidget(self.sender_label)
        sender_text.addWidget(self.meta_label)
        sender_row.addLayout(sender_text, 1)
        sender_row_wrap = QWidget()
        sender_row_wrap.setLayout(sender_row)

        self.image_bar = QWidget()
        self.image_bar.setObjectName("imageBar")
        self.image_bar.setStyleSheet(
            "QWidget#imageBar{background:#FEF7E6;border:1px solid #F5E2B8;border-radius:8px;}"
        )
        bar_layout = QHBoxLayout(self.image_bar)
        bar_layout.setContentsMargins(12, 7, 10, 7)
        bar_layout.setSpacing(10)
        self.image_text = QLabel("")
        self.image_text.setWordWrap(True)
        self.image_text.setStyleSheet(f"color:{WARNING}; font-size:12px;")
        self.show_images_btn = QPushButton("显示图片")
        self.show_images_btn.setCursor(Qt.PointingHandCursor)
        self.show_images_btn.setFixedHeight(26)
        self.show_images_btn.setAutoDefault(False)
        self.show_images_btn.setStyleSheet(
            "QPushButton{border:1px solid #F5E2B8;border-radius:6px;background:#FFFFFF;"
            f"color:{WARNING};padding:2px 10px;font-size:12px;}}"
            "QPushButton:hover{background:#FEF7E6;}"
        )
        self.show_images_btn.clicked.connect(self._allow_images_for_current)
        bar_layout.addWidget(self.image_text, 1)
        bar_layout.addWidget(self.show_images_btn)
        self.image_bar.setVisible(False)

        header_layout.addWidget(self.subject_label)
        header_layout.addWidget(sender_row_wrap)
        header_layout.addWidget(self.image_bar)

        # ---------------- 正文
        self.body = _BodyView(self._loader)
        self.body.setOpenExternalLinks(False)
        self.body.setOpenLinks(False)
        self.body.anchorClicked.connect(self._on_anchor)
        self.body.setStyleSheet("QTextBrowser{border:none;background:#FFFFFF;padding:4px 26px 20px 26px;}")

        # ---------------- 附件
        self.attachments_bar = QWidget()
        self.attachments_layout = QHBoxLayout(self.attachments_bar)
        self.attachments_layout.setContentsMargins(26, 0, 26, 18)
        self.attachments_layout.setSpacing(8)
        self.attachments_bar.setVisible(False)

        # ---------------- 占位
        self.placeholder = QWidget()
        placeholder_layout = QVBoxLayout(self.placeholder)
        placeholder_layout.setAlignment(Qt.AlignCenter)
        placeholder_layout.setSpacing(12)
        self.placeholder_icon = QLabel()
        self.placeholder_icon.setAlignment(Qt.AlignCenter)
        self.placeholder_icon.setPixmap(
            glyph_icon(I_MAIL, "#D7DCE2", 52).pixmap(52, 52)
        )
        self.placeholder_text = QLabel("选择一封邮件开始阅读")
        self.placeholder_text.setAlignment(Qt.AlignCenter)
        self.placeholder_text.setStyleSheet(f"color:{TEXT_MUTED}; font-size:14px;")
        placeholder_layout.addWidget(self.placeholder_icon, 0, Qt.AlignHCenter)
        placeholder_layout.addWidget(self.placeholder_text, 0, Qt.AlignHCenter)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.action_bar)
        layout.addWidget(action_line)
        layout.addWidget(self.header)
        layout.addWidget(self.body, 1)
        layout.addWidget(self.attachments_bar)
        layout.addWidget(self.placeholder, 1)

        self._set_content_visible(False)

    def _icon_button(self, char: str, tip: str) -> QPushButton:
        button = QPushButton(char)
        button.setObjectName("flatButton")
        button.setFont(icon_font(12))
        button.setToolTip(tip)
        button.setCursor(Qt.PointingHandCursor)
        button.setFixedSize(36, 32)
        return button

    def _set_content_visible(self, visible: bool) -> None:
        self.action_bar.setVisible(visible)
        self.header.setVisible(visible)
        self.body.setVisible(visible)
        if not visible:
            self.attachments_bar.setVisible(False)

    # -------------------------------------------------- 展示

    def clear(self) -> None:
        self._message = None
        self._entry = None
        self._body_html = ""
        self._body_text = ""
        self._remote_urls = []
        self._allow_images = False
        self.image_bar.setVisible(False)
        self._set_content_visible(False)
        for btn in (self.btn_reply, self.btn_forward, self.btn_flag,
                    self.btn_unread, self.btn_delete):
            btn.setEnabled(False)
        self.placeholder_text.setText("选择一封邮件开始阅读")
        self.placeholder.setVisible(True)

    def show_loading(self) -> None:
        self._set_content_visible(False)
        self.placeholder_text.setText("正在加载正文…")
        self.placeholder.setVisible(True)

    def show_error(self, text: str) -> None:
        self._set_content_visible(False)
        self.placeholder_text.setText(text)
        self.placeholder.setVisible(True)

    def show_message(self, entry: Entry, message: Message) -> None:
        self._entry = entry
        self._message = message
        row = entry.row

        self.subject_label.setText(row.subject)
        self.sender_label.setText(row.display_from)
        meta_parts = []
        if row.from_addr and row.from_addr != row.display_from:
            meta_parts.append(row.from_addr)
        meta_parts.append(format_date(row.date))
        meta_parts.append(entry.account_title)
        self.meta_label.setText("  ·  ".join(meta_parts))
        self.avatar_label.setPixmap(avatar_pixmap(row.display_from, 36))

        for btn in (self.btn_reply, self.btn_forward, self.btn_flag,
                    self.btn_unread, self.btn_delete):
            btn.setEnabled(True)
        self.btn_flag.setText(I_STAR_FILL if row.flagged else I_STAR)

        html = message.body_html or ""
        try:
            proxy_text = self._proxy_resolver(entry.account_id)
        except Exception:
            proxy_text = ""
        self._loader.set_proxy(proxy_text)

        self._body_html = sanitize_html(html)
        self._body_text = message.body_text or ""
        self._remote_urls = extract_remote_image_urls(self._body_html)
        self._allow_images = self._auto_remote or entry.key in self._allowed_keys
        self._render_body()

        self.placeholder.setVisible(False)
        self._set_content_visible(True)
        self._render_attachments(message.attachments)

    # -------------------------------------------------- 正文渲染

    def set_proxy_resolver(self, resolver) -> None:
        """注入 account_id -> 代理串 的解析函数（图片下载要走该账户的线路）。"""
        self._proxy_resolver = resolver

    def set_auto_remote_images(self, enabled: bool) -> None:
        self._auto_remote = bool(enabled)

    def _render_body(self) -> None:
        if not self._body_html:
            self.body.setPlainText(self._body_text or "（无正文）")
            self.image_bar.setVisible(False)
            return
        html = self._body_html
        if self._remote_urls and not self._allow_images:
            html = _IMG_TAG.sub(_IMG_PLACEHOLDER, html)
        self.body.allow_remote = self._allow_images
        scroll = self.body.verticalScrollBar().value()
        self.body.setHtml(_BASE_CSS + html)
        self.body.verticalScrollBar().setValue(scroll)
        self._update_image_bar()

    def _update_image_bar(self) -> None:
        total = len(self._remote_urls)
        if total == 0:
            self.image_bar.setVisible(False)
            return
        if not self._allow_images:
            count = len(_IMG_TAG.findall(self._body_html)) or total
            self.image_text.setText(
                f"为保护隐私，已阻止 {count} 张远程图片（加载后发件人可知你已读）。"
            )
            self.show_images_btn.setText("显示图片")
            self.show_images_btn.setVisible(True)
            self.image_bar.setVisible(True)
            return
        pending = sum(1 for url in self._remote_urls if self._loader.cached(url) is None)
        if pending:
            self.image_text.setText(f"正在加载 {pending} 张图片…")
            self.show_images_btn.setVisible(False)
            self.image_bar.setVisible(True)
        else:
            self.image_bar.setVisible(False)

    def _allow_images_for_current(self) -> None:
        if self._entry is None:
            return
        self._allowed_keys.add(self._entry.key)
        self._allow_images = True
        self._render_body()

    def _on_image_ready(self, url: str) -> None:
        if url in self._remote_urls and self._allow_images:
            self._repaint.start(0)

    def _render_attachments(self, attachments: list[Attachment]) -> None:
        while self.attachments_layout.count():
            item = self.attachments_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not attachments:
            self.attachments_bar.setVisible(False)
            return

        for att in attachments:
            size_text = (
                f"{att.size / 1024 / 1024:.1f} MB" if att.size >= 1024 * 1024
                else f"{max(1, att.size // 1024)} KB"
            )
            button = QPushButton(f"{att.filename}    {size_text}")
            button.setStyleSheet(_ATTACH_QSS)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda _=False, a=att: self._save_attachment(a))
            self.attachments_layout.addWidget(button)

        self.attachments_layout.addStretch(1)
        self.attachments_bar.setVisible(True)

    # -------------------------------------------------- 交互

    def _save_attachment(self, att: Attachment) -> None:
        if not att.data:
            QMessageBox.warning(
                self, "无法保存",
                "该附件体积过大或未被缓存，请重新打开这封邮件后再试。",
            )
            return
        safe_name = re.sub(r'[\\/:*?"<>|]', "_", att.filename) or "attachment"
        target, _ = QFileDialog.getSaveFileName(self, "保存附件", safe_name)
        if not target:
            return
        try:
            with open(target, "wb") as fh:
                fh.write(att.data)
            answer = QMessageBox.question(
                self, "保存成功",
                f"已保存到：\n{target}\n\n是否打开所在文件夹？",
                QMessageBox.Yes | QMessageBox.No,
            )
            if answer == QMessageBox.Yes:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(target)))
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))

    def _on_anchor(self, url: QUrl) -> None:
        scheme = url.scheme().lower()
        if scheme in {"http", "https", "mailto"}:
            answer = QMessageBox.question(
                self, "打开外部链接",
                f"即将用系统默认程序打开：\n{url.toString()}\n\n确认继续？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer == QMessageBox.Yes:
                QDesktopServices.openUrl(url)
