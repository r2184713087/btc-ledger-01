[![BTC Ledger](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![Rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/r2184713087/btc-ledger-01/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![Reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/r2184713087/btc-ledger-01/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# BTC Ledger bot

A trading bot for the make.fun bounty [BTC Ledger: Trade 3 Assets, Keep the Most BTC](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4). It starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC on 15-minute candles, paying a 0.3% fee per trade. It is scored on final BTC times one minus the worst drawdown.

## Strategy in one paragraph

One small seed trade up front (buy 20% of holdings) so the entry always clears the bar of at least one filled trade, then, per asset, a 20-candle EMA with a ±2% hysteresis band: on a close above the band the bot builds toward a 30% target weight in two tranches — 80% of the gap first, a 20% top-up on confirmation — and a close below the band sells the whole position. A 5% trailing stop per position and a portfolio drawdown guard (buys pause and weak positions are cut past 5.5% / 9% equity drawdown) defend the drawdown factor of the score. The band is the point: every round trip costs 0.6% in fees and fills a step late, so the bot only moves on a clear trend, never on candle noise. See [STRATEGY.md](STRATEGY.md) for the full write-up.

## Files

- `main.py` — the entrypoint. Python 3 standard library only, no network, deterministic. Reads one JSON candle line per asset on stdin, writes exactly one JSON decision line on stdout per line in, exits at end of input.
- `STRATEGY.md` — how the bot decides.
- `backtest.py` — the exact-rules replay that reproduces the numbers below from the kit's practice dataset.
- `LICENSE` — MIT.

## Local check (practice window)

Replaying the real `main.py` as a subprocess against the kit's practice dataset (2026-12-01 → 2026-12-04, 288 steps) with an exact-integer ledger simulator — run it yourself with `python3 backtest.py --dataset <kit dataset dir>` (the dataset ships with the competition kit and is not redistributed here; the script self-checks its headline row):

| | Final BTC | Score (F × (1 − D)) | Worst drawdown | Trades |
|---|---|---|---|---|
| This bot | 1.0607 | 1.0424 | 1.72% | 4 |
| hold baseline | 1.0000 | 1.0000 | 0% | 0 (prize-ineligible) |
| momentum baseline | 0.7880 | 0.6209 | 21.20% | 440 |
| buy-and-hold 30% each | 1.0735 | 1.0496 | 2.23% | 3 |

On the mirrored (falling-market) stress window the bot scores 0.984 (0.83% drawdown) against buy-and-hold's 0.838. The bot's answers are byte-identical across two runs, all 864 lines answered, no malformed output, clean exit.

No outcome is promised: the final window (2026-12-11 → 2026-12-14) is recorded after entries close, and the practice numbers above are one 3-day sample only.
