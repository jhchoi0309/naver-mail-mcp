from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlparse


class ConfigurationError(RuntimeError):
    """Raised for missing or unsafe runtime configuration."""


def _positive_int(name: str, default: int, *, maximum: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc
    if value <= 0 or value > maximum:
        raise ConfigurationError(f"{name} must be between 1 and {maximum}")
    return value


def _url(name: str, default: str, *, production: bool) -> str:
    value = os.getenv(name, default)
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ConfigurationError(f"{name} must be an absolute HTTP(S) URL")
    if production and parsed.scheme != "https":
        raise ConfigurationError(f"{name} must use HTTPS in production")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    environment: str
    host: str
    port: int
    resource_url: str
    issuer_url: str
    jwks_url: str
    audience: str
    required_scope: str
    allowed_algorithms: tuple[str, ...]
    allowed_subject: str | None
    profile_id: str
    profile_nickname: str
    naver_email: str | None
    naver_app_password: str | None
    imap_host: str
    imap_port: int
    body_max_chars: int
    fetch_max_bytes: int

    @classmethod
    def from_env(cls) -> Settings:
        environment = os.getenv("ENVIRONMENT", "development").lower()
        production = environment == "production"
        resource_url = _url("MCP_RESOURCE_URL", "http://localhost:8080/mcp", production=production).rstrip("/")
        issuer_url = _url("OAUTH_ISSUER_URL", "http://localhost:9000", production=production)
        jwks_url = _url(
            "OAUTH_JWKS_URL",
            f"{issuer_url.rstrip('/')}/.well-known/jwks.json",
            production=production,
        )
        audience = os.getenv("OAUTH_AUDIENCE", resource_url)
        scope = os.getenv("OAUTH_REQUIRED_SCOPE", "naver-mail.read").strip()
        algorithms = tuple(a.strip() for a in os.getenv("OAUTH_ALLOWED_ALGORITHMS", "RS256").split(",") if a.strip())
        allowed_subject = os.getenv("ALLOWED_OAUTH_SUBJECT") or None
        profile_id = os.getenv("MAIL_PROFILE_ID", "prf_local_development_only").strip()
        email = os.getenv("NAVER_EMAIL") or None
        password = os.getenv("NAVER_APP_PASSWORD") or None

        asymmetric_algorithms = {"RS256", "RS384", "RS512", "ES256", "ES384", "ES512", "EdDSA"}
        if (
            not scope
            or not algorithms
            or not set(algorithms).issubset(asymmetric_algorithms)
            or not profile_id
            or not profile_id.startswith("prf_")
        ):
            raise ConfigurationError("OAuth scope, algorithms, and an opaque prf_ profile id are required")
        if production:
            missing = [
                name
                for name, value in {
                    "ALLOWED_OAUTH_SUBJECT": allowed_subject,
                    "NAVER_EMAIL": email,
                    "NAVER_APP_PASSWORD": password,
                    "MAIL_PROFILE_ID": os.getenv("MAIL_PROFILE_ID"),
                }.items()
                if not value
            ]
            if missing:
                raise ConfigurationError(f"Missing production configuration: {', '.join(missing)}")

        return cls(
            environment=environment,
            host="0.0.0.0",  # noqa: S104 - required by Cloud Run's container contract
            port=_positive_int("PORT", 8080, maximum=65535),
            resource_url=resource_url,
            issuer_url=issuer_url,
            jwks_url=jwks_url,
            audience=audience,
            required_scope=scope,
            allowed_algorithms=algorithms,
            allowed_subject=allowed_subject,
            profile_id=profile_id,
            profile_nickname=os.getenv("MAIL_PROFILE_NICKNAME", "Personal NAVER Mail"),
            naver_email=email,
            naver_app_password=password,
            imap_host=os.getenv("NAVER_IMAP_HOST", "imap.naver.com"),
            imap_port=_positive_int("NAVER_IMAP_PORT", 993, maximum=65535),
            body_max_chars=_positive_int("MAIL_BODY_MAX_CHARS", 100_000, maximum=1_000_000),
            fetch_max_bytes=_positive_int("MAIL_FETCH_MAX_BYTES", 524_288, maximum=5_000_000),
        )

    @property
    def protected_resource_metadata_url(self) -> str:
        parsed = urlparse(self.resource_url)
        path = parsed.path.rstrip("/")
        return f"{parsed.scheme}://{parsed.netloc}/.well-known/oauth-protected-resource{path}"

    def require_mail_credentials(self) -> tuple[str, str]:
        if not self.naver_email or not self.naver_app_password:
            raise ConfigurationError("NAVER Mail credentials are not configured")
        return self.naver_email, self.naver_app_password
