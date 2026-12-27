#!/usr/bin/env python3
"""Sandbox entrypoint: validate PREDICTED.json and copy it to /output.

The live trading bot is bot.py and runs on the entrant's own machine;
nothing here trades, and the sandbox has no network or secrets.
"""
import json
import os
import re
import shutil
import sys
from pathlib import Path

NONCE_RE = re.compile(r"^mf1:[a-z2-7]{40}$")


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    if not src.exists():  # local run from the repo root
        src = Path(__file__).resolve().parent / "PREDICTED.json"
    doc = json.loads(src.read_text(encoding="utf-8"))
    handle = doc.get("handle")
    order = doc.get("order") or {}
    receipt = doc.get("receipt") or {}
    if not handle:
        raise SystemExit("PREDICTED.json: missing handle")
    if not NONCE_RE.match(str(order.get("client_order_id", ""))):
        raise SystemExit("PREDICTED.json: bind nonce malformed")
    if not receipt.get("signature"):
        raise SystemExit("PREDICTED.json: receipt unsigned")
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, out_dir / "PREDICTED.json")
    print(f"PREDICTED.json for @{handle} copied to {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
