from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

import anyio
from mcp.server import Server
from mcp.server.auth.middleware.auth_context import AuthContextMiddleware, get_access_token
from mcp.server.auth.routes import create_protected_resource_routes
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import CallToolResult, TextContent, Tool, ToolAnnotations
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.authentication import AuthenticationError
from starlette.middleware import Middleware
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from app.auth import ChallengingBearerAuthBackend, JWTTokenVerifier, oauth_challenge
from app.config import Settings
from app.imap_client import MailboxError, NaverIMAPClient

ANNOTATIONS = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

METADATA_PROPERTIES: dict[str, Any] = {
    "message_id": {"type": ["string", "null"]},
    "imap_uid": {"type": "integer", "minimum": 1},
    "subject": {"type": "string"},
    "sender_name": {"type": ["string", "null"]},
    "sender_email": {"type": ["string", "null"]},
    "date": {"type": ["string", "null"]},
    "is_unread": {"type": "boolean"},
    "folder": {"type": "string"},
}

METADATA_ITEM_SCHEMA = {
    "type": "object",
    "properties": METADATA_PROPERTIES,
    "required": list(METADATA_PROPERTIES),
    "additionalProperties": False,
}

LIST_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {"type": "array", "items": METADATA_ITEM_SCHEMA},
        "count": {"type": "integer", "minimum": 0},
        "has_more": {"type": "boolean"},
        "limit": {"type": "integer", "minimum": 1},
        "folder": {"type": "string"},
    },
    "required": ["items", "count", "has_more", "limit", "folder"],
    "additionalProperties": False,
}

GET_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "message_id": {"type": ["string", "null"]},
        "imap_uid": {"type": "integer", "minimum": 1},
        "subject": {"type": "string"},
        "from": {"type": "string"},
        "to": {"type": "array", "items": {"type": "string"}},
        "cc": {"type": "array", "items": {"type": "string"}},
        "date": {"type": ["string", "null"]},
        "plain_text_body": {"type": "string"},
        "html_body": {"type": "string"},
        "attachments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "filename": {"type": ["string", "null"]},
                    "content_type": {"type": "string"},
                    "size_bytes": {"type": "integer", "minimum": 0},
                },
                "required": ["filename", "content_type", "size_bytes"],
                "additionalProperties": False,
            },
        },
        "body_truncated": {"type": "boolean"},
        "flags_preserved": {"type": "boolean", "const": True},
        "folder": {"type": "string"},
    },
    "required": [
        "message_id",
        "imap_uid",
        "subject",
        "from",
        "to",
        "cc",
        "date",
        "plain_text_body",
        "attachments",
        "body_truncated",
        "flags_preserved",
        "folder",
    ],
    "additionalProperties": False,
}

PROFILE_OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "id": {"type": "string", "minLength": 1, "pattern": r"\S"},
        "email": {"type": "string"},
        "nickname": {"type": "string"},
    },
    "required": ["id"],
    "additionalProperties": False,
}


class StreamableHTTPApp:
    def __init__(self, manager: StreamableHTTPSessionManager) -> None:
        self.manager = manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.manager.handle_request(scope, receive, send)


def build_tools(settings: Settings) -> list[Tool]:
    security = [{"type": "oauth2", "scopes": [settings.required_scope]}]

    def tool(**kwargs: Any) -> Tool:
        meta = dict(kwargs.pop("_meta", {}))
        meta["securitySchemes"] = security
        return Tool(securitySchemes=security, _meta=meta, annotations=ANNOTATIONS, **kwargs)

    return [
        tool(
            name="list_recent_mails",
            title="List recent NAVER mail",
            description="Use for chronological requests. Returns bounded message metadata only, never full bodies.",
            inputSchema=_list_input_schema(default=10, maximum=50),
            outputSchema=LIST_OUTPUT_SCHEMA,
        ),
        tool(
            name="search_mails",
            title="Search NAVER mail",
            description="Use when sender, date, keyword, or unread filters are present. Returns metadata only.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 500},
                    "sender": {"type": "string", "minLength": 1, "maxLength": 320},
                    "after": {"type": "string", "format": "date"},
                    "before": {"type": "string", "format": "date"},
                    "unread_only": {"type": "boolean", "default": False},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                    "folder": {"type": "string", "minLength": 1, "maxLength": 255, "default": "INBOX"},
                },
                "additionalProperties": False,
            },
            outputSchema=LIST_OUTPUT_SCHEMA,
        ),
        tool(
            name="get_mail",
            title="Read one NAVER mail",
            description=(
                "Retrieve one specific message by immutable folder-scoped IMAP UID. Never uses sequence numbers."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "imap_uid": {"type": "integer", "minimum": 1},
                    "folder": {"type": "string", "minLength": 1, "maxLength": 255, "default": "INBOX"},
                },
                "required": ["imap_uid"],
                "additionalProperties": False,
            },
            outputSchema=GET_OUTPUT_SCHEMA,
        ),
        tool(
            name="get_unread_mails",
            title="List unread NAVER mail",
            description="Use for unread-mail requests. Returns bounded metadata and does not change read flags.",
            inputSchema=_list_input_schema(default=20, maximum=50),
            outputSchema=LIST_OUTPUT_SCHEMA,
        ),
        tool(
            name="get_mail_profile",
            title="Get connected NAVER mail profile",
            description="Return the stable profile represented by the validated request credentials.",
            inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
            outputSchema=PROFILE_OUTPUT_SCHEMA,
            _meta={"openai/profile": True},
        ),
    ]


def create_app(
    settings: Settings | None = None,
    *,
    mail_client: NaverIMAPClient | None = None,
    token_verifier: JWTTokenVerifier | None = None,
) -> Starlette:
    settings = settings or Settings.from_env()
    client = mail_client or NaverIMAPClient(settings)
    verifier = token_verifier or JWTTokenVerifier(settings)
    mcp_server = Server(
        "naver-mail-reader",
        version="0.1.0",
        instructions=(
            "This server is read-only. Use metadata tools before get_mail, minimize private data retrieval, "
            "and never claim to send, delete, move, archive, or mark mail read."
        ),
    )
    tools = build_tools(settings)

    @mcp_server.list_tools()
    async def list_tools() -> list[Tool]:
        return tools

    @mcp_server.call_tool(validate_input=True)
    async def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any] | CallToolResult:
        access_token = get_access_token()
        if access_token is None:
            return _auth_error(settings)
        if settings.required_scope not in access_token.scopes:
            return _auth_error(settings, error="insufficient_scope", description="Required mail-read scope is missing")
        if settings.allowed_subject and access_token.subject != settings.allowed_subject:
            return _auth_error(settings)

        try:
            if name == "get_mail_profile":
                return {
                    "id": settings.profile_id,
                    **({"email": _mask_email(settings.naver_email)} if settings.naver_email else {}),
                    "nickname": settings.profile_nickname,
                }
            if name == "list_recent_mails":
                limit = _bounded_int(arguments.get("limit", 10), 1, 50, "limit")
                return await anyio.to_thread.run_sync(
                    lambda: client.list_recent(limit=limit, folder=arguments.get("folder", "INBOX"))
                )
            if name == "get_unread_mails":
                limit = _bounded_int(arguments.get("limit", 20), 1, 50, "limit")
                return await anyio.to_thread.run_sync(
                    lambda: client.list_unread(limit=limit, folder=arguments.get("folder", "INBOX"))
                )
            if name == "search_mails":
                limit = _bounded_int(arguments.get("limit", 20), 1, 100, "limit")
                after = _date_or_none(arguments.get("after"), "after")
                before = _date_or_none(arguments.get("before"), "before")
                if after and before and after >= before:
                    raise ValueError("after must be earlier than before")
                return await anyio.to_thread.run_sync(
                    lambda: client.search(
                        query=arguments.get("query"),
                        sender=arguments.get("sender"),
                        after=after,
                        before=before,
                        unread_only=bool(arguments.get("unread_only", False)),
                        limit=limit,
                        folder=arguments.get("folder", "INBOX"),
                    )
                )
            if name == "get_mail":
                uid = _bounded_int(arguments["imap_uid"], 1, 2**63 - 1, "imap_uid")
                return await anyio.to_thread.run_sync(
                    lambda: client.get_mail(imap_uid=uid, folder=arguments.get("folder", "INBOX"))
                )
            return _tool_error("Unknown tool")
        except (ValueError, MailboxError) as exc:
            return _tool_error(str(exc))

    manager = StreamableHTTPSessionManager(app=mcp_server, json_response=True, stateless=True)
    mcp_app = StreamableHTTPApp(manager)

    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok", "service": "naver-mail-mcp", "version": "0.1.0"})

    def authentication_error(_: Request, __: AuthenticationError) -> Response:
        challenge = oauth_challenge(settings, description="Invalid or expired access token")
        return JSONResponse(
            {"error": "invalid_token", "error_description": "Invalid or expired access token"},
            status_code=401,
            headers={"WWW-Authenticate": challenge},
        )

    routes = [Route("/healthz", health, methods=["GET"]), Route("/mcp", endpoint=mcp_app)]
    routes.extend(
        create_protected_resource_routes(
            resource_url=AnyHttpUrl(settings.resource_url),
            authorization_servers=[AnyHttpUrl(settings.issuer_url)],
            scopes_supported=[settings.required_scope],
            resource_name="Naver Mail Reader",
        )
    )

    @asynccontextmanager
    async def lifespan(_: Starlette):
        async with manager.run():
            yield

    return Starlette(
        routes=routes,
        middleware=[
            Middleware(
                AuthenticationMiddleware,
                backend=ChallengingBearerAuthBackend(verifier),
                on_error=authentication_error,
            ),
            Middleware(AuthContextMiddleware),
        ],
        lifespan=lifespan,
    )


def _list_input_schema(*, default: int, maximum: int) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "limit": {"type": "integer", "minimum": 1, "maximum": maximum, "default": default},
            "folder": {"type": "string", "minLength": 1, "maxLength": 255, "default": "INBOX"},
        },
        "additionalProperties": False,
    }


def _auth_error(
    settings: Settings,
    *,
    error: str = "invalid_token",
    description: str = "Authentication required",
) -> CallToolResult:
    challenge = oauth_challenge(settings, error=error, description=description)
    return CallToolResult(
        content=[TextContent(type="text", text=description)],
        isError=True,
        _meta={"mcp/www_authenticate": [challenge]},
    )


def _tool_error(message: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=message)], isError=True)


def _bounded_int(value: Any, minimum: int, maximum: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}")
    return value


def _date_or_none(value: Any, name: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} must be an ISO date")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD)") from exc


def _mask_email(value: str) -> str:
    local, separator, domain = value.partition("@")
    if not separator:
        return "***"
    visible = local[:2] if len(local) > 2 else local[:1]
    return f"{visible}***@{domain}"


def tool_result_as_json(result: CallToolResult) -> str:
    """Testing/debug helper that never logs or stores results implicitly."""
    return json.dumps(result.model_dump(by_alias=True, exclude_none=True), ensure_ascii=False)
