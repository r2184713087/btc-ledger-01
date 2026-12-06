# STRATEGY.md — how the bot decides

## The game

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY against
BTC on 15-minute candles. Every trade costs 0.3% and must be at least 20% of
total holdings; orders fill at the next candle's open. The score is the final
BTC times one minus the worst drawdown, so a strategy must both gain and avoid
giving it back. The final window is recorded after entries close, so nothing
about it can be known in advance — the design below is chosen for robustness
across market regimes, not for fitting one sample.

## Rules the bot follows

1. **Seed trade.** On the very first line of the run, buy 20% of total
   holdings in that asset. This guarantees at least one filled trade, which
   the competition requires for prize eligibility — even in a window where
   the trend filter below never fires, the entry is a real entry.
2. **Split trend entries (the 80/20 rule).** Each asset keeps a 20-candle EMA
   of its closes (5 hours) and a hysteresis band of ±2% around it. After a
   24-close warm-up, a close more than 2% above the EMA is an uptrend, and
   the bot builds toward a target weight of 30% of total holdings in that
   asset in two tranches:
   - a first tranche of 80% of the gap between the current weight and the
     target (at least the 20% minimum trade), then
   - a 20% top-up tranche, at least 8 steps later, only if the close is
     still above the band and the weight is still under the target.
   Most of the position is taken on the first clear signal; the rest is
   only added on confirmation, so a single false break costs the smaller
   exposure. The first version of this bot bought a flat 30% and never
   added; the split is what put its idle BTC to work in a confirmed trend
   (on the practice window the extra tranche is the whole score gain).
3. **Trend exit.** A close more than 2% below the EMA sells the whole
   position. After a sell, the asset must wait 8 steps and cross the upper
   band again before it is bought back — no instant re-entry.
4. **Trailing stop.** While a position is held, the bot remembers the
   highest close since the tranche that opened it. A close 5% under that
   peak sells the whole position, even if the EMA band has not been
   crossed: the band is slow in a steady grind down, the stop is not.
5. **Drawdown guard.** The bot tracks its own equity curve — the same
   curve, marked at the same closes, that the score reads — and its peak.
   Past a 5.5% drawdown from the peak, new buys pause for 32 steps and any
   position whose asset is under its EMA is sold; past 9%, the position on
   the line is sold outright and buys pause for 64 steps. The guard
   re-arms once the drawdown is back under 2%. The score multiplies the
   final BTC by one minus the worst drawdown, so the drawdown factor is
   the cheapest one to defend and the most expensive to lose.
6. **Exact bookkeeping.** The bot tracks its own ledger in integers: BTC
   balance, positions, latest closes, and the spend of buys still waiting
   to fill. A buy is only ever sized to what the balance can actually pay,
   so no order is rejected for insufficient BTC. An order is treated as
   filled only when the asset's next line arrives exactly one step later;
   a later line means it was rejected (no candle) and nothing changed.
7. **Determinism.** No randomness, no clock, no network, no input besides
   the candle lines. Two runs on the same candles answer identically,
   which the grader requires.

## Why this shape

On 15-minute candles a single candle moves ~0.3–0.45% (one standard
deviation) while every round trip costs 0.6% in fees and fills a step
late, so fast rules churn: the kit's momentum baseline trades 440 times
on the practice window and finishes at 0.788 BTC with a 21% drawdown. The
±2% band around a 5-hour EMA only fires on a move that is large relative
to noise. The opposite failure is sitting in cash: buy-and-hold beats any
slow filter on a rising window, so the bot's job is to be *deployed* in
confirmed uptrends (the split entries), *out* in confirmed downtrends
(the band exit and trailing stop), and *defended* at the portfolio level
(the drawdown guard) — accepting that in a flat, choppy window it will
slightly underperform doing nothing, which is the price of the other two.

## Practice-window backtest (kit dataset, 2026-12-01 → 2026-12-04)

Reproduced by `backtest.py` in this repository, which replays the real
`main.py` as a subprocess against the kit's frozen practice candles with
an exact-integer mirror of the ledger rules (see its docstring for how to
point it at the kit's dataset folder):

| Entry | Final BTC | Score | Worst drawdown | Trades |
|---|---|---|---|---|
| This bot | 1.0607 | 1.0424 | 1.72% | 4 |
| hold baseline | 1.0000 | 1.0000 | 0.00% | 0 |
| momentum baseline | 0.7880 | 0.6209 | 21.20% | 440 |
| buy-and-hold 30% each | 1.0735 | 1.0496 | 2.23% | 3 |

The previous version of this bot (flat 30% entries, 24-candle EMA, no
top-up, no trailing stop, no guard) scored 1.0405 on the same window with
a 1.61% worst drawdown. The new version's higher drawdown print is one
market-wide candle — at step 278 all three assets fell 1.7–2.4% in a
single step and recovered the next — hitting a larger deployed weight
(~88% vs ~80% of holdings); no causal rule can dodge a one-candle dip,
and the same candle is what the old version's 1.61% measures at its lower
weight. Buy-and-hold still scores higher on this one up-trend sample,
but it has no exit: on the mirrored window (every return negated, alts
falling ~9% vs BTC) it scores 0.838 with a 9.09% drawdown, while this bot
scores 0.984 with a 0.83% drawdown. On 40 return-bootstrap windows
(blocks of 24 steps resampled jointly across assets, rebuilt as
continuous paths; `backtest.py --bootstrap 40`) this bot's score median
is 1.014, the 10th percentile 0.989 and the minimum 0.979.

These are practice numbers on one 3-day sample. They do not predict the
final window, and most entrants win no prize.
