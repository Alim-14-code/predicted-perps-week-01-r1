#!/usr/bin/env python3
"""
Asep Perp Steady — live crypto perps bot.
Usage:
  bot.py dry-run   (default, no CT_API_KEY needed)
  bot.py --live    (requires CT_API_KEY, RACE_COMMIT8)
  bot.py --close   (flatten all positions; requires CT_API_KEY, RACE_COMMIT8)
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
CT_API_KEY     = os.environ.get("CT_API_KEY", "")
RACE_COMMIT8   = os.environ.get("RACE_COMMIT8", "00000000")
BASE_URL       = "https://api.predicted.gg"

# Instruments (crypto perps only)
INSTRUMENTS = {
    "BTC-PERP.HYPERLIQUID": {
        "hl_symbol": "BTC",   # Hyperliquid spot-perp uses same base
        "leg_pct": 0.030,     # 3.0 % of equity per leg cap
        "asset_class": "crypto",
    },
    "ETH-PERP.HYPERLIQUID": {
        "hl_symbol": "ETH",
        "leg_pct": 0.025,     # 2.5 %
        "asset_class": "crypto",
    },
    "SOL-PERP.HYPERLIQUID": {
        "hl_symbol": "SOL",
        "leg_pct": 0.020,     # 2.0 %
        "asset_class": "crypto",
    },
}

GROSS_CAP         = 0.075    # 7.5 % hard gross cap
DRIFT_THRESHOLD   = 250.0    # USD rebalance trigger
MIN_ORDER_USD     = 300.0     # minimum order notional
STOP_EQUITY_REDUCE = 99_700.0
STOP_EQUITY_CLOSE  = 99_400.0

# Momentum params
DEADBAND       = 0.004
TANH_SCALE     = 0.03
GAMMA          = 10          # for MPPM scoring reference

SEQ_FILE       = Path(os.environ.get("SEQ_FILE", "order_sequence.json"))

# ---------------------------------------------------------------------------
# Helpers: curl subprocess (proxy-safe)
# ---------------------------------------------------------------------------

def curl_get(path: str) -> Dict[str, Any]:
    url = f"{BASE_URL}{path}"
    cmd = ["curl", "-s", "-X", "GET", "-H", f"Authorization: Bearer {CT_API_KEY}", url]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        sys.exit(f"curl GET {url} failed: {result.stderr}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        sys.exit(f"Non-JSON response from GET {url}: {result.stdout[:200]}")

def curl_post(path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    url = f"{BASE_URL}{path}"
    payload = json.dumps(body)
    headers = [
        "-H", f"Authorization: Bearer {CT_API_KEY}",
        "-H", "Content-Type: application/json",
    ]
    cmd = ["curl", "-s", "-X", "POST", "-H", f"Authorization: Bearer {CT_API_KEY}",
           "-H", "Content-Type: application/json", "-d", payload, url]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        sys.exit(f"curl POST {url} failed: {result.stderr}")
    try:
        resp = json.loads(result.stdout)
    except json.JSONDecodeError:
        sys.exit(f"Non-JSON response from POST {url}: {result.stdout[:200]}")
    if not resp.get("success", True) and resp.get("error"):
        print(f"WARN: order failed: {resp['error']}", file=sys.stderr)
    return resp

# ---------------------------------------------------------------------------
# Sequence persistence for client_order_id
# ---------------------------------------------------------------------------

def _load_seq() -> int:
    if SEQ_FILE.exists():
        try:
            with open(SEQ_FILE, "r") as f:
                return json.load(f).get("seq", 1)
        except (json.JSONDecodeError, OSError):
            pass
    return 1

def _save_seq(n: int) -> None:
    with open(SEQ_FILE, "w") as f:
        json.dump({"seq": n}, f)

def next_client_order_id() -> str:
    n   = _load_seq()
    cid = f"mf1.{RACE_COMMIT8}.{n}"
    _save_seq(n + 1)
    return cid

# ---------------------------------------------------------------------------
# Hyperliquid candle fetch (public, no auth)
# ---------------------------------------------------------------------------

def fetch_hl_candles(symbol: str, interval: str = "1h", limit: int = 80) -> List[Dict[str, Any]]:
    """Fetch public candles from Hyperliquid info API (newest-first)."""
    url = "https://api.hyperliquid.xyz/info"
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - 3600_000 * limit  # ~limit hours back
    payload = json.dumps({
        "type": "candleSnapshot",
        "req": {
            "coin": symbol,
            "interval": interval,
            "startTime": start_ms,
            "endTime": now_ms,
            "limit": limit,
        }
    })
    cmd = ["curl", "-s", "-X", "POST", "-H", "Content-Type: application/json",
           "-d", payload, url]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        return []
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = data.get("data", [])
    if isinstance(data, list):
        # Hyperliquid returns oldest-first; normalize to newest-first.
        return sorted(data, key=lambda c: c.get("t", 0), reverse=True)
    return []

# ---------------------------------------------------------------------------
# Momentum calculation: blended 24h / 72h return
# ---------------------------------------------------------------------------

def blended_return(candles: List[Dict[str, Any]]) -> Optional[float]:
    """
    Blend 24h and 72h simple returns using available candles.
    candles: newest-first (as returned by Hyperliquid).
    Returns blended return fraction, or None if insufficient data.
    """
    if len(candles) < 3:
        return None

    def _window_return(window_hours: int) -> Optional[float]:
        # approximate number of 1h bars in window
        n = window_hours
        if len(candles) < n + 1:
            return None
        latest  = candles[0]
        earlier = candles[n]
        p_new   = float(latest.get("c", 0) or 0)
        p_old   = float(earlier.get("c", 0) or 0)
        if p_old == 0:
            return None
        return (p_new - p_old) / p_old

    ret24 = _window_return(24)
    ret72 = _window_return(72)
    if ret24 is None and ret72 is None:
        return None
    if ret24 is None:
        return ret72
    if ret72 is None:
        return ret24
    # equal-weight blend
    return 0.5 * ret24 + 0.5 * ret72

# ---------------------------------------------------------------------------
# Signal generation with deadband + tanh saturation
# ---------------------------------------------------------------------------

def momentum_signal(ret: float) -> Tuple[str, float]:
    """
    Convert blended return to a position signal.
    - deadband 0.004: if |ret| <= deadband → flat
    - tanh saturation scale 0.03: signal ∈ (-1, 1) compressed
    Returns (side, signal_strength) where side is 'buy'/'sell'/'flat'.
    """
    drift = ret - 0.0  # centre drift
    if abs(drift) <= DEADBAND:
        return "flat", 0.0
    # tanh saturation
    raw = math.tanh(drift / TANH_SCALE)
    if raw > 0:
        return "buy", raw
    else:
        return "sell", abs(raw)

# ---------------------------------------------------------------------------
# Equity & positions (live or dry-run)
# ---------------------------------------------------------------------------

def get_equity_and_positions() -> Tuple[float, List[Dict[str, Any]]]:
    if not CT_API_KEY:
        return 100_000.0, []

    acct  = curl_get("/v1/account")
    equity = float(acct.get("equity", 100_000.0))
    positions_resp = curl_get("/v1/positions")
    positions = positions_resp.get("items", positions_resp.get("positions", []))
    return equity, positions

# ---------------------------------------------------------------------------
# Position state helpers
# ---------------------------------------------------------------------------

def current_position(positions: List[Dict[str, Any]], symbol: str) -> Optional[Dict[str, Any]]:
    for p in positions:
        if p.get("symbol") == symbol:
            return p
    return None

def position_direction(pos: Optional[Dict[str, Any]]) -> str:
    if pos is None:
        return "flat"
    qty = float(pos.get("qty", 0))
    if qty > 0:
        return "long"
    elif qty < 0:
        return "short"
    return "flat"

def position_usd_value(pos: Optional[Dict[str, Any]], price: float) -> float:
    if pos is None:
        return 0.0
    return abs(float(pos.get("qty", 0)) * price)

# ---------------------------------------------------------------------------
# Sizing: MPPM-style with gamma=10 variance penalty
# ---------------------------------------------------------------------------

def target_notional(
    equity: float,
    leg_pct: float,
    gross_cap: float,
    signal_strength: float,
    current_dir: str,
    target_dir: str,
) -> Tuple[float, str]:
    """
    Compute target notional and whether to increase/reduce/hold.
    Returns (target_notional, action) where action in {increase, reduce, hold}.
    """
    if target_dir == "flat":
        return 0.0, "close"

    leg_cap      = equity * leg_pct
    gross_max    = equity * gross_cap

    if current_dir == "flat":
        # New position, sized by signal
        target = leg_cap * signal_strength
        action = "increase"
    elif current_dir == target_dir:
        # Same direction — maybe increase to leg cap (scaled by signal)
        target = leg_cap * signal_strength
        action = "increase" if target > 0 else "hold"
    else:
        # Opposite direction — close and reverse
        target = leg_cap * signal_strength
        action = "increase"

    # Clamp to gross cap
    if target > gross_max:
        target = gross_max

    return target, action

# ---------------------------------------------------------------------------
# Order construction helpers
# ---------------------------------------------------------------------------

def build_order(
    symbol: str,
    asset_class: str,
    side: str,
    client_order_id: str,
    notional_usd: Optional[float] = None,
    qty: Optional[float] = None,
) -> Dict[str, Any]:
    """Build a market GTC order body."""
    body: Dict[str, Any] = {
        "symbol":        symbol,
        "asset_class":   asset_class,
        "side":          side,
        "type":          "market",
        "time_in_force": "gtc",
        "client_order_id": client_order_id,
    }
    if notional_usd is not None:
        body["notional"] = f"{notional_usd:.2f}"
    elif qty is not None:
        body["qty"] = f"{math.floor(qty * 1_000_000) / 1_000_000:.6f}"  # 6 dp floor, string
    return body

# ---------------------------------------------------------------------------
# Main trading logic
# ---------------------------------------------------------------------------

def run(
    mode: str,          # "dry-run" | "live" | "close"
    equity: float,
    positions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Evaluate instruments, decide targets, return list of order dicts to send.
    In dry-run / live mode, fetches prices and computes momentum.
    In close mode, returns close-all orders.
    """
    orders: List[Dict[str, Any]] = []

    if mode == "close":
        for sym, info in INSTRUMENTS.items():
            pos = current_position(positions, sym)
            if pos and float(pos.get("qty", 0)) != 0:
                qty = abs(float(pos.get("qty", 0)))
                direction = position_direction(pos)
                side = "sell" if direction == "long" else "buy"
                orders.append(build_order(
                    symbol=sym,
                    asset_class=info["asset_class"],
                    side=side,
                    client_order_id=next_client_order_id(),
                    qty=qty,
                ))
        return orders

    # --- momentum mode ---
    targets: Dict[str, Dict[str, Any]] = {}

    for sym, info in INSTRUMENTS.items():
        hl_sym = info["hl_symbol"]
        candles = fetch_hl_candles(hl_sym, interval="1h", limit=80)
        ret = blended_return(candles)

        if ret is None:
            print(f"[{sym}] insufficient candle data, skipping", file=sys.stderr)
            continue

        signal_dir, signal_str = momentum_signal(ret)
        pos = current_position(positions, sym)

        # Estimate price from latest candle close
        price = float(candles[0].get("c", 0) or 0) if candles else 0.0

        current_dir = position_direction(pos)
        pos_usd = position_usd_value(pos, price)

        target_notl, action = target_notional(
            equity=equity,
            leg_pct=info["leg_pct"],
            gross_cap=GROSS_CAP,
            signal_strength=signal_str,
            current_dir=current_dir,
            target_dir=signal_dir,
        )

        # Apply drift threshold for rebalances
        if action == "increase" and abs(pos_usd - target_notl) < DRIFT_THRESHOLD:
            action = "hold"

        # Enforce minimum order (never block a close/flat exit)
        if action == "increase" and target_notl < MIN_ORDER_USD:
            action = "hold"

        # Hard stops
        if equity < STOP_EQUITY_CLOSE:
            action = "close"
        elif equity < STOP_EQUITY_REDUCE and action == "increase":
            action = "hold"

        targets[sym] = {
            "ret": ret,
            "signal_dir": signal_dir,
            "signal_str": signal_str,
            "price": price,
            "current_dir": current_dir,
            "pos_usd": pos_usd,
            "target_notl": target_notl,
            "action": action,
        }

    # Compute gross notional for cap assertion
    planned_gross = sum(
        t["target_notl"]
        for t in targets.values()
        if t["action"] in ("increase", "hold") and t["signal_dir"] != "flat"
    )

    assert planned_gross <= equity * GROSS_CAP, (
        f"Planned gross {planned_gross:.2f} exceeds cap {equity * GROSS_CAP:.2f}"
    )

    # Print summary
    print(f"\n{'='*60}")
    print(f"Equity: ${equity:,.2f}  |  Mode: {mode}")
    print(f"Planned gross notional: ${planned_gross:,.2f}  ({planned_gross/equity*100:.2f}% of equity)")
    print(f"Hard stops: reduce <${STOP_EQUITY_REDUCE:,.0f}, close <${STOP_EQUITY_CLOSE:,.0f}")
    print(f"{'='*60}")
    print(f"{'Symbol':<28} {'Dir':>4} {'Ret%':>7} {'Signal':>6} {'Pos USD':>10} {'Target':>10} {'Action':>8}")
    print("-"*60)

    for sym, t in targets.items():
        if not t:
            continue
        print(f"{sym:<28} {t['current_dir']:>4} {t['ret']*100:>+6.2f}% "
              f"{t['signal_dir']:>6} ${t['pos_usd']:>9,.0f} "
              f"${t['target_notl']:>9,.0f} {t['action']:>8}")
    print("-"*60)

    # Build orders
    for sym, t in targets.items():
        if not t or t["action"] == "hold":
            continue

        info = INSTRUMENTS[sym]
        pos  = current_position(positions, sym)
        current_dir = t["current_dir"]
        target_notl = t["target_notl"]
        price = t["price"]

        if t["action"] == "close" or t["signal_dir"] == "flat":
            # Close existing
            if pos and float(pos.get("qty", 0)) != 0:
                qty = abs(float(pos.get("qty", 0)))
                side = "sell" if current_dir == "long" else "buy"
                orders.append(build_order(
                    symbol=sym,
                    asset_class=info["asset_class"],
                    side=side,
                    client_order_id=next_client_order_id(),
                    qty=qty,
                ))
        elif t["action"] == "increase":
            if current_dir == "flat":
                # Open new
                orders.append(build_order(
                    symbol=sym,
                    asset_class=info["asset_class"],
                    side=t["signal_dir"],
                    client_order_id=next_client_order_id(),
                    notional_usd=target_notl,
                ))
            elif current_dir == t["signal_dir"]:
                # Resize by the delta only, never the full target again.
                delta = target_notl - t["pos_usd"]
                if delta > DRIFT_THRESHOLD:
                    orders.append(build_order(
                        symbol=sym,
                        asset_class=info["asset_class"],
                        side=t["signal_dir"],
                        client_order_id=next_client_order_id(),
                        notional_usd=delta,
                    ))
                elif delta < -DRIFT_THRESHOLD and price > 0:
                    orders.append(build_order(
                        symbol=sym,
                        asset_class=info["asset_class"],
                        side="sell" if current_dir == "long" else "buy",
                        client_order_id=next_client_order_id(),
                        qty=abs(delta) / price,
                    ))
            else:
                # Reverse: close then open
                qty = abs(float(pos.get("qty", 0)))
                orders.append(build_order(
                    symbol=sym, asset_class=info["asset_class"],
                    side="sell" if current_dir == "long" else "buy",
                    client_order_id=next_client_order_id(),
                    qty=qty,
                ))
                orders.append(build_order(
                    symbol=sym,
                    asset_class=info["asset_class"],
                    side=t["signal_dir"],
                    client_order_id=next_client_order_id(),
                    notional_usd=target_notl,
                ))

    return orders

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Asep Perp Steady — crypto perps bot")
    parser.add_argument("--live", action="store_true", help="Execute live trades")
    parser.add_argument("--close", action="store_true", help="Flatten all positions")
    args = parser.parse_args()

    if args.close:
        mode = "close"
    elif args.live:
        mode = "live"
    else:
        mode = "dry-run"

    if mode in ("live", "close") and not CT_API_KEY:
        sys.exit("FATAL: CT_API_KEY env var required for --live / --close")

    equity, positions = get_equity_and_positions()

    orders = run(mode=mode, equity=equity, positions=positions)

    if mode == "dry-run":
        print(f"\n[Dry-run] {len(orders)} order(s) planned (not sent):")
        for o in orders:
            print(f"  {o}")
        return

    # Live execution
    print(f"\n[Live] Submitting {len(orders)} order(s)…")
    for o in orders:
        resp = curl_post("/v1/orders", o)
        if not (resp.get('order') or {}).get('id'):
            print(f"  !! order response: {str(resp)[:300]}")
        print(f"  → {o['client_order_id']} {o['side']} {o.get('symbol')} "
              f"{o.get('notional', o.get('qty'))} → {(resp.get('order') or {}).get('id', resp.get('order_id', '?'))}")
        time.sleep(0.25)  # rate-limit guard

if __name__ == "__main__":
    main()
