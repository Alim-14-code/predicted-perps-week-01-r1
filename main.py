#!/usr/bin/env python3
"""
Sandbox entrypoint for predicted-perps-week-01.
Validates PREDICTED.json and copies it to the output directory.
MAKEFUN_BOT_DIR / MAKEFUN_OUTPUT_DIR env overrides; repo-local fallback.
No network, no secrets.
"""
import json
import os
import re
import shutil
import sys
import base64

REPO_DIR = os.environ.get(
    "MAKEFUN_BOT_DIR",
    os.path.dirname(os.path.abspath(__file__)),
)
OUTPUT_DIR = os.environ.get(
    "MAKEFUN_OUTPUT_DIR",
    os.path.join(REPO_DIR, "output"),
)

INPUT_PATH = os.path.join(REPO_DIR, "PREDICTED.json")
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "PREDICTED.json")

# ------------------------------------------------------------------
# Validation helpers
# ------------------------------------------------------------------

NONCE_RE = re.compile(r"^mf1:[A-Za-z2-7]{40}$")  # mf1: + 40 base32 chars


def validate_json(payload: dict) -> None:
    """Raise ValueError on any validation failure."""
    # receipt.handle
    handle = payload.get("receipt", {}).get("handle", "")
    if not isinstance(handle, str) or not handle:
        raise ValueError("receipt.handle is missing or not a non-empty string")

    # receipt.nonce: mf1:<40 base32 chars>
    nonce = payload.get("receipt", {}).get("nonce", "")
    if not NONCE_RE.match(nonce):
        raise ValueError(
            f"receipt.nonce must match pattern mf1:<40 base32 chars>, got: {nonce!r}"
        )

    # receipt.signature: must be present and look like a non-empty hex-ish string
    sig = payload.get("receipt", {}).get("signature", "")
    if not isinstance(sig, str) or len(sig) < 32:
        raise ValueError(
            f"receipt.signature is missing or too short, got: {sig!r}"
        )

    print(f"[main] PREDICTED.json validation passed")
    print(f"  handle : {handle}")
    print(f"  nonce  : {nonce}")
    print(f"  siglen : {len(sig)} chars")


def main() -> None:
    # Read input
    if not os.path.exists(INPUT_PATH):
        sys.stderr.write(f"[main] ERROR: {INPUT_PATH} not found\n")
        sys.exit(1)

    with open(INPUT_PATH, "r", encoding="utf-8") as fh:
        raw = fh.read().strip()

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"[main] ERROR: PREDICTED.json is not valid JSON: {exc}\n")
        sys.exit(1)

    # Validate
    validate_json(payload)

    # Prepare output directory
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # Copy
    shutil.copy2(INPUT_PATH, OUTPUT_PATH)
    print(f"[main] Copied PREDICTED.json -> {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
