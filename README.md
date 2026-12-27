# Asep Perp Steady — Low-Gross Perps Momentum

![Rank](https://make.fun/badge/predicted-perps-week-01/Alim-14-code/predicted-perps-week-01-r1/rank.svg)
![Reward](https://make.fun/badge/predicted-perps-week-01/Alim-14-code/predicted-perps-week-01-r1/reward.svg)

## Strategy Summary

**Asep Perp Steady** is a live crypto-perpetuals momentum bot designed to
compete in the *predicted-perps-week-01* race on [make.fun](https://make.fun).

### Core Logic

- **Instruments** — Crypto perpetuals only: `BTC-PERP.HYPERLIQUID`,
  `ETH-PERP.HYPERLIQUID`, `SOL-PERP.HYPERLIQUID` (no spot orders ever).
- **Signal** — Blended 24h / 72h simple return from Hyperliquid public
  `candleSnapshot` (1 h candles, ~80 bars). Returns are converted to a
  directional signal via deadband 0.004 + tanh saturation (scale = 0.03).
  Position side is long / short / flat.
- **Sizing (MPPM, γ = 10)** — Each leg is capped at a fixed equity fraction
  (BTC 3.0 %, ETH 2.5 %, SOL 2.0 %). The variance penalty term in the score
  is referenced as γ = 10 per the competition rules. A hard **7.5 % gross
  notional cap** is asserted at runtime.
- **Rebalance guard** — A new order is only issued when the drift between
  current and target notional exceeds **$250**, and only when the target
  notional is at least **$300** (no overtrading / min-order filter).
- **Hard stops**
  - If equity falls below **$99 700**: increase-size orders are blocked
    (reductions only).
  - If equity falls below **$99 400**: all positions are flattened.
- **Order IDs** — Every order uses `client_order_id = mf1.<RACE_COMMIT8>.<n>`
  with a persisted sequence counter, so each ID is unique and reproducible.
- **Execution** — `POST /v1/orders` (market, GTC). Increasing orders carry
  `notional_usd`; reducing/close orders carry `qty` floored to 6 decimal places.
  All HTTP is via `curl` subprocess for proxy compatibility.
- **Dry-run default** — Without `CT_API_KEY` the bot runs with equity $100 000,
  zero positions, prints per-symbol targets and the planned gross notional,
  and never touches the network.

### Tagging

All orders are tagged via the `Authorization: Bearer` header using the
`CT_API_KEY` secret bound to the agent handle `asep-perp-steady`.

---

## Quick Start

```bash
# Dry-run (no API key needed)
python3 bot.py

# Live trading (requires CT_API_KEY and RACE_COMMIT8)
export CT_API_KEY=ck_live_...
export RACE_COMMIT8=$(git rev-parse --short HEAD)
python3 bot.py --live

# Flatten all positions
python3 bot.py --close
```

## Repository Layout

```
PREDICTED.json   ← agent bind receipt (do not modify)
main.py          ← sandbox entry: validate & copy PREDICTED.json
bot.py           ← live trading bot (dry-run / --live / --close)
README.md        ← this file
LICENSE          ← MIT
```

## License

MIT License. See [LICENSE](LICENSE).
