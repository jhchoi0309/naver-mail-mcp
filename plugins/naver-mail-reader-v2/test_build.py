import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from build import PLACEHOLDER, ROOT, build


class BuildTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.output = Path(tmp.name) / "plugin.zip"

    def test_package_contents_and_oauth(self):
        endpoint = "https://mail.example.org:8443/mcp"
        build(endpoint, self.output)
        with ZipFile(self.output) as package:
            files = ["plugin.json", "skills/naver-mail-reader-v2/SKILL.md"]
            self.assertCountEqual(package.namelist(), [*files, "mcp.json"])
            for name in files:
                self.assertEqual(package.read(name), (ROOT / name).read_bytes())
            server = json.loads(package.read("mcp.json"))["mcpServers"]["naver-mail-v2"]
            auth = server["extensions"]["com.openai"]["auth"]
            self.assertEqual(server["url"], endpoint)
            self.assertEqual(auth["resource"], endpoint)
            self.assertEqual(auth["type"], "oauth")
            self.assertEqual(auth["client"], {"mode": "cimd"})
            self.assertEqual(auth["baseScopes"], ["naver-mail.read", "offline_access"])
        with self.assertRaises(FileExistsError):
            build(endpoint, self.output)

    def test_invalid_urls_leave_no_archive(self):
        for url in [
            "",
            PLACEHOLDER,
            "http://mail.example.org/mcp",
            "https:///mcp",
            "https://user:pass" + "@mail.example.org/mcp",
            "https://mail.example.org/mcp?x=1",
            "https://mail.example.org/mcp#",
            "https://mail.example.org/mcp\n",
            "https://mail.example.org:65536/mcp",
            "https://mail.example.org:0/mcp",
            "https://mail.example.org/mcp/extra",
            "https://mail..example.org/mcp",
        ]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                build(url, self.output)
            self.assertFalse(self.output.exists())
