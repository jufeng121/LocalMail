import pytest

from mailclient.core.account import Account
from mailclient.security.proxy import effective_proxy_text, is_direct_token, parse_proxy

GLOBAL = "socks5://127.0.0.1:7897"


def test_empty_account_route_follows_global():
    assert effective_proxy_text("", GLOBAL) == GLOBAL


def test_direct_token_overrides_global():
    for token in ("direct", "DIRECT", " none ", "直连", "-"):
        assert effective_proxy_text(token, GLOBAL) == ""


def test_account_own_proxy_wins():
    assert effective_proxy_text("http://127.0.0.1:8080", GLOBAL) == "http://127.0.0.1:8080"


def test_no_global_means_direct():
    assert effective_proxy_text("", "") == ""
    assert parse_proxy(effective_proxy_text("", "")) is None


def test_is_direct_token():
    assert is_direct_token("direct")
    assert is_direct_token("  OFF ")
    assert not is_direct_token("")
    assert not is_direct_token(GLOBAL)


def test_account_roundtrip_keeps_proxy():
    account = Account(platform="qq", email="sender@example.com", proxy="direct")
    assert Account.from_dict(account.to_dict()).proxy == "direct"


def test_parse_proxy_rejects_unknown_scheme():
    with pytest.raises(ValueError):
        parse_proxy("ftp://127.0.0.1:21")


def test_parse_proxy_accepts_bare_host_port():
    cfg = parse_proxy("127.0.0.1:7897")
    assert cfg is not None and cfg.scheme == "socks5" and cfg.port == 7897
