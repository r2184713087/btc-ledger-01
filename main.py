#!/usr/bin/env python3
"""BTC Ledger bot: hysteresis trend-following on ETH / SOL / RAY quoted in BTC.

Strategy (see STRATEGY.md for the full write-up):
  * One small "seed" trade at the very start (buy 20% of holdings in the first
    asset seen) so the entry always clears the competition's bar of at least
    one filled trade, even in a window where the trend filter never fires.
  * Afterwards, per asset, a 24-candle EMA of closes with a +/-2% hysteresis
    band: buy 30% of total holdings when the close rises more than 2% above
    the EMA, sell the whole position when it falls more than 2% below it.
    The band and the slow EMA are what keep the bot from churning: every
    round trip costs 0.6% in fees and fills a step late, so the bot only
    moves on a clear trend, not on candle noise.
  * No re-entry rush: after a sell the asset must climb back above the upper
    band before it is bought again.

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
sent). Prices are handled as exact Python integers (pBTC strings); only the
EMA uses floats, and only for the buy/sell comparison.
"""

import json
import sys

STEP_MS = 15 * 60_000          # one candle step
PBTC = 10 ** 12                # pBTC per BTC; qty is counted in 10^-12 units
START_PBTC = 10 ** 12          # starting paper money: 1 BTC
FEE_NUM = 9970                 # 0.3% fee: keep 9970/10000 of the amount
FEE_DEN = 10000

SEED_PCT = 20                  # seed trade: 20% of holdings, first line seen
BUY_PCT = 30                   # trend entry: 30% of total holdings per asset
EMA_N = 24                     # slow EMA length, in candles (6 hours)
BAND = 0.02                    # hysteresis band around the EMA, +/-2%
WARMUP = 24                    # closes seen before the trend rule may fire

HOLD = {"action": "hold"}


class AssetState:
    """Per-asset view: EMA of closes, closes seen, and the one order (at
    most) still waiting to fill."""

    __slots__ = ("ema", "closes", "pending")

    def __init__(self):
        self.ema = None        # float EMA of closes, None until the first close
        self.closes = 0        # closes seen for this asset
        # pending: None or (side, t_decided, amount); amount is the buy's
        # spend in pBTC, or the sell's quantity in 10^-12 units.
        self.pending = None


# Per-asset state, keyed by asset symbol.
views = {}
# The bot's own ledger, mirroring the replay's exact integer arithmetic.
balance = START_PBTC           # BTC balance in pBTC
positions = {}                 # asset -> quantity held, in 10^-12 units
latest_close = {}              # asset -> latest close in pBTC
reserved_buys = 0              # pBTC of buy spends still waiting to fill
# True until the first line of the run has been answered (the seed trade).
seed_pending = True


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


def buy_pct_affordable():
    """Largest whole percent (at most BUY_PCT) whose spend fits the BTC
    balance after the buys still waiting to fill; 0 when even the 20%
    minimum does not fit."""
    total = total_holdings()
    if total <= 0:
        return 0
    affordable = balance - reserved_buys
    pct = min(BUY_PCT, (affordable * 100) // total)
    return pct if pct >= 20 else 0


def decide(line):
    """The decision for one candle line. Any line that cannot be read is
    answered with a hold, so the bot stays in lockstep whatever comes."""
    global seed_pending, reserved_buys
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

    resolve_pending(asset, t, o)
    latest_close[asset] = k

    # Update the slow EMA with this close (seeded at the first close).
    k_ema = 2.0 / (EMA_N + 1)
    view.ema = float(k) if view.ema is None else k * k_ema + view.ema * (1.0 - k_ema)
    view.closes += 1

    held = positions.get(asset, 0) > 0

    # The seed trade: buy 20% on the very first line of the run, so the
    # entry always has a filled trade even if the trend rule never fires.
    if seed_pending:
        seed_pending = False
        spend = (total_holdings() * SEED_PCT) // 100
        if spend > 0 and spend <= balance - reserved_buys:
            view.pending = ("buy", t, spend)
            reserved_buys += spend
            return {"action": "buy", "pct": SEED_PCT}
        return HOLD

    # Warm up: no trend decision until the EMA has seen enough closes, and
    # never a second order for an asset while one is still waiting to fill.
    if view.closes < WARMUP or view.pending is not None:
        return HOLD

    upper = view.ema * (1.0 + BAND)
    lower = view.ema * (1.0 - BAND)
    if not held and k > upper:
        pct = buy_pct_affordable()
        if pct:
            spend = (total_holdings() * pct) // 100
            view.pending = ("buy", t, spend)
            reserved_buys += spend
            return {"action": "buy", "pct": pct}
        return HOLD
    if held and k < lower:
        view.pending = ("sell", t, positions[asset])
        return {"action": "sell", "pct": 100}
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
