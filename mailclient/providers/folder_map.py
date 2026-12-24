"""IMAP 文件夹名解析与特殊文件夹映射。

要点：
1. IMAP 使用 modified UTF-7（RFC 3501 §5.1.3）编码非 ASCII 文件夹名，
   QQ/163 的中文文件夹名必须以原始编码发送 SELECT，展示时才解码。
2. 优先使用 RFC 6154 SPECIAL-USE 标记，缺失时退回名称表匹配。
"""

from __future__ import annotations

import base64
import re

_LIST_RE = re.compile(r'^\((?P<flags>[^)]*)\)\s+(?:"(?P<delim>[^"]*)"|NIL)\s+(?P<name>.+)$')

SPECIAL_USES = ("\\Sent", "\\Trash", "\\Drafts", "\\Junk", "\\Archive", "\\All", "\\Flagged")

# 服务器未提供 SPECIAL-USE 时的名称兜底（同时匹配原始名与解码名）
FALLBACK_NAMES: dict[str, tuple[str, ...]] = {
    "\\Sent": ("Sent", "Sent Items", "Sent Messages", "已发送", "已发送邮件"),
    "\\Trash": ("Trash", "Deleted Items", "Deleted Messages", "已删除", "已删除邮件", "垃圾箱"),
    "\\Drafts": ("Drafts", "Draft", "草稿箱", "草稿"),
    "\\Junk": ("Junk", "Spam", "Junk E-mail", "Junk Email", "垃圾邮件", "广告邮件"),
    "\\Archive": ("Archive", "Archives", "归档"),
    "\\All": ("All Mail", "所有邮件"),
}


def decode_imap_utf7(value: str | bytes) -> str:
    """把 modified UTF-7 解码为 Unicode；已是 ASCII 或非该编码时原样返回。"""
    if isinstance(value, bytes):
        try:
            s = value.decode("ascii")
        except UnicodeDecodeError:
            return value.decode("utf-8", "replace")
    else:
        s = value

    if "&" not in s:
        return s

    out: list[str] = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch != "&":
            out.append(ch)
            i += 1
            continue
        j = s.find("-", i)
        if j == -1:
            out.append(s[i:])
            break
        chunk = s[i + 1 : j]
        if not chunk:
            out.append("&")
        else:
            padded = chunk.replace(",", "/")
            padded += "=" * (-len(padded) % 4)
            try:
                out.append(base64.b64decode(padded).decode("utf-16-be"))
            except Exception:
                out.append(s[i : j + 1])
        i = j + 1
    return "".join(out)


def encode_imap_utf7(text: str) -> str:
    """把 Unicode 编码为 modified UTF-7，用于 SELECT 中文文件夹。"""
    buf: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if not pending:
            return
        raw = "".join(pending).encode("utf-16-be")
        b64 = base64.b64encode(raw).decode("ascii").rstrip("=").replace("/", ",")
        buf.append("&" + b64 + "-")
        pending.clear()

    for ch in text:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            buf.append("&-" if ch == "&" else ch)
        else:
            pending.append(ch)
    flush()
    return "".join(buf)


def _clean_name(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    return raw.replace('\\"', '"').replace("\\\\", "\\")


def parse_list_response(lines: list[bytes]) -> list[dict]:
    """解析 imaplib LIST 原始响应行。"""
    entries: list[dict] = []
    for line in lines:
        if not line:
            continue
        text = line.decode("utf-8", "replace") if isinstance(line, bytes) else line
        m = _LIST_RE.match(text.strip())
        if not m:
            continue
        flags_raw = m.group("flags") or ""
        name_raw = _clean_name(m.group("name"))
        flags = {f for f in flags_raw.split() if f}
        entries.append(
            {
                "name": name_raw,
                "display_name": decode_imap_utf7(name_raw),
                "flags": flags,
                "special_use": next((s for s in SPECIAL_USES if s in flags), None),
            }
        )
    return entries


def build_folder_map(entries: list[dict]) -> dict[str, str]:
    """返回 {特殊用途: 文件夹原始名}。"""
    mapping: dict[str, str] = {}

    for entry in entries:
        su = entry.get("special_use")
        if su and su not in mapping:
            mapping[su] = entry["name"]

    for su, candidates in FALLBACK_NAMES.items():
        if su in mapping:
            continue
        lowered = {c.lower() for c in candidates}
        for entry in entries:
            raw = entry["name"].lower()
            disp = entry["display_name"].lower()
            tail = raw.split("/")[-1]
            if raw in lowered or disp in lowered or tail in lowered:
                mapping[su] = entry["name"]
                break

    return mapping


def find_sent_folder(folder_map: dict[str, str], available: list[str]) -> str | None:
    """定位「已发送」文件夹，用于 APPEND 副本。"""
    if "\\Sent" in folder_map:
        return folder_map["\\Sent"]
    for cand in FALLBACK_NAMES["\\Sent"]:
        for name in available:
            if name.lower().endswith(cand.lower()):
                return name
    return None


def find_trash_folder(folder_map: dict[str, str], available: list[str]) -> str | None:
    if "\\Trash" in folder_map:
        return folder_map["\\Trash"]
    for cand in FALLBACK_NAMES["\\Trash"]:
        for name in available:
            if name.lower().endswith(cand.lower()):
                return name
    return None
