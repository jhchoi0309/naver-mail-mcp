from __future__ import annotations

from email.message import EmailMessage

from app.mail_parser import decode_mime_header, parse_message


def test_rfc2047_korean_subject_and_sender() -> None:
    raw = (
        b"From: =?UTF-8?B?7J247ZWY64yA?= <notice@example.com>\r\n"
        b"To: student@example.com\r\n"
        b"Subject: =?UTF-8?B?7KSR6rCE6rOg7IKsIOyViOuCtA==?=\r\n"
        b"Date: Mon, 28 Sep 2026 09:00:00 +0900\r\n"
        b"Message-ID: <notice-1@example.com>\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
        + "본문입니다.".encode()
    )
    parsed = parse_message(raw, body_max_chars=10_000)
    assert parsed.sender_name == "인하대"
    assert parsed.sender_email == "notice@example.com"
    assert parsed.subject == "중간고사 안내"
    assert parsed.plain_text_body == "본문입니다."


def test_multipart_prefers_plain_and_lists_attachment() -> None:
    message = EmailMessage()
    message["From"] = "Sender <sender@example.com>"
    message["To"] = "Recipient <recipient@example.com>"
    message["Subject"] = "Multipart"
    message.set_content("plain body")
    message.add_alternative("<html><body><img src='tracker'><b>html body</b></body></html>", subtype="html")
    message.add_attachment(b"abc", maintype="application", subtype="pdf", filename="guide.pdf")
    parsed = parse_message(message.as_bytes(), body_max_chars=10_000)
    assert parsed.plain_text_body == "plain body"
    assert parsed.html_body is None
    assert parsed.attachments == [{"filename": "guide.pdf", "content_type": "application/pdf", "size_bytes": 3}]


def test_html_only_fallback_removes_tracking_artifacts() -> None:
    raw = (
        b"From: sender@example.com\r\nSubject: HTML\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
        b"<html><script>bad()</script><img src='track'><body>Hello <b>world</b></body></html>"
    )
    parsed = parse_message(raw, body_max_chars=10_000)
    assert "Hello" in parsed.plain_text_body
    assert "bad()" not in parsed.plain_text_body
    assert parsed.html_body is not None
    assert "<img" not in parsed.html_body


def test_malformed_payload_and_truncation_are_bounded() -> None:
    raw = b"Subject: =?broken\r\nContent-Type: text/plain; charset=unknown-x\r\n\r\n" + b"x" * 100
    parsed = parse_message(raw, body_max_chars=10, fetch_truncated=True)
    assert len(parsed.plain_text_body) <= 10
    assert parsed.body_truncated is True


def test_header_decode_never_preserves_newline_injection() -> None:
    assert "\n" not in decode_mime_header("hello\r\nworld")
