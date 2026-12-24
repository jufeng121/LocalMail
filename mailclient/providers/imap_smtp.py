"""通用 IMAP/SMTP 实现，覆盖 QQ / 163 / Gmail。

平台差异全部来自 presets，本模块只处理协议共性 + 三处已知坑：
1. QQ/163 必须在登录后发送 RFC 2971 ID 命令；
2. 中文文件夹名需以 modified UTF-7 原始形式传给 SELECT；
3. Gmail 的「删除」必须 COPY 到 [Gmail]/Trash 后再 EXPUNGE。
"""

from __future__ import annotations

import email
import imaplib
import re
import smtplib
import ssl
import time
from email import policy
from email.header import decode_header
from email.utils import parsedate_to_datetime

from ..core.retry import classify
from ..security.proxy import ProxyConfig, open_socket, parse_proxy
from .base import (
    Attachment,
    AuthFailedError,
    Draft,
    Folder,
    Header,
    MailProvider,
    Message,
    NetworkError,
    ProtocolError,
)
from .folder_map import build_folder_map, find_sent_folder, find_trash_folder, parse_list_response

imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))

_HEADER_FIELDS = "FROM TO CC SUBJECT DATE MESSAGE-ID"
# FETCH 响应中的数据项顺序由服务器决定（Gmail 把 RFC822.SIZE 放在 FLAGS 之前，
# QQ 则相反），因此只锁定记录起点与 literal 长度，其余字段单独抽取。
_RECORD_RE = re.compile(rb"(\d+) \(UID (\d+).*?\{(\d+)\}(?:\r\n)?", re.S)
_FLAGS_RE = re.compile(rb"FLAGS \(([^)]*)\)")
_SIZE_RE = re.compile(rb"RFC822\.SIZE (\d+)")
_FLAG_RE = re.compile(rb"FLAGS \(([^)]*)\)")


# ---------------------------------------------------------------- 代理感知连接


def _make_imap_ssl_class(proxy: ProxyConfig | None):
    class _Conn(imaplib.IMAP4_SSL):
        def _create_socket(self, timeout):
            if proxy is None:
                return super()._create_socket(timeout)
            sock = open_socket(self.host, self.port, timeout, proxy)
            return self.ssl_context.wrap_socket(sock, server_hostname=self.host)

    return _Conn


def _make_smtp_class(proxy: ProxyConfig | None, use_ssl: bool):
    base = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP

    class _Conn(base):
        def _get_socket(self, host, port, timeout):
            if proxy is None:
                return super()._get_socket(host, port, timeout)
            sock = open_socket(host, port, timeout, proxy)
            if use_ssl:
                return self.context.wrap_socket(sock, server_hostname=host)
            return sock

    return _Conn


# ---------------------------------------------------------------- 工具函数


def _q(name: str) -> str:
    """给邮箱名加引号并转义（imaplib 不会自动处理空格与引号）。"""
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    try:
        parts = decode_header(value)
    except Exception:
        return value
    out: list[str] = []
    for chunk, charset in parts:
        if isinstance(chunk, bytes):
            for cs in (charset, "utf-8", "gb18030", "latin-1"):
                if not cs:
                    continue
                try:
                    out.append(chunk.decode(cs))
                    break
                except (UnicodeDecodeError, LookupError):
                    continue
            else:
                out.append(chunk.decode("utf-8", "replace"))
        else:
            out.append(chunk)
    return "".join(out).strip()


def _flatten(data) -> bytes:
    buf: list[bytes] = []
    for item in data or []:
        if isinstance(item, tuple):
            buf.append(item[0])
            if len(item) > 1 and isinstance(item[1], bytes):
                buf.append(item[1])
        elif isinstance(item, bytes):
            buf.append(item)
    return b"".join(buf)


def _parse_records(blob: bytes) -> list[dict]:
    """从扁平化的 FETCH 响应中切出 {uid, flags, size, header_bytes}。"""
    records: list[dict] = []
    pos = 0
    while True:
        m = _RECORD_RE.search(blob, pos)
        if not m:
            break
        head = blob[m.start():m.end()]
        uid = int(m.group(2))

        flags: list[str] = []
        flags_match = _FLAGS_RE.search(head)
        if flags_match:
            flags = flags_match.group(1).decode("ascii", "replace").split()

        size = 0
        size_match = _SIZE_RE.search(head)
        if size_match:
            size = int(size_match.group(1))

        length = int(m.group(3))
        start = m.end()
        header_bytes = blob[start : start + length]
        records.append({"uid": uid, "flags": flags, "size": size, "header": header_bytes})
        pos = start + length
    return records


def _to_timestamp(date_str: str | None) -> int:
    if not date_str:
        return 0
    try:
        dt = parsedate_to_datetime(date_str)
        if dt is None:
            return 0
        return int(dt.timestamp())
    except Exception:
        return 0


def _header_from_bytes(raw: bytes, uid: int, flags: list[str], size: int) -> Header:
    msg = email.parser.BytesHeaderParser(policy=policy.default).parsebytes(raw)
    to_addrs = _decode_mime_header(msg.get("To"))
    cc_addrs = _decode_mime_header(msg.get("Cc"))
    return Header(
        uid=uid,
        message_id=(msg.get("Message-ID") or "").strip(),
        subject=_decode_mime_header(msg.get("Subject")) or "(无主题)",
        from_name=_decode_mime_header(msg.get("From")),
        from_addr=_extract_addr(msg.get("From")),
        to_addrs=to_addrs,
        cc_addrs=cc_addrs,
        date=_to_timestamp(msg.get("Date")),
        seen="\\Seen" in flags,
        flagged="\\Flagged" in flags,
        size=size,
    )


def _extract_addr(value: str | None) -> str:
    if not value:
        return ""
    from email.utils import parseaddr

    return parseaddr(value)[1] or value.strip()


# ---------------------------------------------------------------- Provider


class ImapSmtpProvider(MailProvider):
    def __init__(self, account, password: str = "", token_provider=None, proxy: str = ""):
        super().__init__(account, password, token_provider, proxy)
        self._conn: imaplib.IMAP4_SSL | None = None
        self._folder_map: dict[str, str] = {}
        self._folders: list[str] = []
        self._sent_folder: str | None = None
        self._trash_folder: str | None = None
        self._proxy = parse_proxy(proxy)

    # ------------------------------------------------------------ 连接

    def connect(self) -> None:
        self.disconnect()
        cls = _make_imap_ssl_class(self._proxy)
        try:
            conn = cls(self.preset.imap_host, self.preset.imap_port, timeout=30)
        except Exception as exc:
            raise classify(exc) from exc

        try:
            self._authenticate(conn)
            if self.preset.needs_id_command:
                self._send_id(conn)
            conn.state = "AUTH"
        except imaplib.IMAP4.error as exc:
            try:
                conn.logout()
            except Exception:
                pass
            raise AuthFailedError(self._auth_message(str(exc))) from exc
        except Exception as exc:
            try:
                conn.shutdown()
            except Exception:
                pass
            raise classify(exc) from exc

        self._conn = conn
        self._refresh_folders()

    def _auth_message(self, raw: str) -> str:
        platform = self.preset.platform
        if platform in {"qq", "163"}:
            return (
                f"{self.preset.label} 登录被拒绝：{raw}\n"
                f"请确认使用的是「{self.preset.credential_label}」而非登录密码，"
                "并已在网页版开启 IMAP/SMTP 服务。"
            )
        if platform == "gmail":
            return (
                f"Gmail 登录被拒绝：{raw}\n"
                "请确认使用 16 位应用专用密码（需先开启两步验证）；"
                "若网络不通请先配置代理。"
            )
        return f"{self.preset.label} 登录被拒绝：{raw}"

    @staticmethod
    def _send_id(conn: imaplib.IMAP4) -> None:
        """RFC 2971 客户端标识。QQ/163 缺少此步会返回 Unsafe Login。"""
        try:
            conn._simple_command(
                "ID", '("name" "LocalMail" "version" "1.0" "vendor" "local")'
            )
            conn._untagged_response("OK", [None], "ID")
        except Exception:
            pass

    def _authenticate(self, conn: imaplib.IMAP4) -> None:
        if self.preset.needs_oauth:
            if not self.token_provider:
                raise AuthFailedError("OAuth 账户缺少 token 提供者")
            token = self.token_provider()
            payload = f"user={self.account.email}\x01auth=Bearer {token}\x01\x01".encode()
            typ, data = conn.authenticate("XOAUTH2", lambda _challenge: payload)
            if typ != "OK":
                raise AuthFailedError(f"XOAUTH2 认证失败: {data!r}")
        else:
            password = (self.password or "").replace(" ", "")
            typ, data = conn.login(self.account.email, password)
            if typ != "OK":
                raise AuthFailedError(f"登录失败: {data!r}")

    def disconnect(self) -> None:
        conn, self._conn = self._conn, None
        if conn is None:
            return
        try:
            conn.logout()
        except Exception:
            try:
                conn.shutdown()
            except Exception:
                pass

    def keepalive(self) -> bool:
        if self._conn is None:
            return False
        try:
            typ, _ = self._conn.noop()
            return typ == "OK"
        except Exception:
            return False

    def _require(self) -> imaplib.IMAP4_SSL:
        if self._conn is None:
            raise ProtocolError("连接已断开")
        return self._conn

    def _select(self, folder: str, readonly: bool = False) -> int:
        conn = self._require()
        typ, data = conn.select(_q(folder), readonly=readonly)
        if typ != "OK":
            raise ProtocolError(f"无法打开文件夹 {folder}: {data!r}")
        typ, next_data = conn.response("UIDNEXT")
        if typ == "UIDNEXT" and next_data and next_data[0]:
            return int(next_data[0])
        return 0

    # ------------------------------------------------------------ 文件夹

    def _refresh_folders(self) -> None:
        conn = self._require()
        typ, data = conn.list()
        if typ != "OK":
            raise ProtocolError(f"LIST 失败: {data!r}")
        entries = parse_list_response([d for d in data if isinstance(d, bytes)])
        self._folder_map = build_folder_map(entries)
        self._folders = [e["name"] for e in entries]
        self._sent_folder = find_sent_folder(self._folder_map, self._folders)
        self._trash_folder = find_trash_folder(self._folder_map, self._folders)

    def list_folders(self) -> list[Folder]:
        conn = self._require()
        typ, data = conn.list()
        if typ != "OK":
            raise ProtocolError(f"LIST 失败: {data!r}")
        entries = parse_list_response([d for d in data if isinstance(d, bytes)])
        self._folder_map = build_folder_map(entries)
        self._folders = [e["name"] for e in entries]
        self._sent_folder = find_sent_folder(self._folder_map, self._folders)
        self._trash_folder = find_trash_folder(self._folder_map, self._folders)
        _reverse = {v: k for k, v in self._folder_map.items()}

        folders = [
            Folder(
                name=e["name"],
                display_name=e["display_name"] or e["name"],
                # 服务器未给 SPECIAL-USE 时，用名称兜底表反查（QQ/163 属于这类）
                special_use=e["special_use"] or _reverse.get(e["name"]),
            )
            for e in entries
        ]
        for f in folders:
            try:
                typ, d = conn.status(_q(f.name), "(UIDVALIDITY MESSAGES)")
                if typ == "OK" and d and d[0]:
                    text = d[0].decode("ascii", "replace")
                    uv = re.search(r"UIDVALIDITY (\d+)", text)
                    mc = re.search(r"MESSAGES (\d+)", text)
                    if uv:
                        f.uidvalidity = int(uv.group(1))
                    if mc:
                        f.message_count = int(mc.group(1))
            except Exception:
                pass
        return folders

    # ------------------------------------------------------------ 收取

    def folder_state(self, folder: str) -> tuple[int, int, int]:
        conn = self._require()
        typ, data = conn.select(_q(folder), readonly=True)
        if typ != "OK":
            raise ProtocolError(f"无法打开文件夹 {folder}: {data!r}")

        def _resp(key: str) -> int:
            typ_, values = conn.response(key)
            if typ_ == key and values and values[0]:
                try:
                    return int(values[0])
                except (TypeError, ValueError):
                    return 0
            return 0

        return _resp("UIDVALIDITY"), _resp("UIDNEXT"), _resp("EXISTS")

    def list_uids(self, folder: str) -> list[int]:
        conn = self._require()
        self._select(folder)
        typ, data = conn.uid("SEARCH", None, "ALL")
        if typ != "OK" or not data or not data[0]:
            return []
        try:
            return [int(x) for x in data[0].split()]
        except ValueError:
            return []

    def fetch_headers(self, folder: str, since_uid: int, limit: int = 200) -> list[Header]:
        conn = self._require()
        next_uid = self._select(folder)
        lower = since_uid + 1
        upper = next_uid - 1
        if upper <= 0:
            typ, exists = conn.search(None, "ALL")
            if typ != "OK" or not exists or not exists[0]:
                return []
            uids = [int(x) for x in exists[0].split()]
            upper = max(uids) if uids else lower - 1
        if upper < lower:
            return []

        start = lower
        end = min(upper, lower + max(1, limit) - 1)
        typ, data = conn.uid(
            "FETCH",
            f"{start}:{end}",
            f"(UID FLAGS RFC822.SIZE BODY.PEEK[HEADER.FIELDS ({_HEADER_FIELDS})])",
        )
        if typ != "OK":
            raise ProtocolError(f"FETCH 失败: {data!r}")

        headers: list[Header] = []
        for rec in _parse_records(_flatten(data)):
            headers.append(_header_from_bytes(rec["header"], rec["uid"], rec["flags"], rec["size"]))
        headers.sort(key=lambda h: h.uid)
        return headers

    def fetch_message(self, folder: str, uid: int) -> Message:
        conn = self._require()
        self._select(folder)
        typ, data = conn.uid("FETCH", str(uid), "(UID FLAGS RFC822.SIZE BODY.PEEK[])")
        if typ != "OK":
            raise ProtocolError(f"无法读取邮件 {uid}: {data!r}")

        raw = b""
        flags: list[str] = []
        for item in data:
            if isinstance(item, tuple):
                raw = item[1]
                m = _FLAG_RE.search(item[0])
                if m:
                    flags = m.group(1).decode("ascii", "replace").split()
                break
        if not raw:
            raise ProtocolError(f"邮件 {uid} 内容为空")

        msg = email.message_from_bytes(raw, policy=policy.default)
        header = _header_from_bytes(
            b"\r\n".join(
                f"{k}: {v}".encode("utf-8", "replace")
                for k, v in msg.items()
                if k.lower() in {"from", "to", "cc", "subject", "date", "message-id"}
            ),
            uid,
            flags,
            len(raw),
        )
        header.has_attachment = msg.is_multipart() and any(
            part.get_content_disposition() == "attachment" for part in msg.walk()
        )
        header.snippet = self._build_snippet(msg)

        body_text = ""
        body_html = ""
        attachments: list[Attachment] = []

        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            disposition = part.get_content_disposition()
            filename = part.get_filename()
            if disposition == "attachment" or (filename and not part.get_content_type().startswith("text/")):
                payload = part.get_payload(decode=True) or b""
                attachments.append(
                    Attachment(
                        filename=_decode_mime_header(filename) or "attachment",
                        content_type=part.get_content_type(),
                        size=len(payload),
                        data=payload,
                    )
                )
                continue
            if part.get_content_type() == "text/plain" and not body_text:
                body_text = self._part_text(part)
            elif part.get_content_type() == "text/html" and not body_html:
                body_html = self._part_text(part)

        if not body_text and body_html:
            body_text = re.sub(r"<[^>]+>", "", body_html)

        return Message(header=header, body_text=body_text, body_html=body_html, attachments=attachments)

    @staticmethod
    def _part_text(part) -> str:
        try:
            return part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            charset = part.get_content_charset()
            for cs in (charset, "utf-8", "gb18030", "latin-1"):
                if not cs:
                    continue
                try:
                    return payload.decode(cs)
                except (UnicodeDecodeError, LookupError):
                    continue
            return payload.decode("utf-8", "replace")

    @staticmethod
    def _build_snippet(msg) -> str:
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    text = part.get_content()
                except Exception:
                    continue
                return re.sub(r"\s+", " ", text).strip()[:120]
        return ""

    # ------------------------------------------------------------ 标记

    def set_seen(self, folder: str, uids: list[int], seen: bool) -> None:
        self._store_flags(folder, uids, "\\Seen", seen)

    def set_flagged(self, folder: str, uids: list[int], flagged: bool) -> None:
        self._store_flags(folder, uids, "\\Flagged", flagged)

    def _store_flags(self, folder: str, uids: list[int], flag: str, value: bool) -> None:
        if not uids:
            return
        conn = self._require()
        self._select(folder)
        op = "+FLAGS" if value else "-FLAGS"
        conn.uid("STORE", ",".join(str(u) for u in uids), op, f"({flag})")

    def delete(self, folder: str, uids: list[int]) -> None:
        if not uids:
            return
        conn = self._require()
        self._select(folder)
        seq = ",".join(str(u) for u in uids)
        if self._trash_folder and self._trash_folder != folder:
            conn.uid("COPY", seq, _q(self._trash_folder))
        conn.uid("STORE", seq, "+FLAGS", "(\\Deleted)")
        conn.expunge()

    def move(self, folder: str, uids: list[int], target: str) -> None:
        if not uids:
            return
        conn = self._require()
        self._select(folder)
        seq = ",".join(str(u) for u in uids)
        typ, data = conn.uid("COPY", seq, _q(target))
        if typ != "OK":
            raise ProtocolError(f"移动失败: {data!r}")
        conn.uid("STORE", seq, "+FLAGS", "(\\Deleted)")
        conn.expunge()

    # ------------------------------------------------------------ 发送

    def send(self, draft: Draft) -> bytes:
        from ..sync.parser import build_rfc822

        raw = build_rfc822(draft, self.account)
        use_ssl = self.preset.smtp_mode == "ssl"
        cls = _make_smtp_class(self._proxy, use_ssl)
        try:
            smtp = cls(self.preset.smtp_host, self.preset.smtp_port, timeout=60)
        except Exception as exc:
            raise classify(exc) from exc

        try:
            if not use_ssl:
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()

            if self.preset.needs_oauth:
                if not self.token_provider:
                    raise AuthFailedError("OAuth 账户缺少 token 提供者")
                token = self.token_provider()
                payload = f"user={self.account.email}\x01auth=Bearer {token}\x01\x01"
                smtp.auth(
                    "XOAUTH2",
                    lambda challenge=None: payload,
                )
            else:
                password = (self.password or "").replace(" ", "")
                smtp.login(self.account.email, password)

            smtp.sendmail(
                self.account.email,
                draft.to + draft.cc + draft.bcc,
                raw,
            )
        except smtplib.SMTPAuthenticationError as exc:
            raise AuthFailedError(f"SMTP 认证失败：{exc}") from exc
        except smtplib.SMTPServerDisconnected as exc:
            raise NetworkError(
                f"SMTP 连接被服务器或代理中断（{exc}）。\n"
                f"如果 IMAP 能正常收信、只有发送失败，通常是代理节点屏蔽了 "
                f"{self.preset.smtp_host} 的 {self.preset.smtp_port} 端口，"
                "请换一个代理节点后重试，或改用其他邮箱发送。"
            ) from exc
        except Exception as exc:
            raise classify(exc) from exc
        finally:
            try:
                smtp.quit()
            except Exception:
                try:
                    smtp.close()
                except Exception:
                    pass

        if not self.preset.server_side_sent_copy and self._sent_folder:
            try:
                self.append_sent(raw)
            except Exception:
                pass

        return raw

    def append_sent(self, raw: bytes) -> None:
        conn = self._require()
        if not self._sent_folder:
            self._refresh_folders()
        if not self._sent_folder:
            return
        typ, data = conn.append(
            _q(self._sent_folder), "\\Seen", imaplib.Time2Internaldate(time.time()), raw
        )
        if typ != "OK":
            raise ProtocolError(f"写入已发送失败: {data!r}")
