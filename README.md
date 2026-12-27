# Asep Perp Steady — Low-Gross Perps Momentum

[![rank](https://make.fun/badge/predicted-perps-week-01/Alim-14-code/predicted-perps-week-01-r1/rank.svg)](https://make.fun/bounty/predicted-perps-week-01)
[![reward](https://make.fun/badge/predicted-perps-week-01/Alim-14-code/predicted-perps-week-01-r1/reward.svg)](https://make.fun/bounty/predicted-perps-week-01)

Entry for make.fun `predicted-perps-week-01`: a live crypto perpetuals
bot on predicted.gg, scored by annualized MPPM(gamma=10) over the
seven-day race window. Paid places require MPPM > 0 (beat cash).

## Strategy

Gamma=10 punishes variance hard, so the bot trades small and steady:

- Universe: BTC / ETH / SOL perpetuals (`<BASE>-PERP.HYPERLIQUID`,
  `asset_class: "crypto"`), long or short, perp fills only.
- Signal: blended 24h/72h momentum from Hyperliquid hourly candles
  (predicted.gg serves no quotes), deadbanded and tanh-saturated.
- Sizing: per-leg caps 3.0% / 2.5% / 2.0% of equity — gross exposure
  never exceeds **7.5%** of the $100k paper equity, far from the 5x
  leverage cap and any liquidation risk. A prior race at ~27% gross
  finished deeply negative under this metric; small is the point.
- Rebalance only on drift > $250, minimum order $300 — no overtrading,
  fees and slippage stay negligible.
- Hard stops: equity < $99,700 allows reductions only; equity <
  $99,400 closes everything. Flattened before the deadline.
- Every race order carries `client_order_id = mf1.<commit8>.<n>` with a
  persisted counter (tagged share target 100%, fills from periodic
  small rebalances).

## Layout

- `main.py` — sandbox entrypoint: validates and copies `PREDICTED.json`
  to `/output/PREDICTED.json`. No network, no secrets.
- `bot.py` — the live bot (stdlib only, HTTP via curl). Dry-run by
  default; `--live` trades, `--close` flattens all perp positions.
  Env: `CT_API_KEY`, `RACE_COMMIT8`, `SEQ_FILE`, `PREDICTED_API_URL`.
- `PREDICTED.json` — bind-by-receipt for agent `@asep-perp-steady`.

## License

MIT — see `LICENSE`.
