"""Offline repository hygiene checks used by the pre-commit hook.

Checks the given files (or all tracked-looking files when none are given):
  * YAML files parse,
  * no private keys are committed,
  * no committed .env files,
  * no file larger than 1 MiB.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml

MAX_BYTES = 1024 * 1024
PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".nicegui",
    "recordings",  # git-ignored run outputs
    "results",
    "dist",
    "data",
}


def iter_files(args: list[str]) -> list[Path]:
    if args:
        return [Path(a) for a in args if Path(a).is_file()]
    return [
        p
        for p in Path(".").rglob("*")
        if p.is_file() and not any(part in SKIP_DIRS for part in p.parts)
    ]


def check(path: Path) -> list[str]:
    errors: list[str] = []
    if path.name == ".env" or path.name.endswith(".env.local"):
        errors.append(f"{path}: environment file must not be committed")
    if path.stat().st_size > MAX_BYTES and path.suffix != ".lock":
        errors.append(f"{path}: larger than 1 MiB")
    if path.suffix in {".yaml", ".yml"}:
        try:
            with path.open() as fh:
                list(yaml.safe_load_all(fh))
        except yaml.YAMLError as exc:
            errors.append(f"{path}: invalid YAML ({exc})")
    if path.suffix not in {".png", ".jpg", ".pdf", ".zip", ".tar", ".gz"}:
        try:
            text = path.read_text(errors="ignore")
        except OSError:
            return errors
        if PRIVATE_KEY.search(text):
            errors.append(f"{path}: contains a private key")
    return errors


def main(argv: list[str]) -> int:
    errors = [e for f in iter_files(argv) for e in check(f)]
    for err in errors:
        print(err)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
