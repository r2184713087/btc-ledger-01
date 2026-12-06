#!/usr/bin/env python3
"""BTC Ledger bot: scheduled-split trend following with a drawdown guard,
on ETH / SOL / RAY quoted in BTC (any asset symbol works the same way).

Strategy (see STRATEGY.md for the full write-up):
  * One small "seed" trade at the very start (buy 20% of holdings in the
    first asset seen) so the entry always clears the competition's bar of
    at least one filled trade, even in a window where nothing else fires.
  * Per asset, a 20-candle EMA with a +/-2% hysteresis band. A close more
    than 2% above the EMA is an uptrend: the bot builds toward a 30% of
    holdings target weight in two tranches -- a first tranche of 80% of
    the gap, then a 20% top-up once the position is established and the
    trend persists (the 80/20 split: most of the position early, the rest
    only on confirmation). A close more than 2% below the EMA sells the
    whole position. The band is what keeps the bot from churning: every
    round trip costs 0.6% in fees and fills a step late.
  * A 5% trailing stop per position (from the highest close since the
    tranche that opened it) cuts a position whose trend breaks abruptly
    between band crossings.
  * A portfolio drawdown guard on the bot's own equity curve -- the same
    curve the score reads: past a 5.5% drawdown from the equity peak, new
    buys pause for 32 steps and any position under its EMA is sold; past
    9%, the position on the line is sold and buys pause for 64 steps. The
    score multiplies the final BTC by one minus the worst drawdown, so
    the guard defends the factor that is cheapest to lose.
  * After a sell, an asset must wait 8 steps and cross the upper band
    again before it is bought back.

Protocol (agent-fun/btc-ledger/v1): one JSON candle line on stdin per asset
per 15-minute step, exactly one JSON decision line on stdout per line in,
then stdin closes and the bot exits. Standard library only, deterministic
(no randomness, no time, no network), so two grading runs agree line for
line.

Bookkeeping: the bot tracks its own ledger in exact integers, the way the
replay does. An order decided on a line fills at the open of that asset's
next candle, i.e. when the asset's next line arrives exactly one step (15
minutes) later; if the next line comes later the order was rejected (no
candle) and nothing changed. A buy's spend is reserved against the BTC
balance until it fills, so a buy is only ever sized to what the balance can
actually pay (a buy the replay would reject for insufficient BTC is never
sent). Prices are handled as exact Python integers (pBTC strings); only
the EMA, the band comparisons and the drawdown ratio use floats.
"""

import json
import sys

STEP_MS = 15 * 60_000          # one candle step
PBTC = 10 ** 12                # pBTC per BTC; qty is counted in 10^-12 units
START_PBTC = 10 ** 12          # starting paper money: 1 BTC
FEE_NUM = 9970                 # 0.3% fee: keep 9970/10000 of the amount
FEE_DEN = 10000

SEED_PCT = 20                  # seed trade: 20% of holdings, first line seen
EMA_N = 20                     # trend EMA length, in candles (5 hours)
BAND = 0.02                    # hysteresis band around the EMA, +/-2%
WARMUP = 24                    # closes seen before the trend rule may fire
TARGET_W = 0.30                # per-asset target weight in an uptrend
EST_W = 0.18                   # weight at which a position is "established"
FIRST_SHARE = 0.8              # first tranche: 80% of the gap to the target
ADD_PCT = 20                   # confirmation tranche (the split's 20%)
ADD_GAP = 8                    # steps between tranches of one asset
REENTRY_CD = 8                 # steps after a sell before a re-entry
TRAIL = 0.05                   # trailing stop: 5% under the peak close
DD1, DD1_CD = 0.055, 32        # guard level 1: 5.5% equity drawdown
DD2, DD2_CD = 0.09, 64         # guard level 2: 9% equity drawdown
DD_RESET = 0.02                # guard re-arms below a 2% drawdown

HOLD = {"action": "hold"}


class AssetState:
    """Per-asset view: EMA of closes, closes seen, the one order (at most)
    still waiting to fill, tranche timing and the trailing-stop peak."""

    __slots__ = ("ema", "closes", "pending", "last_buy", "last_sell",
                 "peak_close")

    def __init__(self):
        self.ema = None        # float EMA of closes, None until the first close
        self.closes = 0        # closes seen for this asset
        # pending: None or (side, t_decided, amount); amount is the buy's
        # spend in pBTC, or the sell's quantity in 10^-12 units.
        self.pending = None
        self.last_buy = -10 ** 9    # step of this asset's last buy decision
        self.last_sell = -10 ** 9   # step of this asset's last sell decision
        self.peak_close = 0         # highest close since the opening tranche


# Per-asset state, keyed by asset symbol.
views = {}
# The bot's own ledger, mirroring the replay's exact integer arithmetic.
balance = START_PBTC           # BTC balance in pBTC
positions = {}                 # asset -> quantity held, in 10^-12 units
latest_close = {}              # asset -> latest close in pBTC
reserved_buys = 0              # pBTC of buy spends still waiting to fill
# True until the first line of the run has been answered (the seed trade).
seed_pending = True
# Global step counter (distinct candle times seen), the equity peak the
# drawdown guard watches, and the guard's latch / buy-block state.
step = -1
last_t = None
equity_peak = START_PBTC
buy_block_until = -1
guard_latched = False


def total_holdings():
    """Total holdings E: BTC balance plus every position at its latest close."""
    total = balance
    for asset, qty in positions.items():
        total += (qty * latest_close[asset]) // PBTC
    return total


def resolve_pending(asset, t, open_):
    """Settle this asset's waiting order against the line just read. A fill
    happens only when this is the very next step after the decision; a later
    line means the order was rejected (no candle at the next step)."""
    global balance, reserved_buys
    view = views[asset]
    if view.pending is None:
        return
    side, t_decided, amount = view.pending
    view.pending = None
    if t != t_decided + STEP_MS:
        if side == "buy":
            reserved_buys -= amount
        return
    if side == "buy":
        qty = ((amount * FEE_NUM // FEE_DEN) * PBTC) // open_
        reserved_buys -= amount
        if qty == 0:
            return  # rejected at the fill: takes no BTC
        balance -= amount
        positions[asset] = positions.get(asset, 0) + qty
    else:
        qty = amount
        gross = (qty * open_) // PBTC
        balance += (gross * FEE_NUM) // FEE_DEN
        left = positions.get(asset, 0) - qty
        if left > 0:
            positions[asset] = left
        else:
            positions.pop(asset, None)


def place_buy(asset, t, pct):
    """Decide a buy of pct% of total holdings, if the spend fits the BTC
    balance after the buys still waiting to fill; HOLD otherwise."""
    global reserved_buys
    spend = (total_holdings() * pct) // 100
    if spend > 0 and spend <= balance - reserved_buys:
        views[asset].pending = ("buy", t, spend)
        reserved_buys += spend
        return {"action": "buy", "pct": pct}
    return HOLD


def place_sell_all(asset, t):
    """Decide to sell this asset's whole position; HOLD if none is held."""
    qty = positions.get(asset, 0)
    if qty > 0:
        views[asset].pending = ("sell", t, qty)
        return {"action": "sell", "pct": 100}
    return HOLD


def exit_position(asset, t, view):
    """Sell the whole position and arm the re-entry cooldown."""
    view.last_sell = step
    view.peak_close = 0
    return place_sell_all(asset, t)


def decide(line):
    """The decision for one candle line. Any line that cannot be read is
    answered with a hold, so the bot stays in lockstep whatever comes."""
    global seed_pending, step, last_t, equity_peak
    global buy_block_until, guard_latched
    try:
        c = json.loads(line)
    except (ValueError, RecursionError):
        return HOLD
    if not isinstance(c, dict):
        return HOLD
    asset, t = c.get("asset"), c.get("t")
    open_, close = c.get("open"), c.get("close")
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD
    if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
            and isinstance(close, str) and close.isascii() and close.isdigit()):
        return HOLD
    # A U64 has at most 20 digits; longer strings would compare nonsense.
    if len(open_) > 20 or len(close) > 20:
        return HOLD

    view = views.setdefault(asset, AssetState())
    o, k = int(open_), int(close)
    if t != last_t:
        step += 1
        last_t = t

    resolve_pending(asset, t, o)
    latest_close[asset] = k

    # Update the trend EMA with this close (seeded at the first close).
    k_ema = 2.0 / (EMA_N + 1)
    view.ema = float(k) if view.ema is None else k * k_ema + view.ema * (1.0 - k_ema)
    view.closes += 1

    # The drawdown guard watches the same equity curve the score reads.
    total = total_holdings()
    if total > equity_peak:
        equity_peak = total
    dd = (equity_peak - total) / equity_peak if equity_peak > 0 else 0.0
    if dd < DD_RESET:
        guard_latched = False

    held_qty = positions.get(asset, 0)
    held = held_qty > 0
    if held and k > view.peak_close:
        view.peak_close = k
    weight = (held_qty * k // PBTC) / total if held and total > 0 else 0.0
    pending = view.pending is not None

    # Drawdown guard: level 2 sells this line's asset whatever its trend;
    # level 1 sells it if it is also under its EMA. Either pauses buys.
    if not guard_latched and not pending:
        if dd >= DD2:
            guard_latched = True
            if step + DD2_CD > buy_block_until:
                buy_block_until = step + DD2_CD
            if held:
                return exit_position(asset, t, view)
        elif dd >= DD1:
            guard_latched = True
            if step + DD1_CD > buy_block_until:
                buy_block_until = step + DD1_CD
            if held and k < view.ema:
                return exit_position(asset, t, view)

    # The seed trade: buy 20% on the very first line of the run, so the
    # entry always has a filled trade even if the trend rule never fires.
    if seed_pending:
        seed_pending = False
        return place_buy(asset, t, SEED_PCT)

    # Warm up: no trend decision until the EMA has seen enough closes, and
    # never a second order for an asset while one is still waiting to fill.
    if pending or view.closes < WARMUP:
        return HOLD

    upper = view.ema * (1.0 + BAND)
    lower = view.ema * (1.0 - BAND)

    # Trend exit: the close fell through the lower band.
    if held and k < lower:
        return exit_position(asset, t, view)
    # Trailing stop: the close fell 5% under the position's peak close.
    if held and view.peak_close > 0 and k < view.peak_close * (1.0 - TRAIL):
        return exit_position(asset, t, view)

    if step <= buy_block_until:
        return HOLD
    if step - view.last_sell < REENTRY_CD:
        return HOLD

    # Split trend entry toward the 30% target weight: a first tranche of
    # 80% of the gap, then a 20% top-up on a persistent trend.
    if k > upper:
        if weight < EST_W:
            gap_pct = int(round((TARGET_W - weight) * 100 * FIRST_SHARE))
            for pct in (max(20, gap_pct), 20):
                answer = place_buy(asset, t, pct)
                if answer is not HOLD:
                    view.last_buy = step
                    view.peak_close = k
                    return answer
            return HOLD
        if weight < TARGET_W - 0.02 and step - view.last_buy >= ADD_GAP:
            answer = place_buy(asset, t, ADD_PCT)
            if answer is not HOLD:
                view.last_buy = step
            return answer
    return HOLD


def main():
    """Answer every line on stdin (split on "\\n" alone; an empty one too,
    with a hold) with one decision line on stdout, flushed at once, until
    end of input."""
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
