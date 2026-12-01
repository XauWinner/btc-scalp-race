"""BTC scalp bot for make.fun btc-race-4h-20261201-1000.

Strategy (designed and verified offline against the kit's dev window and
against every 240-bar cold-start window of it):
a slow trend core plus a fast mean-reversion micro overlay, both trading the
single CBBTC position in $100 chunks so the bot stays active enough for the
race's 20-trade guardrail while its money rides the trend.

Core: long (100% of equity) while EMA(21) of the 1-minute closes sits above
EMA(60), flat while below it. The signal must persist 3 bars before the core
flips, so chop does not whipsaw it. The EMAs are seeded on the very first
close (value = close), so the bot starts trading on bar 0 instead of waiting
60 bars for a mean seed — on a 240-bar race window that dead zone would cost
a quarter of the window.
Micro: an offset of -$400..+$400 around the core target, moved in $100 steps
when the close moves an adaptive step away from the last micro trade. The step
is 1.5x the population standard deviation of the last 10 one-bar returns,
clamped to 6-20 bps, so the bot trades small oscillations in any regime and
keeps its trade count up on quiet windows. The $400 band gives the micro room
to keep trading through a trend instead of saturating after four steps.
Total target = clamp(core * live equity + micro, 0, live equity); the bot
moves toward it in one $100 chunk per bar. Buys spend at most the cash on
hand; sells are sized so their value at the latest close is at least the
$100 minimum notional. Orders fill at the next bar's open and carry
max_slippage_bps 100 (1%).

Why this shape: a full round trip costs ~26-37 bps, so frequent trading on
short momentum loses money, and a pure trend bot makes too few trades to meet
the race's 20-trade guardrail. The micro overlay exists to generate the
trades; the core exists to put the money on the trend. Chosen offline on the
dev window and on all 1,201 cold-start 240-bar windows of it (the race
proxy): the trade count is >=20 in 97.3% of them (minimum 12), while the dev
PnL stays positive with margin.

Determinism: every decision is a pure function of the bars seen (float64
EMA and population stdev, IEEE 754). No wall clock, no randomness, no
environment, no files. Two runs on the same data produce the same orders.

Wire: agent-fun/bars-replay/v1 via the kit's Python shim (vendored under
vendor/, byte-identical to the kit's sdk/makefun_bars.py).
"""

import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy parameters (tuned offline on the dev window + 1,201 windows) ---
FAST_SPAN = 21          # fast EMA span (bars)
SLOW_SPAN = 60          # slow EMA span (bars)
CONFIRM_BARS = 3        # bars the trend signal must persist before the core flips
CHUNK = 100_000_000     # $100 in quote units (the minimum buy notional)
MICRO_BAND = 400_000_000  # $400: the micro offset's range around the core target
STEP_K = 1.5            # adaptive micro step = k * stdev of last 10 one-bar returns
STEP_MIN_BPS = 6        # adaptive step clamped to this many bps ...
STEP_MAX_BPS = 20       # ... and this many
MAX_SLIPPAGE_BPS = 100  # 1% past the close the order was decided on


class Ema:
    """One EMA, seeded on the first close (value = close on bar 0)."""

    def __init__(self, span):
        self.span = span
        self.k = 2.0 / (span + 1)
        self.value = None

    def push(self, close):
        if self.value is None:
            self.value = float(close)
        else:
            self.value += self.k * (close - self.value)


class Bot:
    """The strategy state. Every field is a pure function of the bars seen."""

    def __init__(self):
        self.fast = Ema(FAST_SPAN)
        self.slow = Ema(SLOW_SPAN)
        self.closes = []          # closes seen, oldest first
        self.returns = []         # one-bar returns in bps; first bar is 0.0
        self.core = 0             # 1 = long target, 0 = flat target
        self.micro = 0            # offset around the core target, quote units
        self.ref = None           # close at the last micro trade (or core flip)
        self.last_sig = None      # last trend signal, for the confirm count
        self.persist = 0          # bars the current signal has persisted

    def push_bar(self, close):
        """Fold one fresh close into the indicators."""
        if self.closes:
            prev = self.closes[-1]
            self.returns.append((close - prev) / prev * 10000.0)
        else:
            self.returns.append(0.0)
        self.closes.append(close)
        self.fast.push(close)
        self.slow.push(close)

    def adaptive_step_bps(self):
        """1.5x the population stdev of the last 10 one-bar returns, clamped."""
        window = self.returns[-10:]
        sd = statistics.pstdev(window) if len(window) > 1 else 7.5
        return max(STEP_MIN_BPS, min(STEP_MAX_BPS, STEP_K * sd))

    def update_trend(self):
        """Update the core target from the EMA trend (3-bar confirm)."""
        sig = self.fast.value > self.slow.value
        if self.last_sig is None:
            self.last_sig = sig
            self.persist = 1
        elif sig == self.last_sig:
            self.persist += 1
        else:
            self.last_sig = sig
            self.persist = 1
        if self.persist < CONFIRM_BARS:
            sig = self.core == 1
        core = 1 if sig else 0
        if core != self.core:
            self.core = core
            self.micro = 0
            self.ref = self.closes[-1]

    def update_micro(self):
        """Move the micro offset on an adaptive step away from the ref price."""
        if self.ref is None:
            self.ref = self.closes[-1]
            return
        step = self.adaptive_step_bps()
        close = self.closes[-1]
        if close >= self.ref * (1 + step / 10000.0):
            if self.micro - CHUNK >= -MICRO_BAND:
                self.micro -= CHUNK
                self.ref = close
        elif close <= self.ref * (1 - step / 10000.0):
            if self.micro + CHUNK <= MICRO_BAND:
                self.micro += CHUNK
                self.ref = close

    def decide(self, state):
        """The orders for this bar (at most one $100 chunk)."""
        close = state.close(SYMBOL)
        if close is None:
            return []
        held = state.positions.get(SYMBOL)
        qty = held.qty if held is not None else 0
        value = state.value(SYMBOL, qty) if qty else 0
        # The target is a share of the live equity (not the fixed $1,000
        # start): core 100% or 0%, plus the micro offset, clamped to [0,
        # equity], so gains are re-deployed and losses do not strand cash.
        equity = state.equity if state.equity else 1_000_000_000
        total = self.core * equity + self.micro
        total = max(0, min(equity, total))
        if value < total - CHUNK // 2:
            amount = min(CHUNK, state.cash)
            if amount < CHUNK:
                return []
            return [{"side": "buy", "symbol": SYMBOL,
                     "notional_quote_units": amount,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        if value > total + CHUNK // 2 and qty > 0:
            if value <= CHUNK * 102 // 100:
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            sell_qty = (CHUNK * 10 ** 7 + close - 1) // close
            sell_qty = min(sell_qty, qty)
            return [{"side": "sell", "symbol": SYMBOL, "qty": sell_qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []


BOT = Bot()


def on_batch(state, batch):
    """One reply per batch: fold the fresh bar, then trade toward the target."""
    fresh = False
    for bar in batch.get("bars", []):
        if bar.get("symbol") == SYMBOL:
            BOT.push_bar(int(bar["c"]))
            fresh = True
    # A batch with no CBBTC bar (a gap) must not advance the confirm count
    # or the micro engine: there is no new price, so there is no decision.
    if not fresh or state.warming_up:
        return []
    BOT.update_trend()
    BOT.update_micro()
    return BOT.decide(state)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
