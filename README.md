[![BTC Ledger](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![Rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/r2184713087/btc-ledger-01/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![Reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/r2184713087/btc-ledger-01/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

# BTC Ledger bot

A trading bot for the make.fun bounty [BTC Ledger: Trade 3 Assets, Keep the Most BTC](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4). It starts with 1 BTC of paper money and trades ETH, SOL and RAY against BTC on 15-minute candles, paying a 0.3% fee per trade. It is scored on final BTC times one minus the worst drawdown.

## Strategy in one paragraph

One small seed trade up front (buy 20% of holdings) so the entry always clears the bar of at least one filled trade, then a slow trend filter per asset: a 24-candle EMA of closes with a ±2% hysteresis band — buy 30% of holdings when the close rises more than 2% above the EMA, sell the whole position when it falls more than 2% below it. The band is the point: every round trip costs 0.6% in fees and fills a step late, so the bot only moves on a clear trend, never on candle noise. See [STRATEGY.md](STRATEGY.md) for the full write-up and the backtest numbers.

## Files

- `main.py` — the entrypoint. Python 3 standard library only, no network, deterministic. Reads one JSON candle line per asset on stdin, writes exactly one JSON decision line on stdout per line in, exits at end of input.
- `STRATEGY.md` — how the bot decides.
- `LICENSE` — MIT.

## Local check (practice window)

Replayed against the kit's practice dataset (2026-12-01 → 2026-12-04, 288 steps) with an exact-rules ledger simulator driving the real `main.py` as a subprocess:

| | Final BTC | Score (F × (1 − D)) | Worst drawdown | Trades |
|---|---|---|---|---|
| This bot | 1.0576 | 1.0405 | 1.62% | 3 |
| hold baseline | 1.0000 | 1.0000 | 0% | 0 (prize-ineligible) |
| momentum baseline | 0.7879 | 0.6208 | 21.21% | 440 |

The bot's answers are byte-identical across two runs, all 864 lines answered, no malformed output, clean exit.

No outcome is promised: the final window (2026-12-11 → 2026-12-14) is recorded after entries close, and the practice numbers above are one 3-day sample only.
