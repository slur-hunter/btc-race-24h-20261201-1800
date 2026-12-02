"""BTC 24-hour race bot for make.fun competition btc-race-24h-20261201-1800.

SIMULATION ONLY. It trades cbBTC (CBBTC) against USDC with $1,000 of paper
money on 1-minute bars. No real capital, no live trading, no wallet.

What the dev window looks like: 24 hours, 1,440 bars, BTC up 2.86% from
first close to last (5877782422 to 6046322664 in 1e-5 USD). The median
1-minute move is about 3 bps; a full-size round trip costs roughly 26 bps
in fee, slippage and pool impact, so chasing noise loses money. Holding
from the first bar to the last would gross about +$28.67. The move came in
bursts — hours of +122 and +143 bps against down hours of -98 and -87 —
and 246 of the 1,440 bars are flat.

The bot therefore trades rarely and rides the trend:

- TREND: a 15-minute burst of 12+ bps while the slow average climbs.
  Full size, 5 legs in, +200 bps take profit, -40 bps stop, at most
  240 bars in the trade.
- DIP: the close 25+ bps under its fast average while the slow average
  climbs and the last hour is no worse than -60 bps. Full size, 5 legs
  in, +80 bps take profit, -40 bps stop, at most 200 bars in the trade.
- PULSE: off for this race. On the sibling 4-hour race it existed only to
  clear that race's 20-trade bar; this race's guardrail is 1 trade, and
  on this dev window the pulse lost about $5.70 (base +$28.90 with it,
  +$34.59 without, 80 trades left, 75% win rate). The code stays, gated
  off by PULSE_BURST_BPS = 9999, so the trade stays available if a
  future window needs it.

When a deep dip shows up while a small position is open, the bot dumps
that position first so the bigger trade can start clean. Entries scale in
and exits scale out in legs of at least $100, one leg per bar, which also
lifts the trade count. Exits are judged on the position's cost basis, so
no entry-price estimate is kept. A regime gate (last hour's return at
least 0) keeps the big entries out of falling hours.

Tuning on this dev window (grade-local, the exact harness, the bot run
twice per grade): base parameters +$28.90 (128 trades, 28.1% win, 1.19%
max drawdown, +$20.39 at 2x fees). Pulse off: +$34.59 (80 trades, 75%
win, 0.93% max drawdown). Trend stop 50 to 40 bps: +$37.05 (80 trades,
75% win, 0.95% max drawdown, +$30.44 at 2x fees) — adopted. Neighbours
checked: stop 30 +$29.62, stop 35 +$31.95, stop 45 +$34.68, stop 50
+$34.59; take profit 150 +$22.77, 250 same as base; dip take profit 120
+$17.71; regime gate off +$24.27; 120-bar hold +$3.25; 3 legs +$19.96.
One window is a small sample and the race window is unseen, so no
further threshold chasing: the adopted changes are the structural one
(pulse off) and one stop level that won with the pulse on and off.

Rejected on the sibling 4-hour race's dev window: exits split into more
legs than entries (slower exits bled $8-14), a stagnation exit that cut
trades flat after 60 bars (it cut slow winners and cost $4-11), and
sending all legs of a trade in one reply (it let the bot re-enter sooner
and churn: net fell to -$23.71 with 242 trades, because the spread-out
legs had been throttling bad re-entries).

Deterministic: fixed parameters, no clock, no environment, no randomness.
One closed bar per batch, at most one order per reply. The first trade
needs 60 bars of history.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

ASSET = "CBBTC"

# Money is integer micro-USDC (quote units). 1 USDC = 1,000,000 units.
UNIT = 1_000_000
MIN_BUY = 100 * UNIT  # $100, the smallest buy the replay counts
MAX_SLIP_BPS = 300  # 1-minute moves on the dev window stay far under this
WARMUP = 60  # bars of history before the first trade

# Trend entry: 15-minute burst inside a rising slow trend. Full size.
TREND_BURST_BPS = 12
TREND_TAKE_BPS = 200
TREND_STOP_BPS = 40  # 40 beat 30/35/45/50 on the dev window (see docstring)
TREND_MAX_BARS = 240
TREND_LEGS = 5
TREND_WEIGHT_BPS = 10_000  # 100% of equity

# Dip entry: far under the fast average, slow trend rising, not freefall.
DIP_GAP_BPS = 25
DIP_HOUR_FLOOR_BPS = -60
DIP_TAKE_BPS = 80
DIP_STOP_BPS = 40
DIP_MAX_BARS = 200
DIP_LEGS = 5
DIP_WEIGHT_BPS = 10_000  # 100% of equity

# Pulse entry: small burst trade. Gated off for this race (see docstring).
PULSE_BURST_BPS = 9999
PULSE_TAKE_BPS = 40
PULSE_STOP_BPS = 20
PULSE_MAX_BARS = 30
PULSE_NOTIONAL = 100 * UNIT  # $100
# Floor (bps) for the slow average's 30-bar change the pulse requires.
# -9999 removes the trend gate entirely.
PULSE_FLOOR_BPS = -9999

# A big trade that never moves gets cut after this many bars, freeing the
# bot to trade again instead of sitting flat through a quiet stretch.
# Disabled (above any possible hold): cutting slow winners cost more
# than the extra trades were worth on the dev window.
STALE_BARS = 10_000
STALE_MOVE_BPS = 20

# Regime gate: big entries only when the last hour's return is at least
# this (bps). A falling hour is where the big entries bled.
HOUR_GATE_BPS = 0

REST_BARS = 2  # bars to wait after an exit before a new entry

SCALE = 10_000  # bps per unit


def _in_bps(top, bottom):
    """A ratio in basis points, truncated toward zero."""
    if not bottom:
        return 0
    return int(top * SCALE / bottom)


def _split_into(notional, want):
    """Equal legs for a notional, each at least $100; at least 1 leg."""
    legs = min(want, notional // UNIT // 100)
    return legs if legs >= 1 else 1


class RaceBot:
    """One position, scaled in and out in legs, driven by bar closes.

    A queued leg is a ("buy", notional_units) or ("sell", qty) tuple.
    """

    def __init__(self):
        self.closes = []      # closes in price units (1e-5 USD), oldest first
        self.opens = []       # opens in the same units, oldest first
        self.fast = None      # float EMAs of the closes
        self.slow = None
        self.slow_path = []   # slow EMA value per bar, for the trend checks
        self.queue = []       # legs still to send, one per batch
        self.trade = None     # 'trend' | 'dip' | 'pulse'
        self.take_bps = 0
        self.stop_bps = 0
        self.max_bars = 0
        self.opened = -1      # seq of the bar the position opened on
        self.rest_until = -1  # seq before which no new entry is taken
        self.legs_used = 1
        self.tally = {"trend": 0, "dip": 0, "pulse": 0}  # entries by kind

    # -- history ---------------------------------------------------------
    def _add_bar(self, open_, close):
        self.closes.append(close)
        self.opens.append(open_)
        if self.fast is None:
            self.fast = float(close)
            self.slow = float(close)
        else:
            self.fast = close * (2.0 / 21.0) + self.fast * (19.0 / 21.0)
            self.slow = close * (2.0 / 61.0) + self.slow * (59.0 / 61.0)
        self.slow_path.append(self.slow)

    def _move(self, back):
        """Close vs the close `back` bars ago, in bps."""
        if len(self.closes) <= back:
            return 0
        now = self.closes[-1]
        then = self.closes[-1 - back]
        return _in_bps(now - then, then)

    def _gap(self):
        """Close vs its fast average, in bps (negative = below it)."""
        return _in_bps(int(self.closes[-1]) - int(self.fast), int(self.fast))

    def _slow_up(self, back):
        """Slow average higher than `back` bars ago."""
        if len(self.slow_path) <= back:
            return False
        return self.slow_path[-1] > self.slow_path[-1 - back]

    def _slow_floor(self, back, floor_bps):
        """Slow average no more than `floor_bps` below its value `back` ago."""
        if len(self.slow_path) <= back:
            return False
        now = self.slow_path[-1]
        then = self.slow_path[-1 - back]
        return _in_bps(int(now) - int(then), int(then)) >= floor_bps

    # -- leg queues ------------------------------------------------------
    def _queue_buys(self, total, want):
        """Plan `total` of buys in legs; return the first leg to send."""
        legs = _split_into(total, want)
        self.legs_used = legs
        each = total // legs
        extra = total - each * legs
        if legs <= 1:
            self.queue = []
        else:
            self.queue = ([("buy", each)] * (legs - 2)
                          + [("buy", each + extra)])
        return ("buy", each)

    def _queue_sells(self, qty, value):
        """Plan selling `qty` in legs; return the first leg to send."""
        legs = _split_into(value, self.legs_used)
        self.legs_used = legs
        return self._split_exit(qty, legs)

    def _split_exit(self, qty, legs):
        """Split a position into `legs` sell orders that empty it exactly.

        Every leg but the last is worth at least $100 at the latest close;
        the last leg takes whatever is left and empties the position, so it
        is exempt from the minimum.
        """
        if legs <= 1:
            self.queue = []
            return ("sell", qty)
        each = qty // legs
        rest = qty - each * (legs - 1)
        self.queue = ([("sell", each)] * (legs - 2) + [("sell", rest)])
        return ("sell", each)

    def _drain_queue(self, state, qty):
        """Send the next queued leg, or nothing when the queue is spent."""
        side, amount = self.queue.pop(0)
        if side == "buy":
            if state.cash < amount:
                self.queue = []
                return []
        else:
            if qty == 0:
                self.queue = []
                return []
            # A leg whose value has fallen under the $100 minimum would be
            # rejected, so fold it into the following leg. The final leg
            # always runs: it empties the position, so the minimum exempts
            # it.
            while (self.queue
                   and state.value(ASSET, amount) < MIN_BUY):
                nxt_side, nxt_amount = self.queue.pop(0)
                amount = amount + nxt_amount
            amount = min(amount, qty)
        return [self._order((side, amount))]

    # -- decisions -------------------------------------------------------
    def on_batch(self, state, batch):
        bar = state.latest.get(ASSET)
        if bar is None:
            return []
        self._add_bar(int(bar["o"]), int(bar["c"]))

        holding = state.positions.get(ASSET)
        qty = holding.qty if holding else 0
        cost = holding.cost if holding else 0
        if qty > 0 and self.opened < 0:
            self.opened = state.seq
        if qty == 0:
            self.opened = -1
            if self.trade is not None and not self.queue:
                self.trade = None

        # A queued leg plan runs to completion, one leg per batch.
        if self.queue:
            return self._drain_queue(state, qty)

        seq = state.seq
        warmup = max(WARMUP, state.warmup_bars)
        if len(self.closes) <= warmup:
            return []

        gap = self._gap()
        rising30 = self._slow_up(30)
        rising60 = self._slow_up(60)

        if qty > 0:
            # A deep dip while holding a small position: dump it so the
            # bigger trade can start clean on the next bar.
            if self.trade != "dip" and gap <= -DIP_GAP_BPS and rising60:
                self.rest_until = seq
                value = state.value(ASSET, qty)
                return [self._order(self._queue_sells(qty, value))]
            value = state.value(ASSET, qty)
            change = _in_bps(value - cost, cost)
            if (change >= self.take_bps or change <= -self.stop_bps
                    or seq - self.opened >= self.max_bars
                    or (self.trade in ("trend", "dip")
                        and seq - self.opened >= STALE_BARS
                        and change < STALE_MOVE_BPS)):
                self.rest_until = seq + REST_BARS
                return [self._order(self._queue_sells(qty, value))]
            return []

        if seq < self.rest_until:
            return []

        equity = state.equity
        regime_ok = self._move(60) >= HOUR_GATE_BPS
        if regime_ok and self._move(15) >= TREND_BURST_BPS and rising30:
            total = equity * TREND_WEIGHT_BPS // SCALE
            total = min(total, state.cash)
            if total >= MIN_BUY:
                self.tally["trend"] += 1
                self._arm("trend", TREND_TAKE_BPS, TREND_STOP_BPS,
                          TREND_MAX_BARS)
                return [self._order(self._queue_buys(total, TREND_LEGS))]
            return []

        if (regime_ok and gap <= -DIP_GAP_BPS and rising60
                and self._move(60) > DIP_HOUR_FLOOR_BPS):
            total = equity * DIP_WEIGHT_BPS // SCALE
            total = min(total, state.cash)
            if total >= MIN_BUY:
                self.tally["dip"] += 1
                self._arm("dip", DIP_TAKE_BPS, DIP_STOP_BPS, DIP_MAX_BARS)
                return [self._order(self._queue_buys(total, DIP_LEGS))]
            return []

        if (self._move(3) >= PULSE_BURST_BPS
                and self.closes[-1] > self.opens[-1]
                and self._slow_floor(30, PULSE_FLOOR_BPS)):
            total = min(PULSE_NOTIONAL, state.cash)
            if total >= MIN_BUY:
                self.tally["pulse"] += 1
                self._arm("pulse", PULSE_TAKE_BPS, PULSE_STOP_BPS,
                          PULSE_MAX_BARS)
                return [self._order(("buy", total))]
        return []

    def on_done(self, state, done):
        """End-of-window diagnostics on stderr only (stdout is replies)."""
        import sys as _sys
        _sys.stderr.write(
            "done: bars=%d equity=%d cash=%d trade=%s entries=%s\n"
            % (len(self.closes), state.equity, state.cash, self.trade,
               self.tally))

    def _arm(self, trade, take_bps, stop_bps, max_bars):
        self.trade = trade
        self.take_bps = take_bps
        self.stop_bps = stop_bps
        self.max_bars = max_bars

    @staticmethod
    def _order(leg):
        side, amount = leg
        wired = {"side": side, "symbol": ASSET,
                 "max_slippage_bps": MAX_SLIP_BPS}
        if side == "buy":
            wired["notional_quote_units"] = int(amount)
        else:
            wired["qty"] = int(amount)
        return wired


def main():
    bot = RaceBot()
    makefun_bars.run(bot.on_batch, on_done=bot.on_done)


if __name__ == "__main__":
    main()
