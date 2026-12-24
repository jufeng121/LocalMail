"""MIME 构造与解析辅助。"""

from __future__ import annotations

import mimetypes
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, formataddr

from ..providers.base import Draft, OutgoingAttachment


def _as_attachment(path: str) -> OutgoingAttachment:
    ctype, _ = mimetypes.guess_type(path)
    with open(path, "rb") as fh:
        data = fh.read()
    import os

    return OutgoingAttachment(
        filename=os.path.basename(path),
        data=data,
        content_type=ctype or "application/octet-stream",
    )


def build_rfc822(draft: Draft, account) -> bytes:
    """把 Draft 序列化为可直接投递的 RFC 822 字节。"""
    msg = EmailMessage()
    msg["From"] = formataddr((account.short_title, account.email))
    msg["To"] = ", ".join(draft.to)
    if draft.cc:
        msg["Cc"] = ", ".join(draft.cc)
    msg["Subject"] = draft.subject or "(无主题)"
    msg["Date"] = formatdate(localtime=True)
    domain = account.email.split("@")[-1] or "localhost"
    msg["Message-ID"] = make_msgid(domain=domain)
    if draft.in_reply_to:
        msg["In-Reply-To"] = draft.in_reply_to
    if draft.references:
        msg["References"] = draft.references

    if draft.body_html:
        msg.set_content(draft.body_text or _strip_html(draft.body_html))
        msg.add_alternative(draft.body_html, subtype="html")
    else:
        msg.set_content(draft.body_text or "")

    for att in draft.attachments:
        maintype, _, subtype = att.content_type.partition("/")
        msg.add_attachment(
            att.data,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=att.filename,
        )
    return msg.as_bytes()


def _strip_html(html: str) -> str:
    import re

    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.S | re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return text.strip()


def attachment_total_mb(draft: Draft) -> float:
    return sum(len(a.data) for a in draft.attachments) / (1024 * 1024)
