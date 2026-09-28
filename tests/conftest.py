from __future__ import annotations

import time

import pytest
from mcp.server.auth.provider import AccessToken

from app.config import Settings


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    values = {
        "ENVIRONMENT": "development",
        "MCP_RESOURCE_URL": "https://mail-mcp.example/mcp",
        "OAUTH_ISSUER_URL": "https://issuer.example",
        "OAUTH_JWKS_URL": "https://issuer.example/jwks.json",
        "OAUTH_AUDIENCE": "https://mail-mcp.example/mcp",
        "OAUTH_REQUIRED_SCOPE": "naver-mail.read",
        "ALLOWED_OAUTH_SUBJECT": "google-sub-123",
        "MAIL_PROFILE_ID": "prf_durable_opaque_001",
        "NAVER_EMAIL": "tester@naver.com",
        "NAVER_APP_PASSWORD": "test-only-not-a-real-secret",
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return Settings.from_env()


class StaticVerifier:
    def __init__(self, *, scopes: list[str] | None = None, subject: str = "google-sub-123") -> None:
        self.scopes = scopes if scopes is not None else ["naver-mail.read"]
        self.subject = subject

    async def verify_token(self, token: str) -> AccessToken | None:
        if token != "valid-token":
            return None
        return AccessToken(
            token=token,
            client_id="chatgpt-test-client",
            scopes=self.scopes,
            expires_at=int(time.time()) + 300,
            resource="https://mail-mcp.example/mcp",
            subject=self.subject,
            claims={"iss": "https://issuer.example"},
        )
