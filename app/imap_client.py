from __future__ import annotations

import imaplib
import re
import ssl
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

from app.config import Settings
from app.mail_parser import parse_message, parse_metadata

UID_RE = re.compile(rb"\bUID\s+(\d+)\b", re.IGNORECASE)
FLAGS_RE = re.compile(rb"\bFLAGS\s+\(([^)]*)\)", re.IGNORECASE)


class MailboxError(RuntimeError):
    """Sanitized mailbox operation error."""


class ReadOnlyViolation(MailboxError):
    """Raised if message flags differ before and after a body read."""


class NaverIMAPClient:
    def __init__(
        self,
        settings: Settings,
        *,
        connection_factory: Callable[..., Any] = imaplib.IMAP4_SSL,
    ) -> None:
        self.settings = settings
        self.connection_factory = connection_factory

    def list_recent(self, *, limit: int = 10, folder: str = "INBOX") -> dict[str, Any]:
        return self._search(criteria=["ALL"], limit=limit, folder=folder)

    def list_unread(self, *, limit: int = 20, folder: str = "INBOX") -> dict[str, Any]:
        return self._search(criteria=["UNSEEN"], limit=limit, folder=folder)

    def search(
        self,
        *,
        query: str | None = None,
        sender: str | None = None,
        after: date | None = None,
        before: date | None = None,
        unread_only: bool = False,
        limit: int = 20,
        folder: str = "INBOX",
    ) -> dict[str, Any]:
        criteria: list[str] = []
        if unread_only:
            criteria.append("UNSEEN")
        if query:
            criteria.append(f'TEXT "{_escape_search(query)}"')
        if sender:
            criteria.append(f'FROM "{_escape_search(sender)}"')
        if after:
            criteria.append(f"SINCE {after.strftime('%d-%b-%Y')}")
        if before:
            criteria.append(f"BEFORE {before.strftime('%d-%b-%Y')}")
        return self._search(criteria=criteria or ["ALL"], limit=limit, folder=folder)

    def get_mail(self, *, imap_uid: int, folder: str = "INBOX") -> dict[str, Any]:
        _validate_uid(imap_uid)
        folder = _validate_folder(folder)
        with self._connection(folder) as mailbox:
            flags_before = self._fetch_flags(mailbox, imap_uid)
            query = f"(UID FLAGS BODY.PEEK[]<0.{self.settings.fetch_max_bytes}>)"
            status, data = mailbox.uid("fetch", str(imap_uid), query)
            if status != "OK":
                raise MailboxError("Unable to retrieve the requested message")
            raw = _extract_literal(data)
            if raw is None:
                raise MailboxError("Message not found")
            flags_after = self._fetch_flags(mailbox, imap_uid)
            if flags_before != flags_after:
                raise ReadOnlyViolation("Message flags changed during a read-only retrieval")

        parsed = parse_message(
            raw,
            body_max_chars=self.settings.body_max_chars,
            fetch_truncated=len(raw) >= self.settings.fetch_max_bytes,
        )
        return {
            "message_id": parsed.message_id,
            "imap_uid": imap_uid,
            "subject": parsed.subject,
            "from": parsed.from_display,
            "to": parsed.to,
            "cc": parsed.cc,
            "date": parsed.date,
            "plain_text_body": parsed.plain_text_body,
            **({"html_body": parsed.html_body} if parsed.html_body is not None else {}),
            "attachments": parsed.attachments,
            "body_truncated": parsed.body_truncated,
            "flags_preserved": True,
            "folder": folder,
        }

    def _search(self, *, criteria: list[str], limit: int, folder: str) -> dict[str, Any]:
        folder = _validate_folder(folder)
        criteria_text = " ".join(criteria)
        charset = "UTF-8" if not criteria_text.isascii() else None
        encoded_criteria: str | bytes = criteria_text.encode("utf-8") if charset else criteria_text
        with self._connection(folder) as mailbox:
            status, data = mailbox.uid("search", charset, encoded_criteria)
            if status != "OK":
                raise MailboxError("Mail search failed")
            raw_uids = data[0].split() if data and data[0] else []
            selected = list(reversed(raw_uids[-limit:]))
            items = [self._fetch_metadata(mailbox, uid, folder) for uid in selected]
        return {
            "items": items,
            "count": len(items),
            "has_more": len(raw_uids) > len(selected),
            "limit": limit,
            "folder": folder,
        }

    @contextmanager
    def _connection(self, folder: str) -> Iterator[Any]:
        email_address, app_password = self.settings.require_mail_credentials()
        mailbox = None
        try:
            mailbox = self.connection_factory(
                self.settings.imap_host,
                self.settings.imap_port,
                ssl_context=ssl.create_default_context(),
                timeout=20,
            )
            status, _ = mailbox.login(email_address, app_password)
            if status != "OK":
                raise MailboxError("NAVER IMAP authentication failed")
            status, _ = mailbox.select(folder, readonly=True)
            if status != "OK":
                raise MailboxError("Unable to open the requested mail folder read-only")
            yield mailbox
        except (imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
            raise MailboxError(f"NAVER IMAP operation failed ({type(exc).__name__})") from None
        finally:
            if mailbox is not None:
                try:
                    mailbox.logout()
                except Exception:  # noqa: S110 - best-effort cleanup must not mask the operation result
                    pass

    def _fetch_metadata(self, mailbox: Any, uid: bytes, folder: str) -> dict[str, Any]:
        status, data = mailbox.uid(
            "fetch",
            uid,
            "(UID FLAGS BODY.PEEK[HEADER.FIELDS (MESSAGE-ID SUBJECT FROM DATE)])",
        )
        if status != "OK":
            raise MailboxError("Unable to retrieve message metadata")
        raw_headers = _extract_literal(data)
        if raw_headers is None:
            raise MailboxError("Mail metadata was unavailable")
        metadata = parse_metadata(raw_headers)
        response_head = _response_head(data)
        response_uid = _extract_uid(response_head) or int(uid)
        flags = _extract_flags(response_head)
        return {
            **metadata,
            "imap_uid": response_uid,
            "is_unread": "\\Seen" not in flags,
            "folder": folder,
        }

    def _fetch_flags(self, mailbox: Any, uid: int) -> frozenset[str]:
        status, data = mailbox.uid("fetch", str(uid), "(UID FLAGS)")
        if status != "OK":
            raise MailboxError("Unable to verify message flags")
        return _extract_flags(_response_head(data))


def _validate_folder(folder: str) -> str:
    value = folder.strip()
    if not value or len(value) > 255 or any(char in value for char in "\r\n\x00"):
        raise ValueError("Invalid mail folder")
    return value


def _validate_uid(uid: int) -> None:
    if isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0:
        raise ValueError("imap_uid must be a positive integer")


def _escape_search(value: str) -> str:
    if len(value) > 500:
        raise ValueError("Search text is too long")
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")


def _extract_literal(data: Any) -> bytes | None:
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return None


def _response_head(data: Any) -> bytes:
    return b" ".join(
        item[0] if isinstance(item, tuple) else item
        for item in (data or [])
        if isinstance(item, (bytes, tuple))
    )


def _extract_uid(value: bytes) -> int | None:
    match = UID_RE.search(value)
    return int(match.group(1)) if match else None


def _extract_flags(value: bytes) -> frozenset[str]:
    match = FLAGS_RE.search(value)
    if not match:
        return frozenset()
    return frozenset(item.decode("ascii", errors="replace") for item in match.group(1).split())
