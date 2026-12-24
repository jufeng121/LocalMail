"""各平台服务器端点与能力预设表。

所有平台差异集中在此文件，其他模块不得出现 ``if platform == 'gmail'`` 式判断。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

AuthKind = Literal["password", "app_password", "oauth"]
SmtpMode = Literal["ssl", "starttls"]
DeleteSemantics = Literal["move_to_trash", "remove_label"]


@dataclass(frozen=True)
class ServerPreset:
    platform: str
    label: str
    imap_host: str
    imap_port: int
    smtp_host: str
    smtp_port: int
    smtp_mode: SmtpMode
    auth_kind: AuthKind
    needs_id_command: bool
    delete_semantics: DeleteSemantics
    server_side_sent_copy: bool
    max_attachment_mb: int
    credential_label: str
    help_text: str

    @property
    def needs_oauth(self) -> bool:
        return self.auth_kind == "oauth"


PRESETS: dict[str, ServerPreset] = {
    "qq": ServerPreset(
        platform="qq",
        label="QQ 邮箱",
        imap_host="imap.qq.com",
        imap_port=993,
        smtp_host="smtp.qq.com",
        smtp_port=465,
        smtp_mode="ssl",
        auth_kind="password",
        needs_id_command=True,
        delete_semantics="move_to_trash",
        server_side_sent_copy=False,
        max_attachment_mb=50,
        credential_label="授权码",
        help_text=(
            "登录网页版 QQ 邮箱 → 设置 → 账户 → 开启「IMAP/SMTP 服务」→ "
            "按提示发送短信 → 获得 16 位授权码。此处填授权码，不是 QQ 密码。"
        ),
    ),
    "163": ServerPreset(
        platform="163",
        label="网易 163 邮箱",
        imap_host="imap.163.com",
        imap_port=993,
        smtp_host="smtp.163.com",
        smtp_port=465,
        smtp_mode="ssl",
        auth_kind="password",
        needs_id_command=True,
        delete_semantics="move_to_trash",
        server_side_sent_copy=False,
        max_attachment_mb=50,
        credential_label="授权码",
        help_text=(
            "登录网页版 163 邮箱 → 设置 → POP3/SMTP/IMAP → 开启「IMAP/SMTP 服务」→ "
            "手机短信验证 → 获得授权码。此处填授权码，不是登录密码。"
        ),
    ),
    "gmail": ServerPreset(
        platform="gmail",
        label="Gmail",
        imap_host="imap.gmail.com",
        imap_port=993,
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_mode="starttls",
        auth_kind="app_password",
        needs_id_command=False,
        delete_semantics="remove_label",
        server_side_sent_copy=True,
        max_attachment_mb=25,
        credential_label="应用专用密码",
        help_text=(
            "先在 Google 账户开启「两步验证」，再进入「应用专用密码」生成 16 位密码。"
            "填这 16 位（可含空格）。\n"
            "注意：中国大陆网络无法直连 imap.gmail.com，本账户的「线路」需走代理"
            "（留空=跟随默认线路，不会直连）。"
        ),
    ),
    "outlook": ServerPreset(
        platform="outlook",
        label="Outlook",
        imap_host="outlook.office365.com",
        imap_port=993,
        smtp_host="smtp.office365.com",
        smtp_port=587,
        smtp_mode="starttls",
        auth_kind="oauth",
        needs_id_command=False,
        delete_semantics="move_to_trash",
        server_side_sent_copy=True,
        max_attachment_mb=20,
        credential_label="OAuth 授权",
        help_text=(
            "微软已关闭个人账户的 IMAP 基本认证，必须使用 OAuth。\n"
            "需要在 Azure 门户免费注册一个应用（支持「个人 Microsoft 账户」），"
            "把应用 ID 填入下方，然后点击「开始授权」按提示在浏览器完成登录。"
        ),
    ),
}

PLATFORM_ORDER = ["qq", "163", "gmail", "outlook"]


def get_preset(platform: str) -> ServerPreset:
    try:
        return PRESETS[platform]
    except KeyError:
        raise ValueError(f"未知平台: {platform}") from None
