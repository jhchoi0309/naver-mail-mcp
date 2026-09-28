from __future__ import annotations

import logging
from typing import Any

import jwt
from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend
from mcp.server.auth.provider import AccessToken
from starlette.authentication import AuthenticationError
from starlette.requests import HTTPConnection

from app.config import Settings

logger = logging.getLogger(__name__)


class JWTTokenVerifier:
    """Validate externally issued JWT access tokens for this MCP resource."""

    def __init__(self, settings: Settings, jwk_client: Any | None = None) -> None:
        self.settings = settings
        self.jwk_client = jwk_client or jwt.PyJWKClient(settings.jwks_url, cache_keys=True)

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            signing_key = self.jwk_client.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=list(self.settings.allowed_algorithms),
                audience=self.settings.audience,
                issuer=self.settings.issuer_url,
                options={"require": ["exp", "iat", "sub"]},
                leeway=30,
            )
            subject = str(claims["sub"])
            if self.settings.allowed_subject and subject != self.settings.allowed_subject:
                logger.warning("Rejected token for an unauthorized subject")
                return None
            scopes = _parse_scopes(claims)
            audience = claims.get("aud")
            resource = self.settings.resource_url if _audience_contains(audience, self.settings.audience) else None
            return AccessToken(
                token=token,
                client_id=str(claims.get("client_id") or claims.get("azp") or "unknown-client"),
                scopes=scopes,
                expires_at=int(claims["exp"]),
                resource=resource,
                subject=subject,
                claims=dict(claims),
            )
        except Exception as exc:  # Never expose token material or verifier internals.
            logger.warning("Rejected invalid OAuth access token (%s)", type(exc).__name__)
            return None


class ChallengingBearerAuthBackend(BearerAuthBackend):
    """Allow anonymous discovery but reject a supplied invalid bearer token with HTTP 401."""

    async def authenticate(self, conn: HTTPConnection):
        authorization = conn.headers.get("authorization", "")
        result = await super().authenticate(conn)
        if authorization.lower().startswith("bearer ") and result is None:
            raise AuthenticationError("Invalid bearer token")
        return result


def _parse_scopes(claims: dict[str, Any]) -> list[str]:
    raw = claims.get("scope", claims.get("scp", []))
    if isinstance(raw, str):
        return [item for item in raw.split() if item]
    if isinstance(raw, list):
        return [str(item) for item in raw if str(item)]
    return []


def _audience_contains(actual: Any, expected: str) -> bool:
    if isinstance(actual, str):
        return actual == expected
    if isinstance(actual, list):
        return expected in actual
    return False


def oauth_challenge(
    settings: Settings,
    *,
    error: str = "invalid_token",
    description: str = "Authentication required",
) -> str:
    safe_description = description.replace('"', "'")
    return (
        f'Bearer resource_metadata="{settings.protected_resource_metadata_url}", '
        f'scope="{settings.required_scope}", error="{error}", error_description="{safe_description}"'
    )
