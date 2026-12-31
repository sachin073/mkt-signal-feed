#!/usr/bin/env python3
"""Warn and block plain-text secrets before a git commit or push."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SECRET_PATTERNS = (
    ("telegram token", re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b")),
    ("API key", re.compile(r"\b(?:hf_|sk-|xai-|gsk_|AKIA)[A-Za-z0-9_-]{16,}\b")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "secret value",
        # Env style line: TELEGRAM_BOT_TOKEN=abc123...
        re.compile(
            r"^\s*(?:export\s+)?[A-Z][A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|"
            r"PASSWD|API[_-]?KEY|BEARER|PRIVATE[_-]?KEY)[A-Z0-9_]*\s*[=:]\s*"
            r"['\"]?([^\s'\"]{8,})"
        ),
    ),
    (
        "hardcoded secret",
        # Quoted value in code or config: token = "abc123..."
        re.compile(
            r"(?i)\b[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API[_-]?KEY|"
            r"BEARER|PRIVATE[_-]?KEY)[A-Z0-9_]*['\"]?\s*[=:]\s*"
            r"['\"]([^'\"]{8,})['\"]"
        ),
    ),
)
PLACEHOLDER_HINTS = (
    "replace",
    "example",
    "your-",
    "your_",
    "placeholder",
    "changeme",
    "xxxx",
    "<",
    "...",
)
LOCAL_SCAN_FILES = ("config.toml", ".env.example")
FORBIDDEN_NAMES = {
    ".env",
    "secrets.yaml",
    "secrets.yml",
    "secrets.json",
}
FORBIDDEN_SUFFIXES = (".dec.yaml", ".dec.yml", ".pem", ".key")


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


def _is_placeholder(value: str) -> bool:
    low = value.lower()
    return any(hint in low for hint in PLACEHOLDER_HINTS)


def _is_env_name(value: str) -> bool:
    """TELEGRAM_BOT_TOKEN is a name, not a secret."""
    return bool(re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", value))


def _is_test_path(path: str) -> bool:
    """Test files hold fake tokens for guardrail tests. Do not scan them."""
    clean = path.replace("\\", "/")
    return clean == "tests" or clean.startswith("tests/")


def _path_problem(path: str) -> str | None:
    name = Path(path).name
    if name == ".env.example" or name.endswith(".example"):
        return None
    if name in FORBIDDEN_NAMES or name.startswith(".env.") or name == ".env":
        return "secret or config file must not be committed"
    if name.endswith(FORBIDDEN_SUFFIXES):
        return "key or decrypted secret file must not be committed"
    return None


def _scan_text(path: str, text: str) -> list[str]:
    problems: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for label, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                value = match.group(1) if match.groups() else match.group(0)
                if _is_placeholder(value) or _is_env_name(value):
                    continue
                start = max(0, match.start() - 0)
                problems.append(
                    f"{path}:{number}: possible {label} in plain text "
                    f"({line[start:start + 12]}...)"
                )
    return problems


def _scan_local_files(scanned: set[str]) -> list[str]:
    """Scan config files that hold settings and must never hold secrets."""
    problems: list[str] = []
    for name in LOCAL_SCAN_FILES:
        if name in scanned:
            continue
        path = Path(name)
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        problems.extend(_scan_text(name, content))
    return problems


def scan_staged() -> list[str]:
    problems: list[str] = []
    scanned: set[str] = set()
    files = _git("diff", "--cached", "--name-only", "--diff-filter=ACM")
    for path in [line for line in files.splitlines() if line.strip()]:
        scanned.add(path)
        if _is_test_path(path):
            continue
        path_problem = _path_problem(path)
        if path_problem:
            problems.append(f"{path}: {path_problem}")
        try:
            content = _git("show", f":{path}")
        except subprocess.CalledProcessError:
            continue
        problems.extend(_scan_text(path, content))
    problems.extend(_scan_local_files(scanned))
    return problems


def scan_tracked() -> list[str]:
    problems: list[str] = []
    scanned: set[str] = set()
    files = _git("ls-files")
    for path in [line for line in files.splitlines() if line.strip()]:
        scanned.add(path)
        if _is_test_path(path):
            continue
        path_problem = _path_problem(path)
        if path_problem:
            problems.append(f"{path}: {path_problem}")
        full = Path(path)
        if not full.is_file():
            continue
        try:
            content = full.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        problems.extend(_scan_text(path, content))
    problems.extend(_scan_local_files(scanned))
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tracked", action="store_true", help="scan all tracked files (pre-push)"
    )
    args = parser.parse_args()
    problems = scan_tracked() if args.tracked else scan_staged()
    if not problems:
        return 0
    print("BLOCKED: possible secret in plain text.", file=sys.stderr)
    for problem in problems[:30]:
        print(f"  {problem}", file=sys.stderr)
    if len(problems) > 30:
        print(f"  ... and {len(problems) - 30} more", file=sys.stderr)
    print(
        "Remove the secret, use .env (ignored) or SOPS. "
        "To skip once: git commit --no-verify (use only after you check).",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
