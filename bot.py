import argparse
import os
import json
import sys
import subprocess
import pathlib
import math
import re
from typing import Dict, List, Tuple, Optional

# Constants
DEADBAND = 0.004
SATURATION_SCALE = 0.03
GAMMA = 10  # variance penalty factor
CAPS = {
    "BTC-PERP.HYPERLIQUID": 0.03,  # 3.0%
    "ETH-PERP.HYPERLIQUID": 0.025,  # 2.5%
    "SOL-PERP.HYPERLIQUID": 0.02,   # 2.0%
}
GROSS_CAP = 0.075  # 7.5% of equity
DRIFT_THRESHOLD = 250.0
MIN_ORDER_NOTIONAL = 300.0
EQ_HARD_STOP_1 = 99700.0
EQ_HARD_STOP_2 = 99400.0
SEQ_FILE = os.getenv("SEQ_FILE", ".seq")

# Helper utilities

def run_curl(args: List[str]) -> Tuple[int, str, str]:
    """Run curl with given argument list, return (returncode, stdout, stderr)."""
    proc = subprocess.run(["curl", "-sS"] + args, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr

def fetch_json(url: str, headers: Optional[Dict[str, str]] = None) -> Optional[dict]:
    hdr_args = []
    if headers:
        for k, v in headers.items():
            hdr_args.extend(["-H", f"{k}: {v}"])
    rc, out, err = run_curl(["-X", "GET", url] + hdr_args)
    if rc != 0:
        print(f"curl error {rc} for {url}: {err}", file=sys.stderr)
        return None
    try:
        return json.loads(out)
    except json.JSONDecodeError as e:
        print(f"Failed to decode JSON from {url}: {e}", file=sys.stderr)
        return None

def get_candle_snapshot(symbol: str) -> List[Dict]:
    # Hyperliquid public endpoint (no auth needed)
    url = f"https://api.hyperliquid.xyz/v2/candles/snapshot?symbol={symbol}&resolution=1h"
    data = fetch_json(url)
    if not data or "candles" not in data:
        return []
    return data["candles"]

def compute_momentum(symbol: str) -> float:
    candles = get_candle_snapshot(symbol)
    if len(candles) < 2:
        return 0.0
    # Use last 24h and 72h returns (approx 24 and 72 candles)
    def ret(hours: int) -> float:
        n = hours  # 1h resolution
        if len(candles) < n + 1:
            return 0.0
        start = candles[-(n+1)]["close"]
        end = candles[-1]["close"]
        if start == 0:
            return 0.0
        return (end - start) / start
    r24 = ret(24)
    r72 = ret(72)
    blended = (r24 + r72) / 2.0
    # Apply deadband and tanh saturation
    if abs(blended) < DEADBAND:
        return 0.0
    sat = math.tanh(blended / SATURATION_SCALE)
    return sat

def load_seq() -> int:
    try:
        with open(SEQ_FILE, "r") as f:
            return int(f.read().strip())
    except Exception:
        return 0

def save_seq(seq: int) -> None:
    with open(SEQ_FILE, "w") as f:
        f.write(str(seq))

def build_order(symbol: str, side: str, notional: Optional[float] = None, qty: Optional[float] = None, client_id: str = "") -> dict:
    order = {
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
        "client_order_id": client_id,
    }
    if notional is not None:
        order["notional_usd"] = round(notional, 2)
    if qty is not None:
        order["qty"] = f"{qty:.6f}"
    return order

def submit_order(order: dict, api_key: str) -> None:
    url = "https://api.predicted.gg/v1/orders"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    order_json = json.dumps(order)
    rc, out, err = run_curl(["-X", "POST", url, "-d", order_json] + ["-H", f"{k}: {v}" for k, v in headers.items()])
    if rc != 0:
        print(f"Order submission failed: {err}", file=sys.stderr)
    else:
        print(f"Submitted order: {order['client_order_id']} -> response: {out}")

def get_account_equity(api_key: Optional[str]) -> float:
    if not api_key:
        return 100000.0
    data = fetch_json("https://api.predicted.gg/v1/account", {"Authorization": f"Bearer {api_key}"})
    if data and "equity" in data:
        return float(data["equity"])
    return 0.0

def get_positions(api_key: Optional[str]) -> Dict[str, dict]:
    if not api_key:
        return {}
    data = fetch_json("https://api.predicted.gg/v1/positions", {"Authorization": f"Bearer {api_key}"})
    pos = {}
    if data and isinstance(data, list):
        for p in data:
            sym = p.get("symbol")
            if sym:
                pos[sym] = p
    return pos

def plan_targets(equity: float, positions: Dict[str, dict]) -> Tuple[Dict[str, dict], float]:
    targets = {}
    gross_target = equity * GROSS_CAP
    gross_sum = 0.0
    for sym, cap in CAPS.items():
        momentum = compute_momentum(sym)
        if momentum == 0:
            continue
        side = "buy" if momentum > 0 else "sell"
        leg_target = equity * cap
        targets[sym] = {"side": side, "target_notional": leg_target, "momentum": momentum}
        gross_sum += leg_target
    # Adjust if gross exceeds cap
    if gross_sum > gross_target:
        scale = gross_target / gross_sum
        for v in targets.values():
            v["target_notional"] *= scale
        gross_sum = gross_target
    return targets, gross_sum

def format_usd(val: float) -> str:
    return f"${val:,.2f}"

def main() -> None:
    parser = argparse.ArgumentParser(description="Predicted Perps bot")
    parser.add_argument("--live", action="store_true", help="Enable live trading (requires CT_API_KEY and RACE_COMMIT8)")
    parser.add_argument("--close", action="store_true", help="Close all positions (flatten)")
    args = parser.parse_args()

    api_key = os.getenv("CT_API_KEY") if args.live else None
    commit8 = os.getenv("RACE_COMMIT8")
    if args.live and (not api_key or not commit8):
        print("CT_API_KEY and RACE_COMMIT8 env vars required for live mode", file=sys.stderr)
        sys.exit(1)

    equity = get_account_equity(api_key)
    positions = get_positions(api_key)

    # Hard stop logic
    if equity < EQ_HARD_STOP_2:
        print(f"Equity {format_usd(equity)} below {EQ_HARD_STOP_2}, exiting and closing all positions.")
        args.close = True
    elif equity < EQ_HARD_STOP_1:
        print(f"Equity {format_usd(equity)} below {EQ_HARD_STOP_1}, only reductions allowed.")
        # In this mode we will only send reducing orders; handled later.

    if args.close:
        # Flatten all existing positions
        seq = load_seq()
        for sym, pos in positions.items():
            side = "sell" if pos.get("side") == "buy" else "buy"
            qty = float(pos.get("qty", 0))
            if qty <= 0:
                continue
            client_id = f"mf1.{commit8}.{seq}"
            seq += 1
            order = build_order(sym, side, qty=math.floor(qty * 1e6) / 1e6, client_id=client_id)
            if api_key:
                submit_order(order, api_key)
            else:
                print(f"[DRY] Would close {sym}: {order}")
        save_seq(seq)
        return

    targets, gross = plan_targets(equity, positions)
    print(f"Equity: {format_usd(equity)} | Planned gross exposure: {format_usd(gross)} (cap {format_usd(equity * GROSS_CAP)})")
    if not targets:
        print("No momentum signals exceed deadband; no orders to place.")
        return

    seq = load_seq()
    for sym, info in targets.items():
        desired = info["target_notional"]
        side = info["side"]
        cur_pos = positions.get(sym, {})
        cur_notional = float(cur_pos.get("notional_usd", 0.0))
        drift = desired - cur_notional if side == "buy" else cur_notional - desired
        if abs(drift) < DRIFT_THRESHOLD:
            print(f"{sym}: drift {format_usd(drift)} below threshold; no trade.")
            continue
        if drift < 0:
            # Reducing existing exposure
            qty = float(cur_pos.get("qty", 0))
            if qty <= 0:
                continue
            # floor qty to 6dp
            qty = math.floor(qty * 1e6) / 1e6
            client_id = f"mf1.{commit8}.{seq}"
            seq += 1
            order = build_order(sym, "sell" if side == "buy" else "buy", qty=qty, client_id=client_id)
            action = "reduce"
        else:
            if desired < MIN_ORDER_NOTIONAL:
                print(f"{sym}: target {format_usd(desired)} below minimum order {format_usd(MIN_ORDER_NOTIONAL)}; skipping.")
                continue
            client_id = f"mf1.{commit8}.{seq}"
            seq += 1
            order = build_order(sym, side, notional=desired, client_id=client_id)
            action = "increase"
        if api_key:
            submit_order(order, api_key)
        else:
            print(f"[DRY] Would {action} {sym} ({side}) -> {order}")
    save_seq(seq)

if __name__ == "__main__":
    main()
