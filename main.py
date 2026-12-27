#!/usr/bin/env python3
"""Sandbox entrypoint: validate PREDICTED.json and stage for output."""

import base64
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

# Env overrides
MAKEFUN_BOT_DIR = Path(os.environ.get("MAKEFUN_BOT_DIR", "."))
MAKEFUN_OUTPUT_DIR = os.environ.get(
    "MAKEFUN_OUTPUT_DIR", str(MAKEFUN_BOT_DIR / "output")
)

PREDICTED_PATH = MAKEFUN_BOT_DIR / "PREDICTED.json"

# Base32 alphabet ( Crockford's ) — uppercase, no I L O U
_B32_CHARS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_B32_RE = re.compile(r"^[A-HJ-NP-Z2-7]+$")


def _check_base32(s: str) -> bool:
    if len(s) != 40 or not _B32_RE.match(s):
        return False
    try:
        base64._b32alphabet.index(s)  # validate against stdlib alphabet
    except ValueError:
        # manual check
        for c in s:
            if c not in _B32_CHARS:
                return False
    return True


def _sha256_b32(data: bytes) -> str:
    """Return first 40 chars of base32-encoded SHA-256."""
    digest = hashlib.sha256(data).digest()
    # Use RFC 4648 base32 (uppercase with padding)
    b32 = base64.b32encode(digest).decode().rstrip("=")
    return b32[:40]


def validate(pred: dict) -> bool:
    """Validate bind receipt structure and nonce."""
    # Required top-level keys
    for key in ("handle", "nonce", "receipt"):
        if key not in pred:
            print(f"missing key: {key}", file=sys.stderr)
            return False

    # handle must be non-empty string
    handle = pred.get("handle", "")
    if not isinstance(handle, str) or not handle:
        print("handle must be non-empty string", file=sys.stderr)
        return False

    # nonce must match mf1:<40 base32>
    nonce = pred.get("nonce", "")
    if not isinstance(nonce, str) or not nonce.startswith("mf1:"):
        print("nonce must start with mf1:", file=sys.stderr)
        return False

    raw_nonce = nonce[4:]
    if not _check_base32(raw_nonce):
        print(f"nonce base32 payload not 40 valid chars: {raw_nonce}", file=sys.stderr)
        return False

    # receipt must have signature
    receipt = pred.get("receipt", {})
    if not isinstance(receipt, dict) or "signature" not in receipt:
        print("receipt missing signature", file=sys.stderr)
        return False

    sig = str(receipt["signature"])
    if not sig or len(sig) < 8:
        print("signature too short", file=sys.stderr)
        return False

    return True


def main() -> int:
    if not PREDICTED_PATH.exists():
        print(f"not found: {PREDICTED_PATH}", file=sys.stderr)
        return 1

    try:
        raw = PREDICTED_PATH.read_text(encoding="utf-8")
        pred = json.loads(raw)
    except (json.JSONDecodeError, UnicodeError) as exc:
        print(f"invalid JSON: {exc}", file=sys.stderr)
        return 1

    if not validate(pred):
        return 1

    out_dir = Path(MAKEFUN_OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "PREDICTED.json"
    shutil.copy2(PREDICTED_PATH, out_path)
    print(f"validated and staged: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
