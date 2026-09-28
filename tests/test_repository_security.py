from __future__ import annotations

from pathlib import Path


def test_env_is_ignored_and_example_has_no_values() -> None:
    root = Path(__file__).parents[1]
    gitignore = (root / ".gitignore").read_text()
    example = (root / ".env.example").read_text()
    assert ".env" in gitignore
    assert "NAVER_APP_PASSWORD=\n" in example
    assert "NAVER_EMAIL=\n" in example


def test_source_has_no_forbidden_write_operations_or_smtp() -> None:
    root = Path(__file__).parents[1] / "app"
    combined = "\n".join(path.read_text() for path in root.glob("*.py")).lower()
    assert "smtplib" not in combined
    assert 'uid("store"' not in combined
    assert 'uid("move"' not in combined
    assert ".expunge(" not in combined
    assert "readonly=true" in combined
    assert "body.peek" in combined
