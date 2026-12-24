from mailclient.providers.folder_map import (
    build_folder_map,
    decode_imap_utf7,
    encode_imap_utf7,
    find_sent_folder,
    parse_list_response,
)


def test_utf7_roundtrip_chinese():
    for name in ["已发送", "已删除邮件", "草稿箱", "垃圾邮件", "测试 文件夹"]:
        assert decode_imap_utf7(encode_imap_utf7(name)) == name


def test_utf7_ascii_passthrough():
    assert decode_imap_utf7("INBOX") == "INBOX"
    assert encode_imap_utf7("Sent Items") == "Sent Items"


def test_utf7_ampersand_escape():
    assert encode_imap_utf7("A&B") == "A&-B"
    assert decode_imap_utf7("A&-B") == "A&B"


def test_decode_known_qq_style_name():
    # "已发送" 的 modified UTF-7 表示
    encoded = encode_imap_utf7("已发送")
    assert encoded.startswith("&")
    assert decode_imap_utf7(encoded) == "已发送"


def test_parse_list_response_gmail():
    lines = [
        b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"',
        b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
        b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"',
        b'(\\HasNoChildren) "/" "INBOX"',
    ]
    entries = parse_list_response(lines)
    assert len(entries) == 4
    mapping = build_folder_map(entries)
    assert mapping["\\Sent"] == "[Gmail]/Sent Mail"
    assert mapping["\\Trash"] == "[Gmail]/Trash"
    assert mapping["\\All"] == "[Gmail]/All Mail"


def test_parse_list_response_without_special_use():
    lines = [
        b'(\\HasNoChildren) "/" "INBOX"',
        b'(\\HasNoChildren) "/" "Sent Messages"',
        b'(\\HasNoChildren) "/" "Deleted Messages"',
    ]
    entries = parse_list_response(lines)
    mapping = build_folder_map(entries)
    assert mapping["\\Sent"] == "Sent Messages"
    assert mapping["\\Trash"] == "Deleted Messages"


def test_find_sent_folder_fallback():
    # 中文名在协议层是 modified UTF-7（纯 ASCII）
    encoded = encode_imap_utf7("已发送")
    line = f'(\\HasNoChildren) "/" "{encoded}"'.encode("ascii")
    entries = parse_list_response([line])
    assert entries[0]["display_name"] == "已发送"
    mapping = build_folder_map(entries)
    assert find_sent_folder(mapping, [encoded]) == encoded


def test_parse_quoted_name_with_space():
    entries = parse_list_response([b'(\\HasNoChildren) "/" "My Folder"'])
    assert entries[0]["name"] == "My Folder"
