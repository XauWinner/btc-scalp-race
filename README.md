# BTC Scalp Race — trend core + mean-reversion micro

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/XauWinner/btc-scalp-race/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/XauWinner/btc-scalp-race/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A trading bot for the make.fun bounty `btc-race-4h-20261201-1000` ("BTC scalp
race on 1-minute bars"). It trades Coinbase Wrapped BTC (cbBTC) against USDC
on 1-minute bars with $1,000 of paper money, long only, through the
`agent-fun/bars-replay/v1` protocol.

## Strategy

A slow trend core plus a fast mean-reversion micro overlay, both trading the
single CBBTC position in $100 chunks:

- **Core:** long (100% of equity) while EMA(21) of the 1-minute closes sits
  above EMA(60), flat while below it. The signal must persist 3 bars before
  the core flips, so chop does not whipsaw it.
- **Micro:** an offset of −$400…+$400 around the core target, moved in $100
  steps when the close moves an adaptive step away from the last micro trade.
  The step is 1.5× the population standard deviation of the last 10 one-bar
  returns, clamped to 6–20 bps, so the bot trades small oscillations in any
  regime and keeps its trade count up on quiet windows. The $400 band gives
  the micro room to keep trading through a trend instead of saturating.
- The bot moves toward the target (core × live equity + micro, clamped to
  $0–equity) in one $100 chunk per bar. Buys spend at most the cash on hand;
  sells are sized so their value at the latest close is at least the $100
  minimum notional. Orders fill at the next bar's open and carry
  `max_slippage_bps` 100 (1%). The EMAs are seeded on the first close, so the
  bot trades from bar 0 — on a 240-bar race window a 60-bar seed would cost
  a quarter of the window.

Why this shape: a full round trip costs ~26–37 bps, so frequent trading on
short momentum loses money, and a pure trend bot makes too few trades to meet
the race's 20-trade guardrail. The micro overlay exists to generate the
trades; the core exists to put the money on the trend. The design was chosen
offline on the dev window and on all 1,201 non-overlapping and sliding 240-bar
cold-start windows of it (the race proxy): the trade count is ≥20 in 97.3%
of them (minimum 12), while the dev PnL stays positive with margin. The two
changes that bought this robustness were seeding the EMAs on the first close
(no 60-bar dead zone) and widening the micro band from $200 to $400; a
"re-center at the band edge" variant was tested and rejected because it made
the trade count perfect (0/1,201 windows below 20) but flipped the dev gate
to −$4.64.

## Verified results (dev window, `makefun grade-local`, process driver)

| metric | value |
|---|---|
| net PnL | **+$5.81** (gate: > $0) |
| trades | **262** |
| max drawdown | **2.74%** (guardrail: ≤ 25%) |
| rejected orders | **0** |
| determinism | two runs, byte-identical action logs (`3c727ff7…`) |
| race-window trade count (all 1,201 sliding 240-bar windows of dev) | ≥20 in **97.3%**, minimum **12** |

For comparison, the kit's active-trading baselines on the same dev window:
ema-cross −$74.32 (56 trades), adx-momentum −$53.91 (28), rsi-bollinger
−$13.57 (14). Buy-and-hold (+$25.32) and momentum (+$19.38) make more on
dev but trade only once — they would fail the race's 20-trade guardrail.
This bot beats every baseline that can actually race.

## Run it

```sh
# from the kit directory, with the entry checked out next to it:
node cli/makefun.mjs grade-local --kit . --bot ./btc-scalp-race --driver process
```

The bot is `main.py` (Python 3.13, standard library only) plus the kit's
Python shim vendored byte-for-byte under `vendor/` (excluded from authorship
counts). No network, no wall clock, no files outside the repository; two runs
on the same data produce the same orders.

## Files

- `main.py` — the bot (strategy + protocol wiring)
- `vendor/makefun_bars.py` — the kit's Python SDK shim, byte-identical
- `README.md`, `LICENSE`, `.makefun/owner.json`
