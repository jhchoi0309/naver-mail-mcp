# NAVER Mail Reader V2

Build the private, read-only ChatGPT plugin from this directory with Python 3.12.
The checked-in `mcp.json` uses an intentionally unusable host. Replace the example
argument below with your own trusted MCP endpoint. Keep the URL free of credentials,
query parameters and fragments.

```sh
python -m unittest -v test_build
python build.py https://mail.example.org/mcp
```

The builder writes `dist/naver-mail-reader-v2.zip` and refuses to overwrite it.
Keep the ZIP private because it contains your deployment URL. The build leaves
the template unchanged and makes no network requests.

The MCP URL and OAuth resource must match. The plugin requests `naver-mail.read`
and `offline_access` using CIMD. Configure the authorization server for the
ChatGPT client and callback shown during connection. Keep all credentials out of
the plugin. Verify a bounded INBOX read, then confirm a successful refresh and
another read after access-token expiry.
