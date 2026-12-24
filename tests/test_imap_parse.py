"""IMAP FETCH 响应解析的回归测试。

这里的样本直接取自 QQ 邮箱的真实响应（imaplib 已把 literal 拆成 tuple），
用于防止 `{n}` 后无 CRLF 导致解析全空的问题回归。
"""

from mailclient.providers.imap_smtp import _flatten, _parse_records


def _build(records: list[tuple[int, int, str, int, bytes]], size_first: bool = False):
    """按 imaplib 的拆分形式构造 data：head 以 {n} 结尾，literal 紧随其后。

    size_first=True 复现 Gmail 的字段顺序（RFC822.SIZE 在 FLAGS 之前），
    False 复现 QQ 的顺序。
    """
    data = []
    for seq, uid, flags, size, header in records:
        if size_first:
            meta = f"RFC822.SIZE {size} FLAGS ({flags})"
        else:
            meta = f"FLAGS ({flags}) RFC822.SIZE {size}"
        head = (
            f"{seq} (UID {uid} {meta} "
            f"BODY[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID)] {{{len(header)}}}"
        ).encode()
        data.append((head, header))
        data.append(b")")
    return data


def test_parse_gmail_field_order():
    """Gmail 把 RFC822.SIZE 放在 FLAGS 之前，解析不能依赖字段顺序。"""
    records = [
        (1, 1, "\\Seen", 15094, b"Subject: gmail one\r\n\r\n"),
        (2, 2, "", 15154, b"Subject: gmail two\r\n\r\n"),
    ]
    parsed = _parse_records(_flatten(_build(records, size_first=True)))
    assert [r["uid"] for r in parsed] == [1, 2]
    assert parsed[0]["flags"] == ["\\Seen"]
    assert parsed[1]["flags"] == []
    assert parsed[0]["size"] == 15094
    assert parsed[1]["size"] == 15154


def test_parse_qq_field_order():
    records = [
        (978, 979, "", 6737, b"Subject: one\r\nFrom: a@example.org\r\n\r\n"),
        (979, 980, "\\Seen", 36176, b"Subject: two\r\nFrom: c@example.net\r\n\r\n"),
    ]
    parsed = _parse_records(_flatten(_build(records)))
    assert [r["uid"] for r in parsed] == [979, 980]
    assert parsed[0]["flags"] == []
    assert parsed[1]["flags"] == ["\\Seen"]
    assert parsed[0]["size"] == 6737
    assert parsed[0]["header"].startswith(b"Subject: one")


def test_header_payload_is_exact_length():
    header = b"Subject: " + b"x" * 100 + b"\r\n\r\n"
    parsed = _parse_records(_flatten(_build([(1, 42, "", 999, header)])))
    assert len(parsed) == 1
    assert parsed[0]["header"] == header


def test_single_record_and_empty_input():
    assert _parse_records(b"") == []
    parsed = _parse_records(_flatten(_build([(1, 7, "", 10, b"Subject: z\r\n\r\n")])))
    assert len(parsed) == 1 and parsed[0]["uid"] == 7


def test_flatten_handles_bytes_and_tuples():
    assert _flatten([(b"a", b"b"), b"c"]) == b"abc"
    assert _flatten([]) == b""
