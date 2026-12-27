#!/usr/bin/env python3
"""Sandbox entrypoint: validate PREDICTED.json and copy to output dir."""
import json
import os
import re
import shutil
import sys
from pathlib import Path

MAKEFUN_BOT_DIR = Path(os.environ.get("MAKEFUN_BOT_DIR", "/home/hatch/workspace/makefun-bounties/predicted-perps-week-01-r1"))
MAKEFUN_OUTPUT_DIR = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "output"))

ID_PATTERN = re.compile(r"^mf1:[a-z2-7]{40}$")

def validate(input_path: Path) -> None:
    with open(input_path, "r") as f:
        data = json.load(f)

    # Validate top-level "handle"
    handle = data.get("handle")
    if handle != "asep-perp-steady":
        sys.exit(f"FAIL: handle must be 'asep-perp-steady', got {handle!r}")

    # Validate top-level "order" object
    order = data.get("order")
    if not isinstance(order, dict):
        sys.exit("FAIL: top-level 'order' must be an object")

    # Validate top-level "receipt" object
    receipt = data.get("receipt")
    if not isinstance(receipt, dict):
        sys.exit("FAIL: top-level 'receipt' must be an object")

    # Validate order.client_order_id
    order_id = order.get("client_order_id")
    if not isinstance(order_id, str) or not ID_PATTERN.match(order_id):
        sys.exit(f"FAIL: order.client_order_id must match {ID_PATTERN.pattern}, got {order_id!r}")

    # Validate receipt.client_order_id matches order.client_order_id
    receipt_id = receipt.get("client_order_id")
    if receipt_id != order_id:
        sys.exit(f"FAIL: receipt.client_order_id {receipt_id!r} != order {order_id!r}")

    # Validate receipt.signature is a non-empty string
    sig = receipt.get("signature")
    if not isinstance(sig, str) or not sig.strip():
        sys.exit(f"FAIL: receipt.signature must be a non-empty string, got {sig!r}")

    print("PASS: PREDICTED.json valid")

def main() -> None:
    input_path = MAKEFUN_BOT_DIR / "PREDICTED.json"
    validate(input_path)

    # Determine output path (repo-local fallback if env var not absolute)
    output_dir = MAKEFUN_OUTPUT_DIR
    if not output_dir.is_absolute():
        output_dir = MAKEFUN_BOT_DIR / output_dir

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "PREDICTED.json"
    shutil.copy2(input_path, output_path)
    print(f"Copied to {output_path}")

if __name__ == "__main__":
    main()
