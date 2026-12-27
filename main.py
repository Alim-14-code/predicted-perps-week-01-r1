import os
import json
import sys
import pathlib
import re

def validate_predicted(data: dict) -> None:
    # Validate handle format: mf1:<40 base32 chars>
    handle = data.get("handle", "")
    if not isinstance(handle, str) or not handle.startswith("mf1:"):
        raise ValueError("Invalid handle prefix")
    suffix = handle.split(":", 1)[1]
    if len(suffix) != 40 or not re.fullmatch(r"[A-Z2-7]+", suffix):
        raise ValueError("Handle must contain 40 base32 characters after mf1:")
    # Validate receipt.signature exists
    receipt = data.get("receipt", {})
    if not isinstance(receipt, dict) or "signature" not in receipt:
        raise ValueError("Missing receipt.signature")

def main() -> None:
    repo_root = pathlib.Path(__file__).resolve().parent
    src_path = repo_root / "PREDICTED.json"
    if not src_path.is_file():
        print("PREDICTED.json not found", file=sys.stderr)
        sys.exit(1)
    try:
        with src_path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"Failed to parse PREDICTED.json: {e}", file=sys.stderr)
        sys.exit(1)
    try:
        validate_predicted(data)
    except ValueError as e:
        print(f"Validation error: {e}", file=sys.stderr)
        sys.exit(1)
    # Determine output directory
    out_dir = os.getenv("MAKEFUN_OUTPUT_DIR") or os.getenv("MAKEFUN_BOT_DIR") or str(repo_root / "output")
    out_path = pathlib.Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    dst = out_path / "PREDICTED.json"
    dst.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Copied validated PREDICTED.json to {dst}")

if __name__ == "__main__":
    main()
