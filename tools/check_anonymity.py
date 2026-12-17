"""Scan the repository (and recordings) for things that must not appear in
an anonymous submission artifact.

uv run python tools/check_anonymity.py                       # tracked files
uv run python tools/check_anonymity.py --recordings recordings

Checks: terms listed in ``.anonymity-terms`` (one per line, case-insensitive;
the file is git-ignored so the terms themselves are never published),
private IPv4 addresses and e-mail addresses (except example/invalid
domains). Exit code 1 when something is found.
"""

from __future__ import annotations

import argparse
import ipaddress
import re
import subprocess
import sys
from pathlib import Path

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
IPV4 = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
ALLOWED_EMAIL_DOMAINS = ("example.invalid", "example.com", "example.org", "anthropic.com")
SKIP_SUFFIXES = {".png", ".jpg", ".pdf", ".lock", ".sqlite"}


def tracked_files(root: Path) -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files"], cwd=root, capture_output=True, text=True, check=True
    ).stdout
    return [root / line for line in out.splitlines() if line]


def load_terms(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [
        t.strip()
        for t in path.read_text(encoding="utf-8").splitlines()
        if t.strip() and not t.startswith("#")
    ]


def scan(path: Path, terms: list[str]) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return []
    findings = []
    lowered = [t.lower() for t in terms]
    for n, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        for t, tl in zip(terms, lowered, strict=True):
            if tl in low:
                findings.append(f"{path}:{n}: term {t!r}")
        for m in IPV4.finditer(line):
            try:
                ip = ipaddress.IPv4Address(m.group(1))
            except ValueError:
                continue
            if ip.is_private and not ip.is_loopback and str(ip) != "0.0.0.0":
                findings.append(f"{path}:{n}: private address {ip}")
        for m in EMAIL.finditer(line):
            if not m.group(1).lower().endswith(ALLOWED_EMAIL_DOMAINS):
                findings.append(f"{path}:{n}: e-mail {m.group(0)}")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--terms", default=".anonymity-terms")
    parser.add_argument("--recordings", help="also scan *.jsonl in this directory")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    terms = load_terms(root / args.terms)
    files = [p for p in tracked_files(root) if p.suffix not in SKIP_SUFFIXES]
    if args.recordings:
        files += sorted(Path(args.recordings).glob("*.jsonl"))
    findings = [f for p in files for f in scan(p, terms)]
    for f in findings:
        print(f)
    print(
        f"{len(files)} files, {len(terms)} term(s) from {args.terms}: "
        f"{'clean' if not findings else f'{len(findings)} finding(s)'}"
    )
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
