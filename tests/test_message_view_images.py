import base64

import pytest

from mailclient.ui.message_view import extract_remote_image_urls, image_from_data_uri

PNG_1PX = base64.b64encode(
    base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )
).decode()


def test_extract_remote_urls_dedup_and_order():
    html = (
        '<p><img src="https://a.example.org/1.png"><img src="cid:abc">'
        '<img width=10 src=\'http://b.example.org/2.png\'></p>'
        '<img src="https://a.example.org/1.png">'
    )
    assert extract_remote_image_urls(html) == ["https://a.example.org/1.png", "http://b.example.org/2.png"]


def test_extract_ignores_cid_and_data():
    html = '<img src="cid:x"><img src="data:image/png;base64,AAAA">'
    assert extract_remote_image_urls(html) == []


def test_data_uri_decodes_to_image():
    image = image_from_data_uri(f"data:image/png;base64,{PNG_1PX}")
    assert image is not None and not image.isNull()


def test_data_uri_bad_payload_returns_none():
    assert image_from_data_uri("data:image/png;base64,not-base64!!") is None
    assert image_from_data_uri("https://a.example.org/x.png") is None
