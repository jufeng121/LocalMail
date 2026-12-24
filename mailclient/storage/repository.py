"""数据访问层。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

from ..providers.base import Draft, Folder, Header, Message, OutgoingAttachment
from .db import Database


@dataclass
class MessageRow:
    folder: str
    uid: int
    subject: str
    from_name: str
    from_addr: str
    date: int
    seen: bool
    flagged: bool
    has_attachment: bool
    snippet: str
    body_cached: bool
    size: int = 0
    to_addrs: str = ""

    @property
    def display_from(self) -> str:
        return self.from_name or self.from_addr

    @property
    def display_to(self) -> str:
        """已发送列表里显示收件人，取第一个地址。"""
        if not self.to_addrs:
            return ""
        from email.utils import parseaddr

        first = self.to_addrs.split(",")[0].strip()
        name, addr = parseaddr(first)
        return name or addr or first


class FolderRepository:
    def __init__(self, db: Database):
        self.db = db

    def upsert(self, folder: Folder) -> None:
        self.db.execute(
            """INSERT INTO folder(name, display_name, special_use, uidvalidity, total_messages)
               VALUES(?,?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET
                 display_name=excluded.display_name,
                 special_use=excluded.special_use,
                 uidvalidity=excluded.uidvalidity,
                 total_messages=excluded.total_messages""",
            (
                folder.name,
                folder.display_name,
                folder.special_use,
                folder.uidvalidity,
                folder.message_count,
            ),
        )
        self.db.commit()

    def all(self) -> list[Folder]:
        cur = self.db.execute("SELECT * FROM folder ORDER BY name")
        return [
            Folder(
                name=r["name"],
                display_name=r["display_name"] or r["name"],
                special_use=r["special_use"],
                uidvalidity=r["uidvalidity"],
                message_count=r["total_messages"],
            )
            for r in cur.fetchall()
        ]

    def state(self, name: str) -> tuple[int, int]:
        """返回 (uidvalidity, last_uid)。"""
        cur = self.db.execute("SELECT uidvalidity, last_uid FROM folder WHERE name=?", (name,))
        row = cur.fetchone()
        if row is None:
            return 0, 0
        return int(row["uidvalidity"]), int(row["last_uid"])

    def set_state(self, name: str, uidvalidity: int, last_uid: int) -> None:
        self.db.execute(
            """INSERT INTO folder(name, uidvalidity, last_uid, synced_at) VALUES(?,?,?,?)
               ON CONFLICT(name) DO UPDATE SET
                 uidvalidity=excluded.uidvalidity,
                 last_uid=excluded.last_uid,
                 synced_at=excluded.synced_at""",
            (name, uidvalidity, last_uid, int(time.time())),
        )
        self.db.commit()

    def invalidate(self, name: str) -> None:
        """UIDVALIDITY 变化时清空该文件夹缓存。"""
        self.db.execute("DELETE FROM message WHERE folder=?", (name,))
        self.db.execute("DELETE FROM body_cache WHERE folder=?", (name,))
        self.db.execute(
            "UPDATE folder SET uidvalidity=0, last_uid=0 WHERE name=?", (name,)
        )
        self.db.commit()


class MessageRepository:
    def __init__(self, db: Database):
        self.db = db

    def upsert_headers(self, folder: str, headers: list[Header]) -> None:
        if not headers:
            return
        rows = [
            (
                folder,
                h.uid,
                h.message_id,
                h.subject,
                h.from_name,
                h.from_addr,
                h.to_addrs,
                h.cc_addrs,
                h.date,
                int(h.seen),
                int(h.flagged),
                int(h.has_attachment),
                h.size,
                h.snippet,
            )
            for h in headers
        ]
        self.db.executemany(
            """INSERT INTO message(folder, uid, message_id, subject, from_name, from_addr,
                                   to_addrs, cc_addrs, date, seen, flagged, has_attachment, size, snippet)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(folder, uid) DO UPDATE SET
                 message_id=excluded.message_id,
                 subject=excluded.subject,
                 from_name=excluded.from_name,
                 from_addr=excluded.from_addr,
                 to_addrs=excluded.to_addrs,
                 cc_addrs=excluded.cc_addrs,
                 date=excluded.date,
                 seen=excluded.seen,
                 flagged=excluded.flagged,
                 has_attachment=excluded.has_attachment,
                 size=excluded.size,
                 snippet=CASE WHEN excluded.snippet<>'' THEN excluded.snippet ELSE message.snippet END""",
            rows,
        )
        self.db.commit()

    def list(self, folder: str | None, limit: int = 200, offset: int = 0) -> list[MessageRow]:
        if folder:
            sql = (
                "SELECT * FROM message WHERE folder=? "
                "ORDER BY date DESC, uid DESC LIMIT ? OFFSET ?"
            )
            params = (folder, limit, offset)
        else:
            sql = "SELECT * FROM message ORDER BY date DESC, uid DESC LIMIT ? OFFSET ?"
            params = (limit, offset)
        cur = self.db.execute(sql, params)
        return [self._row(r) for r in cur.fetchall()]

    def list_uids(self, folder: str) -> list[int]:
        cur = self.db.execute("SELECT uid FROM message WHERE folder=?", (folder,))
        return [int(r["uid"]) for r in cur.fetchall()]

    def count(self, folder: str | None) -> int:
        if folder:
            cur = self.db.execute("SELECT COUNT(*) AS c FROM message WHERE folder=?", (folder,))
        else:
            cur = self.db.execute("SELECT COUNT(*) AS c FROM message")
        return int(cur.fetchone()["c"])

    def search(self, keyword: str, limit: int = 200) -> list[MessageRow]:
        like = f"%{keyword}%"
        cur = self.db.execute(
            "SELECT * FROM message WHERE subject LIKE ? OR from_addr LIKE ? OR snippet LIKE ? "
            "ORDER BY date DESC LIMIT ?",
            (like, like, like, limit),
        )
        return [self._row(r) for r in cur.fetchall()]

    def set_seen(self, folder: str, uid: int, seen: bool) -> None:
        self.db.execute(
            "UPDATE message SET seen=? WHERE folder=? AND uid=?", (int(seen), folder, uid)
        )
        self.db.commit()

    def set_flagged(self, folder: str, uid: int, flagged: bool) -> None:
        self.db.execute(
            "UPDATE message SET flagged=? WHERE folder=? AND uid=?", (int(flagged), folder, uid)
        )
        self.db.commit()

    def delete(self, folder: str, uid: int) -> None:
        self.db.execute("DELETE FROM message WHERE folder=? AND uid=?", (folder, uid))
        self.db.execute("DELETE FROM body_cache WHERE folder=? AND uid=?", (folder, uid))
        self.db.commit()

    def save_body(self, folder: str, uid: int, message: Message) -> None:
        payload = [
            {"filename": a.filename, "content_type": a.content_type, "size": a.size,
             "data": a.data.hex() if a.size <= 8 * 1024 * 1024 else ""}
            for a in message.attachments
        ]
        self.db.execute(
            """INSERT INTO body_cache(folder, uid, text, html, attachments, cached_at)
               VALUES(?,?,?,?,?,?)
               ON CONFLICT(folder, uid) DO UPDATE SET
                 text=excluded.text, html=excluded.html,
                 attachments=excluded.attachments, cached_at=excluded.cached_at""",
            (folder, uid, message.body_text, message.body_html,
             json.dumps(payload, ensure_ascii=False), int(time.time())),
        )
        self.db.execute(
            "UPDATE message SET body_cached=1, has_attachment=? WHERE folder=? AND uid=?",
            (int(bool(message.attachments)), folder, uid),
        )
        self.db.commit()

    def load_body(self, folder: str, uid: int) -> Message | None:
        cur = self.db.execute(
            "SELECT * FROM body_cache WHERE folder=? AND uid=?", (folder, uid)
        )
        row = cur.fetchone()
        if row is None:
            return None
        from ..providers.base import Attachment

        atts: list[Attachment] = []
        try:
            for item in json.loads(row["attachments"] or "[]"):
                data = bytes.fromhex(item["data"]) if item.get("data") else b""
                atts.append(
                    Attachment(
                        filename=item.get("filename", "attachment"),
                        content_type=item.get("content_type", "application/octet-stream"),
                        size=item.get("size", len(data)),
                        data=data,
                    )
                )
        except Exception:
            pass
        header = Header(uid=uid)
        return Message(header=header, body_text=row["text"], body_html=row["html"], attachments=atts)

    def prune_bodies(self, keep: int = 2000) -> None:
        cur = self.db.execute("SELECT COUNT(*) AS c FROM body_cache")
        total = int(cur.fetchone()["c"])
        if total <= keep:
            return
        self.db.execute(
            "DELETE FROM body_cache WHERE rowid IN "
            "(SELECT rowid FROM body_cache ORDER BY cached_at ASC LIMIT ?)",
            (total - keep,),
        )
        self.db.commit()

    @staticmethod
    def _row(r) -> MessageRow:
        return MessageRow(
            folder=r["folder"],
            uid=int(r["uid"]),
            subject=r["subject"] or "(无主题)",
            from_name=r["from_name"],
            from_addr=r["from_addr"],
            date=int(r["date"]),
            seen=bool(r["seen"]),
            flagged=bool(r["flagged"]),
            has_attachment=bool(r["has_attachment"]),
            snippet=r["snippet"],
            body_cached=bool(r["body_cached"]),
            size=int(r["size"]),
            to_addrs=r["to_addrs"] or "",
        )


class OutboxRepository:
    def __init__(self, db: Database):
        self.db = db

    def add(self, draft: Draft) -> int:
        atts = [
            {"filename": a.filename, "content_type": a.content_type, "data": a.data.hex()}
            for a in draft.attachments
        ]
        cur = self.db.execute(
            """INSERT INTO outbox(to_addrs, cc_addrs, bcc_addrs, subject, body_text,
                                  body_html, attachments, created_at, status)
               VALUES(?,?,?,?,?,?,?,?, 'pending')""",
            (
                ",".join(draft.to),
                ",".join(draft.cc),
                ",".join(draft.bcc),
                draft.subject,
                draft.body_text,
                draft.body_html,
                json.dumps(atts, ensure_ascii=False),
                int(time.time()),
            ),
        )
        self.db.commit()
        return int(cur.lastrowid)

    def pending(self) -> list[tuple[int, Draft]]:
        cur = self.db.execute("SELECT * FROM outbox WHERE status='pending' ORDER BY id")
        out: list[tuple[int, Draft]] = []
        for r in cur.fetchall():
            atts: list[OutgoingAttachment] = []
            try:
                for item in json.loads(r["attachments"] or "[]"):
                    atts.append(
                        OutgoingAttachment(
                            filename=item["filename"],
                            data=bytes.fromhex(item["data"]),
                            content_type=item.get("content_type", "application/octet-stream"),
                        )
                    )
            except Exception:
                pass
            draft = Draft(
                to=[x for x in (r["to_addrs"] or "").split(",") if x],
                cc=[x for x in (r["cc_addrs"] or "").split(",") if x],
                bcc=[x for x in (r["bcc_addrs"] or "").split(",") if x],
                subject=r["subject"],
                body_text=r["body_text"],
                body_html=r["body_html"],
                attachments=atts,
            )
            out.append((int(r["id"]), draft))
        return out

    def mark(self, row_id: int, status: str, error: str = "") -> None:
        self.db.execute(
            "UPDATE outbox SET status=?, error=? WHERE id=?", (status, error, row_id)
        )
        self.db.commit()

    def bump_retry(self, row_id: int, error: str) -> int:
        self.db.execute(
            "UPDATE outbox SET retry_count=retry_count+1, error=? WHERE id=?", (error, row_id)
        )
        self.db.commit()
        cur = self.db.execute("SELECT retry_count FROM outbox WHERE id=?", (row_id,))
        row = cur.fetchone()
        return int(row["retry_count"]) if row else 1
