import tempfile
from pathlib import Path

import pytest

from mailclient.providers.base import Folder, Header
from mailclient.storage.db import Database
from mailclient.storage.repository import FolderRepository, MessageRepository


@pytest.fixture()
def db():
    tmp = tempfile.mkdtemp()
    database = Database(Path(tmp) / "mail.db")
    yield database
    database.close()


def _header(uid: int, subject: str, date: int = 1_700_000_000) -> Header:
    return Header(
        uid=uid,
        message_id=f"<{uid}@test>",
        subject=subject,
        from_name="发件人",
        from_addr="a@example.org",
        date=date,
        seen=False,
        size=1024,
    )


def test_upsert_and_list(db):
    repo = MessageRepository(db)
    repo.upsert_headers("INBOX", [_header(1, "第一封"), _header(2, "第二封")])
    rows = repo.list("INBOX")
    assert len(rows) == 2
    assert rows[0].subject == "第二封"  # uid 大者在前（同日期）


def test_upsert_is_idempotent(db):
    repo = MessageRepository(db)
    repo.upsert_headers("INBOX", [_header(1, "原始")])
    repo.upsert_headers("INBOX", [_header(1, "已更新")])
    rows = repo.list("INBOX")
    assert len(rows) == 1
    assert rows[0].subject == "已更新"


def test_uidvalidity_state(db):
    folders = FolderRepository(db)
    folders.upsert(Folder(name="INBOX", display_name="收件箱", uidvalidity=100))
    assert folders.state("INBOX") == (100, 0)

    folders.set_state("INBOX", 100, 42)
    assert folders.state("INBOX") == (100, 42)


def test_invalidate_clears_messages(db):
    folders = FolderRepository(db)
    messages = MessageRepository(db)
    folders.upsert(Folder(name="INBOX", display_name="收件箱", uidvalidity=100))
    messages.upsert_headers("INBOX", [_header(1, "旧"), _header(2, "旧2")])
    folders.set_state("INBOX", 100, 2)

    folders.invalidate("INBOX")
    assert messages.list("INBOX") == []
    assert folders.state("INBOX") == (0, 0)


def test_search(db):
    repo = MessageRepository(db)
    repo.upsert_headers("INBOX", [_header(1, "项目周报"), _header(2, "会议纪要")])
    assert len(repo.search("周报")) == 1
    assert len(repo.search("纪要")) == 1
    assert repo.search("不存在的关键词") == []


def test_mark_seen(db):
    repo = MessageRepository(db)
    repo.upsert_headers("INBOX", [_header(1, "x")])
    repo.set_seen("INBOX", 1, True)
    assert repo.list("INBOX")[0].seen is True


def test_list_uids(db):
    repo = MessageRepository(db)
    repo.upsert_headers("INBOX", [_header(3, "a"), _header(5, "b")])
    assert sorted(repo.list_uids("INBOX")) == [3, 5]


def test_count(db):
    repo = MessageRepository(db)
    repo.upsert_headers("INBOX", [_header(1, "a"), _header(2, "b")])
    repo.upsert_headers("Sent", [_header(1, "c")])
    assert repo.count("INBOX") == 2
    assert repo.count(None) == 3
