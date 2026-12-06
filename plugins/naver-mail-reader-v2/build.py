"""Build a private plugin ZIP from the public template without network access."""

import argparse
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
PLACEHOLDER = "https://mcp.example.invalid/mcp"
LABEL = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
ENDPOINT = re.compile(
    rf"https://((?:{LABEL}\.)+[A-Za-z]{{2,63}})(?::([0-9]{{1,5}}))?/mcp"
)


def build(endpoint: str, output: Path) -> None:
    match = ENDPOINT.fullmatch(endpoint)
    if (
        not match
        or len(match[1]) > 253
        or match[1].lower().endswith(".invalid")
        or not 1 <= int(match[2] or 443) <= 65535
    ):
        raise ValueError(
            "Expected https://HOST[:PORT]/mcp with a DNS hostname and no credentials, query or fragment."
        )
    config = json.loads((ROOT / "mcp.json").read_text(encoding="utf-8"))
    server = config["mcpServers"]["naver-mail-v2"]
    auth = server["extensions"]["com.openai"]["auth"]
    if server["url"] != PLACEHOLDER or auth["resource"] != PLACEHOLDER:
        raise ValueError(
            "Restore the public endpoint placeholders in mcp.json before building."
        )
    server["url"] = auth["resource"] = endpoint
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "x", ZIP_DEFLATED) as archive:
        for name in ("plugin.json", "skills/naver-mail-reader-v2/SKILL.md"):
            archive.write(ROOT / name, name)
        archive.writestr(
            "mcp.json", json.dumps(config, ensure_ascii=False, indent=2) + "\n"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("endpoint", metavar="HTTPS_MCP_URL")
    args = parser.parse_args()
    target = ROOT / "dist" / "naver-mail-reader-v2.zip"
    try:
        build(args.endpoint, target)
    except (ValueError, FileExistsError) as exc:
        parser.error(str(exc))
    print(target)
