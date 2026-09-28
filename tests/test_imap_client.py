from __future__ import annotations

from datetime import date

import pytest

from app.imap_client import NaverIMAPClient, ReadOnlyViolation

RAW_MESSAGE = (
    b"From: =?UTF-8?B?7J247ZWY64yA?= <notice@example.com>\r\n"
    b"To: student@example.com\r\n"
    b"Subject: =?UTF-8?B?7JWI64K0?=\r\n"
    b"Date: Mon, 28 Sep 2026 09:00:00 +0900\r\n"
    b"Message-ID: <m3@example.com>\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
    + "메일 본문".encode()
)


class FakeIMAP:
    def __init__(self, *args, changed_flags: bool = False, **kwargs) -> None:
        self.calls: list[tuple] = []
        self.changed_flags = changed_flags
        self.flag_fetches = 0

    def login(self, email: str, password: str):
        self.calls.append(("login", email, password))
        return "OK", [b"logged in"]

    def select(self, folder: str, readonly: bool = False):
        self.calls.append(("select", folder, readonly))
        return "OK", [b"3"]

    def uid(self, command: str, *args):
        self.calls.append(("uid", command.lower(), *args))
        if command.lower() == "search":
            return "OK", [b"1 2 3"]
        uid, query = args
        if query == "(UID FLAGS)":
            self.flag_fetches += 1
            flags = b"\\Seen" if self.changed_flags and self.flag_fetches > 1 else b""
            return "OK", [(b"1 (UID " + str(uid).encode() + b" FLAGS (" + flags + b"))", b"")]
        if "BODY.PEEK[]" in query:
            return "OK", [(b"1 (UID 3 FLAGS ())", RAW_MESSAGE)]
        headers = RAW_MESSAGE.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
        is_seen = str(uid) == "2" or uid == b"2"
        flags = b"\\Seen" if is_seen else b""
        return "OK", [(b"1 (UID " + str(uid).strip("b'").encode() + b" FLAGS (" + flags + b"))", headers)]

    def logout(self):
        self.calls.append(("logout",))
        return "BYE", [b""]


def test_list_recent_is_uid_only_readonly_and_bounded(settings) -> None:
    fake = FakeIMAP()
    client = NaverIMAPClient(settings, connection_factory=lambda *a, **kw: fake)
    result = client.list_recent(limit=2)
    assert [item["imap_uid"] for item in result["items"]] == [3, 2]
    assert result["count"] == 2
    assert result["has_more"] is True
    assert ("select", "INBOX", True) in fake.calls
    assert all(call[0] != "store" for call in fake.calls)
    assert all("BODY.PEEK" in call[-1] for call in fake.calls if call[:2] == ("uid", "fetch"))


def test_search_builds_server_side_filters(settings) -> None:
    fake = FakeIMAP()
    client = NaverIMAPClient(settings, connection_factory=lambda *a, **kw: fake)
    client.search(
        query="장학금",
        sender="inha.ac.kr",
        after=date(2026, 9, 1),
        before=date(2026, 10, 1),
        unread_only=True,
        limit=1,
    )
    search_call = next(call for call in fake.calls if call[:2] == ("uid", "search"))
    assert search_call[2] == "UTF-8"
    criteria = search_call[3].decode()
    assert 'TEXT "장학금"' in criteria
    assert 'FROM "inha.ac.kr"' in criteria
    assert "UNSEEN" in criteria and "SINCE 01-Sep-2026" in criteria and "BEFORE 01-Oct-2026" in criteria


def test_get_mail_uses_uid_peek_and_preserves_flags(settings) -> None:
    fake = FakeIMAP()
    client = NaverIMAPClient(settings, connection_factory=lambda *a, **kw: fake)
    result = client.get_mail(imap_uid=3)
    assert result["imap_uid"] == 3
    assert result["flags_preserved"] is True
    fetch_calls = [call for call in fake.calls if call[:2] == ("uid", "fetch")]
    assert fetch_calls[0][2] == "3"
    assert "BODY.PEEK[]" in fetch_calls[1][3]
    prohibited = {"store", "move", "expunge"}
    assert not any(call[0] in prohibited or (call[0] == "uid" and call[1] in prohibited) for call in fake.calls)


def test_get_mail_detects_any_flag_change(settings) -> None:
    fake = FakeIMAP(changed_flags=True)
    client = NaverIMAPClient(settings, connection_factory=lambda *a, **kw: fake)
    with pytest.raises(ReadOnlyViolation, match="flags changed"):
        client.get_mail(imap_uid=3)


def test_bounds_and_folder_injection_are_rejected(settings) -> None:
    client = NaverIMAPClient(settings, connection_factory=FakeIMAP)
    with pytest.raises(ValueError):
        client.get_mail(imap_uid=0)
    with pytest.raises(ValueError):
        client.list_recent(limit=1, folder="INBOX\r\nSTORE")
