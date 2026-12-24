"""协议层抽象：所有平台差异通过 Capabilities 暴露，UI 按能力降级。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

# ---------------------------------------------------------------- 异常体系


class MailError(Exception):
    """所有协议层异常的基类。"""


class AuthFailedError(MailError):
    """凭据无效或已失效 —— 不可重试，必须重新授权。"""


class NetworkError(MailError):
    """网络不可达、超时、连接被重置 —— 可重试。"""


class ProtocolError(MailError):
    """服务器返回非预期响应 —— 重连一次后可重试。"""


class RateLimitError(MailError):
    """服务器限流 / 繁忙 —— 长退避后重试。"""


class AttachmentTooLargeError(MailError):
    """附件超出该平台上限。"""


# ---------------------------------------------------------------- 数据结构


@dataclass(frozen=True)
class Capabilities:
    needs_id_command: bool
    supports_idle: bool
    supports_threading: bool
    server_side_sent_copy: bool
    max_attachment_mb: int
    delete_semantics: Literal["move_to_trash", "remove_label"]
    credential_label: str


@dataclass
class Folder:
    name: str
    display_name: str
    special_use: str | None = None
    uidvalidity: int = 0
    message_count: int = 0

    @property
    def key(self) -> str:
        return self.name


@dataclass
class Header:
    uid: int
    message_id: str = ""
    subject: str = ""
    from_name: str = ""
    from_addr: str = ""
    to_addrs: str = ""
    cc_addrs: str = ""
    date: int = 0
    seen: bool = False
    flagged: bool = False
    has_attachment: bool = False
    size: int = 0
    snippet: str = ""

    @property
    def display_from(self) -> str:
        return self.from_name or self.from_addr


@dataclass
class Attachment:
    filename: str
    content_type: str
    size: int
    data: bytes = b""


@dataclass
class Message:
    header: Header
    body_text: str = ""
    body_html: str = ""
    attachments: list[Attachment] = field(default_factory=list)


@dataclass
class OutgoingAttachment:
    filename: str
    data: bytes
    content_type: str = "application/octet-stream"


@dataclass
class Draft:
    to: list[str] = field(default_factory=list)
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    subject: str = ""
    body_text: str = ""
    body_html: str = ""
    attachments: list[OutgoingAttachment] = field(default_factory=list)
    in_reply_to: str = ""
    references: str = ""


# ---------------------------------------------------------------- 接口


class MailProvider(ABC):
    """一个实例对应一个账户的一条连接。非线程安全，只在所属工作线程内使用。"""

    def __init__(self, account, password: str = "", token_provider=None, proxy: str = ""):
        self.account = account
        self.preset = account.preset
        self.password = password
        self.token_provider = token_provider  # 可调用对象，返回 access token（OAuth）
        self.proxy = proxy
        self.capabilities = Capabilities(
            needs_id_command=self.preset.needs_id_command,
            supports_idle=False,
            supports_threading=False,
            server_side_sent_copy=self.preset.server_side_sent_copy,
            max_attachment_mb=self.preset.max_attachment_mb,
            delete_semantics=self.preset.delete_semantics,
            credential_label=self.preset.credential_label,
        )

    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def disconnect(self) -> None: ...

    @abstractmethod
    def list_folders(self) -> list[Folder]: ...

    @abstractmethod
    def fetch_headers(self, folder: str, since_uid: int, limit: int = 200) -> list[Header]: ...

    @abstractmethod
    def fetch_message(self, folder: str, uid: int) -> Message: ...

    @abstractmethod
    def set_seen(self, folder: str, uids: list[int], seen: bool) -> None: ...

    @abstractmethod
    def set_flagged(self, folder: str, uids: list[int], flagged: bool) -> None: ...

    @abstractmethod
    def delete(self, folder: str, uids: list[int]) -> None: ...

    @abstractmethod
    def move(self, folder: str, uids: list[int], target: str) -> None: ...

    @abstractmethod
    def send(self, draft: Draft) -> bytes:
        """发送邮件，返回已发送邮件的原始 RFC822 字节。"""

    @abstractmethod
    def append_sent(self, raw: bytes) -> None: ...

    def keepalive(self) -> bool:
        """心跳。返回 False 表示连接已不可用，需要重连。"""
        return False

    def folder_state(self, folder: str) -> tuple[int, int, int]:
        """返回 (uidvalidity, uidnext, exists)。不支持时返回全 0。"""
        return 0, 0, 0

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *exc_info):
        try:
            self.disconnect()
        except Exception:
            pass
        return False
