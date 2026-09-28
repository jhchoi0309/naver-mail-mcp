from __future__ import annotations

import logging
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.auth import JWTTokenVerifier, oauth_challenge
from app.config import ConfigurationError, Settings


class FakeJWKClient:
    def __init__(self, public_key) -> None:
        self.public_key = public_key

    def get_signing_key_from_jwt(self, token: str):
        return SimpleNamespace(key=self.public_key)


def _token(settings, private_key, **overrides):
    now = int(time.time())
    claims = {
        "iss": settings.issuer_url,
        "aud": settings.audience,
        "sub": settings.allowed_subject,
        "client_id": "chatgpt",
        "scope": settings.required_scope,
        "iat": now,
        "nbf": now - 1,
        "exp": now + 300,
        **overrides,
    }
    return jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "test"})


@pytest.mark.anyio
async def test_jwt_verifier_checks_signature_claims_scope_and_resource(settings) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = JWTTokenVerifier(settings, FakeJWKClient(private_key.public_key()))
    verified = await verifier.verify_token(_token(settings, private_key))
    assert verified is not None
    assert verified.subject == settings.allowed_subject
    assert verified.resource == settings.resource_url
    assert verified.scopes == [settings.required_scope]
    assert verified.token


@pytest.mark.anyio
async def test_jwt_verifier_rejects_wrong_audience_subject_expiry_and_signature(settings) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = JWTTokenVerifier(settings, FakeJWKClient(private_key.public_key()))
    now = int(time.time())
    assert await verifier.verify_token(_token(settings, private_key, aud="https://wrong.example/mcp")) is None
    assert await verifier.verify_token(_token(settings, private_key, sub="other-user")) is None
    assert await verifier.verify_token(_token(settings, private_key, exp=now - 100)) is None
    assert await verifier.verify_token(_token(settings, other_key)) is None


@pytest.mark.anyio
async def test_invalid_token_log_does_not_contain_token(settings, caplog) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = JWTTokenVerifier(settings, FakeJWKClient(private_key.public_key()))
    raw = "sensitive-token-material"
    with caplog.at_level(logging.WARNING):
        assert await verifier.verify_token(raw) is None
    assert raw not in caplog.text


def test_challenge_has_rfc9728_metadata_scope_and_error(settings) -> None:
    challenge = oauth_challenge(settings)
    assert challenge.startswith("Bearer ")
    assert f'resource_metadata="{settings.protected_resource_metadata_url}"' in challenge
    assert f'scope="{settings.required_scope}"' in challenge
    assert 'error="invalid_token"' in challenge
    assert "error_description=" in challenge


def test_issuer_trailing_slash_is_preserved(monkeypatch) -> None:
    monkeypatch.setenv("OAUTH_ISSUER_URL", "https://tenant.example/")
    monkeypatch.setenv("MCP_RESOURCE_URL", "https://mcp.example/mcp")
    monkeypatch.setenv("OAUTH_JWKS_URL", "https://tenant.example/jwks.json")
    monkeypatch.setenv("MAIL_PROFILE_ID", "prf_stable")
    configured = Settings.from_env()
    assert configured.issuer_url == "https://tenant.example/"


def test_symmetric_jwt_algorithm_is_rejected(monkeypatch) -> None:
    monkeypatch.setenv("OAUTH_ALLOWED_ALGORITHMS", "HS256")
    monkeypatch.setenv("MAIL_PROFILE_ID", "prf_stable")
    with pytest.raises(ConfigurationError, match="OAuth scope"):
        Settings.from_env()
