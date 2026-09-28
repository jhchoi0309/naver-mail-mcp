from __future__ import annotations

import json

from mcp.types import CallToolResult
from starlette.testclient import TestClient

from app.server import build_tools, create_app
from tests.conftest import StaticVerifier

BASE_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-11-25",
}


class FakeMailClient:
    def list_recent(self, *, limit: int, folder: str):
        return _list_result(limit, folder)

    def list_unread(self, *, limit: int, folder: str):
        return _list_result(limit, folder)

    def search(self, **kwargs):
        return _list_result(kwargs["limit"], kwargs["folder"])

    def get_mail(self, *, imap_uid: int, folder: str):
        return {
            "message_id": "<safe@example.com>",
            "imap_uid": imap_uid,
            "subject": "Safe test",
            "from": "sender@example.com",
            "to": ["recipient@example.com"],
            "cc": [],
            "date": "2026-09-28T00:00:00+00:00",
            "plain_text_body": "sanitized test body",
            "attachments": [],
            "body_truncated": False,
            "flags_preserved": True,
            "folder": folder,
        }


def _list_result(limit: int, folder: str):
    return {"items": [], "count": 0, "has_more": False, "limit": limit, "folder": folder}


def _post(client: TestClient, method: str, params: dict, *, token: str | None = None):
    headers = dict(BASE_HEADERS)
    if token:
        headers["authorization"] = f"Bearer {token}"
    return client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )


def test_tool_descriptors_have_oauth_mirror_schemas_annotations_and_profile_marker(settings) -> None:
    tools = build_tools(settings)
    assert {tool.name for tool in tools} == {
        "list_recent_mails",
        "search_mails",
        "get_mail",
        "get_unread_mails",
        "get_mail_profile",
    }
    for tool in tools:
        dumped = tool.model_dump(by_alias=True, exclude_none=True)
        expected = [{"type": "oauth2", "scopes": [settings.required_scope]}]
        assert dumped["securitySchemes"] == expected
        assert dumped["_meta"]["securitySchemes"] == expected
        assert dumped["outputSchema"]["type"] == "object"
        assert tool.annotations.readOnlyHint is True
        assert tool.annotations.destructiveHint is False
        assert tool.annotations.openWorldHint is False
    profile = next(tool for tool in tools if tool.name == "get_mail_profile")
    assert profile.meta["openai/profile"] is True
    assert profile.inputSchema == {"type": "object", "properties": {}, "additionalProperties": False}
    assert profile.outputSchema["required"] == ["id"]


def test_metadata_endpoint_and_public_discovery(settings) -> None:
    app = create_app(settings, mail_client=FakeMailClient(), token_verifier=StaticVerifier())
    with TestClient(app) as client:
        metadata = client.get("/.well-known/oauth-protected-resource/mcp")
        assert metadata.status_code == 200
        assert metadata.json()["resource"] == settings.resource_url
        assert metadata.json()["authorization_servers"] == [settings.issuer_url + "/"]
        response = _post(client, "tools/list", {})
        assert response.status_code == 200
        assert len(response.json()["result"]["tools"]) == 5


def test_unauthenticated_tool_call_returns_openai_auth_meta_challenge(settings) -> None:
    app = create_app(settings, mail_client=FakeMailClient(), token_verifier=StaticVerifier())
    with TestClient(app) as client:
        response = _post(client, "tools/call", {"name": "list_recent_mails", "arguments": {}})
    result = response.json()["result"]
    assert result["isError"] is True
    challenges = result["_meta"]["mcp/www_authenticate"]
    assert len(challenges) == 1
    assert challenges[0].startswith("Bearer ")
    assert "resource_metadata=" in challenges[0]
    assert 'error="invalid_token"' in challenges[0]
    assert "error_description=" in challenges[0]


def test_supplied_invalid_bearer_token_returns_http_401_www_authenticate(settings) -> None:
    app = create_app(settings, mail_client=FakeMailClient(), token_verifier=StaticVerifier())
    with TestClient(app) as client:
        response = _post(
            client,
            "tools/call",
            {"name": "list_recent_mails", "arguments": {}},
            token="invalid-token",
        )
    assert response.status_code == 401
    assert response.json()["error"] == "invalid_token"
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{settings.protected_resource_metadata_url}"' in challenge
    assert f'scope="{settings.required_scope}"' in challenge
    assert 'error="invalid_token"' in challenge


def test_insufficient_scope_returns_challenge(settings) -> None:
    app = create_app(
        settings,
        mail_client=FakeMailClient(),
        token_verifier=StaticVerifier(scopes=["openid"]),
    )
    with TestClient(app) as client:
        response = _post(
            client,
            "tools/call",
            {"name": "list_recent_mails", "arguments": {}},
            token="valid-token",
        )
    challenge = response.json()["result"]["_meta"]["mcp/www_authenticate"][0]
    assert 'error="insufficient_scope"' in challenge


def test_profile_returns_stable_opaque_id_and_structured_content(settings) -> None:
    app = create_app(settings, mail_client=FakeMailClient(), token_verifier=StaticVerifier())
    with TestClient(app) as client:
        results = []
        for _ in range(2):
            response = _post(
                client,
                "tools/call",
                {"name": "get_mail_profile", "arguments": {}},
                token="valid-token",
            )
            results.append(response.json()["result"])
    assert results[0]["structuredContent"]["id"] == "prf_durable_opaque_001"
    assert results[1]["structuredContent"]["id"] == results[0]["structuredContent"]["id"]
    assert results[0]["structuredContent"]["email"] == "te***@naver.com"
    assert json.loads(results[0]["content"][0]["text"]) == results[0]["structuredContent"]


def test_authorized_call_returns_structured_content_and_enforces_bounds(settings) -> None:
    app = create_app(settings, mail_client=FakeMailClient(), token_verifier=StaticVerifier())
    with TestClient(app) as client:
        ok = _post(
            client,
            "tools/call",
            {"name": "list_recent_mails", "arguments": {"limit": 5}},
            token="valid-token",
        )
        bad = _post(
            client,
            "tools/call",
            {"name": "list_recent_mails", "arguments": {"limit": 51}},
            token="valid-token",
        )
    assert ok.json()["result"]["structuredContent"]["limit"] == 5
    assert bad.json()["result"]["isError"] is True


def test_no_tool_exists_for_write_actions(settings) -> None:
    names = {tool.name for tool in build_tools(settings)}
    assert not names.intersection({"send_mail", "delete_mail", "move_mail", "mark_read", "archive_mail"})


def test_call_tool_result_meta_serializes_under_protocol_alias() -> None:
    result = CallToolResult(content=[], isError=True, _meta={"mcp/www_authenticate": ["Bearer test"]})
    assert result.model_dump(by_alias=True)["_meta"]["mcp/www_authenticate"] == ["Bearer test"]
