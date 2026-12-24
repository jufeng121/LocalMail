"""账户数据模型与状态枚举。"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum

from ..providers.presets import get_preset


class AccountState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    NEEDS_REAUTH = "needs_reauth"
    ERROR = "error"

    @property
    def label(self) -> str:
        return {
            "disconnected": "未连接",
            "connecting": "连接中",
            "connected": "在线",
            "reconnecting": "重连中",
            "needs_reauth": "需重新授权",
            "error": "异常",
        }[self.value]

    @property
    def color(self) -> str:
        return {
            "disconnected": "#9aa0a6",
            "connecting": "#f9ab00",
            "connected": "#1e8e3e",
            "reconnecting": "#f9ab00",
            "needs_reauth": "#d93025",
            "error": "#d93025",
        }[self.value]


@dataclass
class Account:
    platform: str
    email: str
    display_name: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    enabled: bool = True
    created_at: int = field(default_factory=lambda: int(time.time()))
    # OAuth 专用：Azure 应用（客户端）ID
    oauth_client_id: str = ""
    # 账户级线路："" 跟随全局代理；"direct" 强制直连；其他为代理地址
    proxy: str = ""

    def __post_init__(self) -> None:
        get_preset(self.platform)  # 提前校验平台合法性

    @property
    def preset(self):
        return get_preset(self.platform)

    @property
    def title(self) -> str:
        return self.display_name or self.email

    @property
    def short_title(self) -> str:
        if self.display_name:
            return self.display_name
        return self.email.split("@")[0]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "platform": self.platform,
            "email": self.email,
            "display_name": self.display_name,
            "enabled": self.enabled,
            "created_at": self.created_at,
            "oauth_client_id": self.oauth_client_id,
            "proxy": self.proxy,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Account":
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
