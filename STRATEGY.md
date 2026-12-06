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
   the trend filter below never fires, the entry is a real entry. The cost
   is bounded: at most 20% of holdings rides a single asset from the open.
2. **Slow trend filter, per asset.** Each asset keeps a 24-candle EMA of its
   closes (6 hours) and a hysteresis band of ±2% around it. After a 24-close
   warm-up:
   - Buy 30% of total holdings when the close rises more than 2% above the
     EMA and no position is held.
   - Sell the whole position when the close falls more than 2% below the
     EMA and a position is held.
   - Otherwise hold. After a sell, the asset must climb back above the upper
     band before it is bought again.
3. **Why a band, and why slow.** On the practice data a single candle moves
   ~0.3–0.45% (one standard deviation), while every round trip costs 0.6%
   in fees and fills a step late. Fast rules churn: the kit's momentum
   baseline trades 440 times and finishes at 0.79 BTC with a 21% drawdown.
   The ±2% band around a 6-hour EMA only fires on a move that is large
   relative to noise, which is why this bot trades 3 times on the practice
   window instead of hundreds.
4. **Drawdown control.** The score multiplies the final BTC by one minus the
   worst drawdown, so riding a falling asset hurts twice. The lower band is
   the exit: a sustained fall takes the bot back to BTC, and in a falling
   market the upper band keeps it from buying back in. On a mirrored
   practice window (every return negated, alts falling ~9% vs BTC) the bot
   scores 0.990 with a 0.76% drawdown, against 0.837 for buy-and-hold.
5. **Exact bookkeeping.** The bot tracks its own ledger in integers: BTC
   balance, positions, latest closes, and the spend of buys still waiting to
   fill. A buy is only ever sized to what the balance can actually pay, so
   no order is rejected for insufficient BTC. An order is treated as filled
   only when the asset's next line arrives exactly one step later; a later
   line means it was rejected (no candle) and nothing changed.
6. **Determinism.** No randomness, no clock, no network, no input besides
   the candle lines. Two runs on the same candles answer identically, which
   the grader requires.

## What it does not do

- No leverage, no shorting, no prediction of the final window.
- No trading on the last step (orders there never fill; the bot's orders are
  all decided on earlier steps, and any order decided on the last step
  would simply be rejected).
- No external data: every decision uses only the candle lines the replay
  sends.

## Practice-window backtest (kit dataset, 2026-12-01 → 2026-12-04)

Replaying the real `main.py` as a subprocess against the kit's frozen
practice candles, scored with the exact ledger rules:

| Entry | Final BTC | Score | Worst drawdown | Trades |
|---|---|---|---|---|
| This bot | 1.0576 | 1.0405 | 1.62% | 3 |
| hold baseline | 1.0000 | 1.0000 | 0.00% | 0 |
| momentum baseline | 0.7879 | 0.6208 | 21.21% | 440 |
| buy-and-hold 30% each | 1.0735 | 1.0496 | 2.23% | 3 |

Buy-and-hold scores slightly higher on this one up-trend sample, but it has
no exit: on the mirrored (falling) window it scores 0.837 with a 9.08%
drawdown, while this bot scores 0.990. The trend filter trades a little of
the up-trend upside for that downside protection. On 20 bootstrap windows
(resampled practice returns) this bot's median score is 1.026 (min 0.913,
max 1.138).

These are practice numbers on one 3-day sample. They do not predict the
final window, and most entrants win no prize.
