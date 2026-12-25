import email
from email import policy

from mailclient.core.account import Account
from mailclient.providers.base import Draft, OutgoingAttachment
from mailclient.sync.parser import attachment_total_mb, build_rfc822


def _account() -> Account:
    return Account(platform="qq", email="sender@example.com", display_name="测试")


def test_build_simple_message():
    raw = build_rfc822(Draft(to=["a@example.org"], subject="测试主题", body_text="正文内容"), _account())
    msg = email.message_from_bytes(raw, policy=policy.default)
    assert msg["To"] == "a@example.org"
    assert msg["Subject"] == "测试主题"
    assert msg["From"].endswith("<sender@example.com>")
    assert "正文内容" in msg.get_content()


def test_build_with_attachment():
    att = OutgoingAttachment(filename="报告.pdf", data=b"%PDF-1.4 test", content_type="application/pdf")
    raw = build_rfc822(
        Draft(to=["a@example.org"], subject="带附件", body_text="see attached", attachments=[att]),
        _account(),
    )
    msg = email.message_from_bytes(raw, policy=policy.default)
    names = [part.get_filename() for part in msg.walk() if part.get_filename()]
    assert "报告.pdf" in names


def test_build_with_cc_and_html():
    raw = build_rfc822(
        Draft(
            to=["a@example.org"],
            cc=["c@example.net"],
            subject="HTML",
            body_text="纯文本版",
            body_html="<p>HTML 版</p>",
        ),
        _account(),
    )
    msg = email.message_from_bytes(raw, policy=policy.default)
    assert msg["Cc"] == "c@example.net"
    subtypes = {part.get_content_type() for part in msg.walk()}
    assert "text/html" in subtypes
    assert "text/plain" in subtypes


def test_attachment_total_mb():
    draft = Draft(
        to=["a@example.org"],
        attachments=[
            OutgoingAttachment("a.bin", b"x" * 1024 * 512, "application/octet-stream"),
            OutgoingAttachment("b.bin", b"x" * 1024 * 512, "application/octet-stream"),
        ],
    )
    assert round(attachment_total_mb(draft), 2) == 1.0


def test_message_id_domain_matches_account():
    raw = build_rfc822(Draft(to=["a@example.org"], subject="x", body_text="y"), _account())
    msg = email.message_from_bytes(raw, policy=policy.default)
    assert msg["Message-ID"].endswith("@" + _account().email.split("@")[-1] + ">")
