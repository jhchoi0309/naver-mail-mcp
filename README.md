# Naver Mail Reader MCP

A production-oriented, read-only MCP resource server for searching and reading one private NAVER Mail account from ChatGPT. It uses NAVER IMAP over TLS and is designed for stateless Google Cloud Run deployment.

## Security model

```text
ChatGPT -> OAuth 2.1 access token -> Cloud Run /mcp -> NAVER IMAP (read-only)
                         |                                  |
             established authorization server       app password only
                         |                                  |
                  Google sign-in              Google Secret Manager
```

- The Cloud Run endpoint is network-public only so ChatGPT can reach it. Every mail tool independently requires and validates OAuth.
- An established authorization server (for example, Auth0) performs OAuth 2.1 authorization-code + PKCE and may use Google as the identity provider. A Google ID/access token is **not** accepted directly as this MCP's token.
- JWTs are verified using the provider's JWKS, exact issuer, audience/resource, `exp`, `nbf`, required scope, and an allowlisted stable subject.
- NAVER's ordinary account password is never used. Production requires a NAVER application password and email address injected from Secret Manager.
- Every mailbox open uses IMAP `EXAMINE` semantics (`select(..., readonly=True)`). All message access uses UID commands and `BODY.PEEK`; there is no SMTP, `STORE`, `MOVE`, or `EXPUNGE` code.
- Full-message transfer is capped (default 512 KiB), body output is capped (default 100,000 characters), and attachments are not separately downloaded.
- Message bodies and tool results are not logged. Uvicorn access logging is disabled.

## Tools

| Tool | Purpose | Default / maximum |
|---|---|---|
| `list_recent_mails` | Recent metadata in reverse chronological order | 10 / 50 |
| `search_mails` | Server-side keyword, sender, date, and unread filtering | 20 / 100 |
| `get_mail` | One body by folder-scoped `imap_uid` | bounded body |
| `get_unread_mails` | Unread metadata without changing flags | 20 / 50 |
| `get_mail_profile` | Stable opaque connected-profile identity | empty input |

All descriptors include explicit input/output schemas, `readOnlyHint=true`, `destructiveHint=false`, `openWorldHint=false`, and OAuth security schemes both at the top level and in the OpenAI compatibility `_meta` mirror. Unauthenticated tool calls return `_meta["mcp/www_authenticate"]` so ChatGPT can start account linking. Initialization and tool discovery remain public for mixed-auth Developer Mode discovery; mail data never does.

## Local development

Python 3.12 is required.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.lock
cp .env.example .env
pytest --cov=app
ruff check .
```

`requirements.txt` and `requirements-dev.txt` state direct dependency policy. The generated lock files pin the complete runtime and test dependency graphs; refresh them with `uv pip compile` after deliberate dependency updates.

Export the non-secret development variables before starting. Do not put real credentials in shell history. Unit and protocol tests require no real mailbox or OAuth credentials.

```bash
python -m app.main
```

Endpoints:

- MCP: `http://localhost:8080/mcp`
- Health: `http://localhost:8080/healthz`
- RFC 9728 metadata: `http://localhost:8080/.well-known/oauth-protected-resource/mcp`

## NAVER prerequisites

NAVER's current policy requires two-step verification and an application password for external POP3/IMAP/SMTP access. In NAVER Mail settings, enable IMAP/SMTP, then create an application password in the NAVER account security settings. The production defaults are `imap.naver.com`, port `993`, TLS.

Never paste the application password into ChatGPT, a terminal command, source code, `.env.example`, GitHub, or deployment YAML. Create the `naver-mail-email` and `naver-mail-app-password` secret containers, then add their values directly in the Google Cloud Secret Manager console.

## OAuth provider configuration

Configure an established MCP-compatible authorization server rather than implementing one here. It must:

1. publish RFC 8414 or OpenID Connect discovery metadata;
2. support authorization code with PKCE `S256`;
3. support CIMD, DCR, or a pre-registered ChatGPT OAuth client;
4. preserve/echo the MCP `resource` parameter and mint an access token whose audience is the exact `MCP_RESOURCE_URL`;
5. issue the `naver-mail.read` scope;
6. restrict Google sign-in to the approved user;
7. expose a JWKS URL used by this resource server.

Set `ALLOWED_OAUTH_SUBJECT` to the stable provider subject, not an email address. Set `MAIL_PROFILE_ID` once to an opaque random value beginning with `prf_`; keep it unchanged across token refresh, reconnection, and email/display-name changes.

## Google Cloud Run deployment

Recommended region: `asia-northeast3` (Seoul). The service is configured for a low-traffic personal workload: 1 vCPU, 512 MiB, min instances 0, max instances 2, concurrency 20, and a 60-second request timeout.

1. Install and authenticate the Google Cloud CLI using the official browser flow.
2. Run `scripts/bootstrap-gcp.sh PROJECT_ID` to enable only the required APIs, create the dedicated runtime service account, and create empty Secret Manager containers.
3. In the Google Cloud console, add secret values directly to `naver-mail-email` and `naver-mail-app-password`.
4. Configure the external OAuth provider and obtain its issuer, JWKS URL, audience, and stable allowed subject.
5. Run `scripts/deploy.sh PROJECT_ID` with the documented non-secret environment variables.

The script never accepts secret values. It grants the runtime identity access only to the two named secrets. Cloud Run permits unauthenticated network ingress because ChatGPT cannot use Google Cloud IAM; OAuth authorization is enforced inside each mail tool.

## GitHub continuous deployment

The initial repository must remain private. After the first verified deployment, use Cloud Run **Source > Connect to repo** and choose Cloud Build or Developer Connect with the official GitHub App. Select the private repository, branch `^main$`, and Dockerfile build type. This is an interactive GitHub/Google authorization step and must be completed in the official UI.

`cloudbuild.yaml` is included for an official Cloud Build trigger. Its deploy step updates only the image; the service's existing runtime identity, secrets, OAuth configuration, and scaling settings remain attached.

## ChatGPT connection

After production verification:

1. Enable ChatGPT Developer Mode.
2. Add the exact HTTPS `https://...run.app/mcp` endpoint.
3. Complete the official OAuth account-linking flow.
4. Confirm all five tools are discovered and `get_mail_profile` identifies the intended account.
5. Test metadata tools before `get_mail`, then package the verified technical connection through Plugin Creator as a private plugin.

Do not provide NAVER, Google, GitHub, or OAuth credentials in chat.

## Known limitations

- v0.1 is intentionally read-only and cannot send, reply, delete, move, archive, or change flags.
- IMAP UIDs are stable only within their folder; always retain `folder` with `imap_uid`.
- Search behavior follows NAVER's IMAP search implementation. Very large messages are partially fetched, so attachment metadata after the byte cap may be incomplete.
- Token revocation is enforced through short token lifetime/provider policy; this server validates signed JWTs locally and does not perform token introspection.

## Authoritative references

- [OpenAI plugin authentication](https://developers.openai.com/plugins/build/auth)
- [MCP authorization specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
- [Official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
- [NAVER IMAP/SMTP help](https://help.naver.com/service/30029/contents/21344)
- [Cloud Run Secret Manager integration](https://cloud.google.com/run/docs/configuring/services/secrets)
- [Cloud Run continuous deployment](https://cloud.google.com/run/docs/continuous-deployment)
