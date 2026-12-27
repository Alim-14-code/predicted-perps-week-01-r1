#!/usr/bin/env python3
"""Asep Perp Steady — low-gross crypto perps momentum for predicted.gg.

Design target is MPPM(gamma=10), not raw return: gamma=10 applies a steep
variance penalty, so this bot keeps gross exposure tiny (<=7.5% of the
$100k paper equity across BTC/ETH/SOL perpetuals), sizes each leg by a
saturated momentum score, rebalances only on meaningful drift, and hard
stops long before drawdown can hurt the score. A prior race at ~27%
gross finished deeply negative under this metric; steady and small is
the whole strategy.

Perp symbols only (<BASE>-PERP.HYPERLIQUID, asset_class "crypto"); the
bot never sends a spot order. Every race order is tagged
mf1.<commit8>.<n> with a persisted sequence counter. Prices come from
Hyperliquid's public candle API (predicted.gg serves no quotes).
All HTTP goes through curl. Dry-run by default; --live trades, --close
flattens every perp position.

Env: CT_API_KEY (required for --live/--close), RACE_COMMIT8 (required
for --live/--close), SEQ_FILE (default ./seq.txt), PREDICTED_API_URL.
"""
import json
import math
import os
import subprocess
import sys
import time

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
HL = "https://api.hyperliquid.xyz/info"

# symbol -> max fraction of equity (gross cap = sum = 7.5%)
CAPS = {
    "BTC-PERP.HYPERLIQUID": 0.030,
    "ETH-PERP.HYPERLIQUID": 0.025,
    "SOL-PERP.HYPERLIQUID": 0.020,
}
GROSS_CAP = 0.075
DEADBAND = 0.004        # |momentum score| below this -> flat target
SCORE_SCALE = 0.03      # tanh saturation scale for the score
MIN_ORDER_USD = 300.0
DRIFT_USD = 250.0       # rebalance only past this drift
NO_NEW_RISK_BELOW = 99_700.0
CLOSE_ALL_BELOW = 99_400.0


def http_json(url, payload=None, api_key=None):
    cmd = ["curl", "-s", "-m", "30", "-H", "Content-Type: application/json"]
    if api_key:
        cmd += ["-H", f"Authorization: Bearer {api_key}"]
    if payload is not None:
        cmd += ["-X", "POST", "-d", json.dumps(payload)]
    cmd += [url, "-w", "\n%{http_code}"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=45).stdout
    text, _, code = out.rpartition("\n")
    data = json.loads(text) if text.strip() else {}
    if int(code or 0) >= 300:
        raise RuntimeError(f"{url} HTTP {code}: {str(data)[:200]}")
    return data


def momentum(coin):
    """Blended 24h/72h return from hourly Hyperliquid candles."""
    now_ms = int(time.time() * 1000)
    candles = http_json(HL, {"type": "candleSnapshot", "req": {
        "coin": coin, "interval": "1h",
        "startTime": now_ms - 80 * 3600 * 1000, "endTime": now_ms}})
    closes = [float(c["c"]) for c in candles if float(c.get("c") or 0) > 0]
    if len(closes) < 30:
        raise RuntimeError(f"{coin}: only {len(closes)} candles")
    last = closes[-1]
    r24 = last / closes[-25] - 1.0 if len(closes) >= 25 else 0.0
    r72 = last / closes[-73] - 1.0 if len(closes) >= 73 else r24
    return last, 0.6 * r24 + 0.4 * r72


class Seq:
    def __init__(self, path):
        self.path = path
        try:
            self.n = int(open(path).read().strip() or 0)
        except Exception:
            self.n = 0

    def next(self, commit8):
        self.n += 1
        with open(self.path, "w") as f:
            f.write(str(self.n))
        return f"mf1.{commit8}.{self.n}"


def floor_qty(qty):
    return f"{math.floor(qty * 1e6 + 1e-9) / 1e6:.6f}"


def place(api_key, seq, commit8, symbol, side, notional=None, qty=None):
    order = {"client_order_id": seq.next(commit8), "symbol": symbol,
             "asset_class": "crypto", "side": side, "type": "market",
             "time_in_force": "gtc"}
    if notional is not None:
        order["notional"] = f"{notional:.2f}"
    else:
        order["qty"] = qty
    resp = http_json(f"{API}/v1/orders", order, api_key)
    oid = (resp.get("receipt") or {}).get("order_id") or (resp.get("order") or {}).get("id")
    print(f"  {side} {symbol} {order.get('notional') or order.get('qty')} "
          f"id={order['client_order_id']} order={oid}")
    return resp


def main():
    live = "--live" in sys.argv
    close = "--close" in sys.argv
    api_key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    seq = Seq(os.environ.get("SEQ_FILE", "seq.txt"))
    if (live or close) and (not api_key or len(commit8) != 8):
        raise SystemExit("--live/--close need CT_API_KEY and RACE_COMMIT8 (8 hex)")

    equity, positions = 100_000.0, {}
    if api_key:
        equity = float(http_json(f"{API}/v1/account", api_key=api_key)["equity"])
        for item in http_json(f"{API}/v1/positions", api_key=api_key).get("items", []):
            positions[str(item["symbol"])] = float(item.get("qty") or 0)
    print(f"equity ${equity:,.2f} positions={positions} mode="
          f"{'close' if close else 'live' if live else 'dry-run'}")

    prices, targets = {}, {}
    for symbol, cap in CAPS.items():
        coin = symbol.split("-PERP.")[0]
        price, score = momentum(coin)
        prices[symbol] = price
        frac = 0.0 if abs(score) < DEADBAND else cap * math.tanh(score / SCORE_SCALE)
        targets[symbol] = frac * equity
        print(f"{symbol} px={price:g} score={score:+.4f} target=${targets[symbol]:,.0f}")
    gross = sum(abs(v) for v in targets.values())
    assert gross <= GROSS_CAP * equity + 1, f"gross ${gross:,.0f} over cap"
    print(f"planned gross ${gross:,.0f} ({gross / equity:.2%} of equity, cap {GROSS_CAP:.1%})")

    if close:
        targets = {s: 0.0 for s in CAPS}
    elif equity < CLOSE_ALL_BELOW:
        print(f"equity below ${CLOSE_ALL_BELOW:,.0f}: closing all, no new risk")
        targets = {s: 0.0 for s in CAPS}
    elif equity < NO_NEW_RISK_BELOW:
        print(f"equity below ${NO_NEW_RISK_BELOW:,.0f}: reductions only")
        targets = {s: (min(t, positions.get(s, 0) * prices[s]) if t >= 0
                       else max(t, positions.get(s, 0) * prices[s]))
                   for s, t in targets.items()}

    for symbol in CAPS:
        price = prices[symbol]
        current = positions.get(symbol, 0.0) * price
        delta = targets[symbol] - current
        if abs(delta) < max(DRIFT_USD, MIN_ORDER_USD) and not (close and abs(current) > 1):
            print(f"{symbol} hold (current ${current:,.0f}, delta ${delta:,.0f})")
            continue
        # delta>0 buys (open/add long or cover short); delta<0 sells.
        side = "buy" if delta > 0 else "sell"
        reducing = (current > 0 and delta < 0) or (current < 0 and delta > 0)
        if not live and not close:
            print(f"{symbol} PLAN {side} ${abs(delta):,.0f}")
            continue
        try:
            if reducing and abs(delta) >= abs(current) - 1:
                place(api_key, seq, commit8, symbol, side,
                      qty=floor_qty(abs(positions[symbol])))
            elif reducing:
                place(api_key, seq, commit8, symbol, side,
                      qty=floor_qty(abs(delta) / price))
            else:
                place(api_key, seq, commit8, symbol, side, notional=abs(delta))
        except Exception as exc:
            print(f"{symbol} order refused: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
