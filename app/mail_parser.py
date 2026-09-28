from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC
from email import policy
from email.header import decode_header
from email.message import Message
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any

from bs4 import BeautifulSoup


@dataclass(frozen=True, slots=True)
class ParsedMessage:
    message_id: str | None
    subject: str
    sender_name: str | None
    sender_email: str | None
    from_display: str
    to: list[str]
    cc: list[str]
    date: str | None
    plain_text_body: str
    html_body: str | None
    attachments: list[dict[str, Any]]
    body_truncated: bool


def decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts: list[str] = []
    try:
        decoded = decode_header(value)
    except Exception:
        return _clean_header(value)
    for fragment, charset in decoded:
        if isinstance(fragment, str):
            parts.append(fragment)
            continue
        for encoding in (charset, "utf-8", "cp949", "latin-1"):
            if not encoding:
                continue
            try:
                parts.append(fragment.decode(encoding, errors="strict"))
                break
            except (LookupError, UnicodeDecodeError):
                continue
        else:
            parts.append(fragment.decode("utf-8", errors="replace"))
    return _clean_header("".join(parts))


def parse_message(raw: bytes, *, body_max_chars: int, fetch_truncated: bool = False) -> ParsedMessage:
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)
    except Exception:
        message = BytesParser(policy=policy.compat32).parsebytes(raw)

    sender_name, sender_email = _first_address(message.get("From"))
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []

    for part in message.walk() if message.is_multipart() else [message]:
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        disposition = (part.get_content_disposition() or "").lower()
        filename = decode_mime_header(part.get_filename()) or None
        payload = part.get_payload(decode=True) or b""

        if disposition == "attachment" or filename:
            attachments.append(
                {
                    "filename": filename,
                    "content_type": content_type,
                    "size_bytes": len(payload),
                }
            )
            continue

        text = _decode_payload(part, payload)
        if content_type == "text/plain":
            plain_parts.append(text)
        elif content_type == "text/html":
            html_parts.append(_sanitize_html(text))

    cleaned_html = "\n".join(item for item in html_parts if item).strip()
    plain = "\n\n".join(item.strip() for item in plain_parts if item.strip()).strip()
    if not plain and cleaned_html:
        plain = _html_to_text(cleaned_html)

    truncated = fetch_truncated or len(plain) > body_max_chars or len(cleaned_html) > body_max_chars
    plain = plain[:body_max_chars]
    html_body = cleaned_html[:body_max_chars] if cleaned_html and not plain_parts else None

    return ParsedMessage(
        message_id=_clean_header(str(message.get("Message-ID", ""))) or None,
        subject=decode_mime_header(str(message.get("Subject", ""))),
        sender_name=sender_name,
        sender_email=sender_email,
        from_display=decode_mime_header(str(message.get("From", ""))),
        to=_address_list(message.get_all("To", [])),
        cc=_address_list(message.get_all("Cc", [])),
        date=_parse_date(str(message.get("Date", ""))),
        plain_text_body=plain,
        html_body=html_body,
        attachments=attachments,
        body_truncated=truncated,
    )


def parse_metadata(raw_headers: bytes) -> dict[str, Any]:
    message = BytesParser(policy=policy.default).parsebytes(raw_headers)
    sender_name, sender_email = _first_address(message.get("From"))
    return {
        "message_id": _clean_header(str(message.get("Message-ID", ""))) or None,
        "subject": decode_mime_header(str(message.get("Subject", ""))),
        "sender_name": sender_name,
        "sender_email": sender_email,
        "date": _parse_date(str(message.get("Date", ""))),
    }


def _decode_payload(part: Message, payload: bytes) -> str:
    charsets = [part.get_content_charset(), "utf-8", "cp949", "euc-kr", "latin-1"]
    for charset in charsets:
        if not charset:
            continue
        try:
            return payload.decode(charset, errors="strict")
        except (LookupError, UnicodeDecodeError):
            continue
    return payload.decode("utf-8", errors="replace")


def _sanitize_html(value: str) -> str:
    soup = BeautifulSoup(value, "html.parser")
    for tag in soup(["script", "style", "noscript", "iframe", "object", "embed", "img"]):
        tag.decompose()
    for tag in soup.find_all(True):
        for attr in list(tag.attrs):
            if attr.lower().startswith("on") or attr.lower() in {"style", "srcset"}:
                del tag.attrs[attr]
    return str(soup)


def _html_to_text(value: str) -> str:
    soup = BeautifulSoup(value, "html.parser")
    return html.unescape(soup.get_text("\n", strip=True))


def _first_address(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    addresses = getaddresses([value])
    if not addresses:
        return None, None
    name, address = addresses[0]
    return decode_mime_header(name) or None, address or None


def _address_list(values: list[str]) -> list[str]:
    result: list[str] = []
    for name, address in getaddresses(values):
        display_name = decode_mime_header(name)
        result.append(f"{display_name} <{address}>" if display_name and address else address or display_name)
    return [item for item in result if item]


def _parse_date(value: str) -> str | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.isoformat()
    except (TypeError, ValueError, OverflowError):
        return _clean_header(value) or None


def _clean_header(value: str) -> str:
    return re.sub(r"[\r\n\x00]+", " ", value).strip()
