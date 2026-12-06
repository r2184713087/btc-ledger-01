#!/usr/bin/env python3
"""Reproduce the practice-window numbers in README.md / STRATEGY.md.

This is an exact-integer mirror of the competition's ledger rules (the
same arithmetic as the kit harness's sim/btc-ledger): BTC-quoted candles
(o = floor(asset_o * 10^12 / btc_o), c likewise, h/l the widened ratios),
orders filling at the next candle's open in decision order, positions
closed at the latest close at the end, and the score
floor(F * e_w / peak_w) over the equity curve.

Usage:
    python3 backtest.py --dataset <kit dataset dir>
    python3 backtest.py --dataset <dir> --momentum <kit momentum main.py>

<kit dataset dir> is the `dataset/` folder of the competition kit (it
holds manifest.json and candles/{BTC,ETH,SOL,RAY}.ndjson.gz); it is not
redistributed in this repository. Without --dataset the script looks at
$BTC_LEDGER_DATASET and a `dataset/` folder next to this file.

The bot under test is this repository's main.py, driven as a subprocess
in lockstep (one line in, one line out), exactly as the replay drives it.
"hold" and "buy-and-hold" are tiny reference probes run through the same
engine. The mirrored stress window inverts every asset's path around its
first close (p' = p0^2 / p, high/low swapped): a falling-market check.
Exit status is 0 only if this bot's practice score matches the value
quoted in the docs (EXPECTED below).
"""
import argparse
import gzip
import json
import os
import subprocess
import sys

PBTC = 10 ** 12
QTY = 10 ** 12
STEP_MS = 900_000

# This bot on the practice window, as quoted in README.md / STRATEGY.md.
EXPECTED = {"final": 1060688642119, "score": 1042403472812,
            "drawdown_ppm": 17238, "trades": 4}


def load_series(path):
    out = {}
    with gzip.open(path, "rt") as f:
        for line in f:
            d = json.loads(line)
            out[d["t"]] = d
    return out


def quoted(asset, a, b):
    o = int(a["o"]) * PBTC // int(b["o"])
    c = int(a["c"]) * PBTC // int(b["c"])
    h = max(o, c, int(a["h"]) * PBTC // int(b["l"]))
    l = min(o, c, int(a["l"]) * PBTC // int(b["h"]))
    return {"asset": asset, "t": a["t"], "o": o, "h": h, "l": l, "c": c}


def load_steps(dataset_dir, universe=("ETH", "SOL", "RAY")):
    with open(os.path.join(dataset_dir, "manifest.json")) as f:
        w = json.load(f)["window"]
    btc = load_series(os.path.join(dataset_dir, "candles", "BTC.ndjson.gz"))
    series = {a: load_series(os.path.join(dataset_dir, "candles", f"{a}.ndjson.gz"))
              for a in universe}
    steps = []
    for k in range(w["steps"]):
        t = w["start_ms"] + (k + 1) * STEP_MS
        step = []
        if t in btc:
            for a in universe:
                if t in series[a]:
                    step.append(quoted(a, series[a][t], btc[t]))
        steps.append(step)
    return steps


def line_of(cd):
    return ('{"asset":%s,"t":%d,"open":"%d","high":"%d","low":"%d",'
            '"close":"%d","volume":"0"}'
            % (json.dumps(cd["asset"]), cd["t"], cd["o"], cd["h"],
               cd["l"], cd["c"]))


def after_fee(x):
    return x * 9970 // 10000


class Engine:
    """The replay's ledger, exact integers only (see module docstring)."""

    def __init__(self, universe, steps):
        self.universe = list(universe)
        self.steps = steps
        self.btc = PBTC
        self.qty = {a: 0 for a in universe}
        self.latest = {}
        self.curve = [PBTC]
        self.trades = 0
        self.pending = []  # (asset, side, amount)

    def equity(self):
        e = self.btc
        for a, q in self.qty.items():
            if q > 0:
                e += q * self.latest[a] // QTY
        return e

    def fill(self, step_candles):
        opens = {cd["asset"]: cd["o"] for cd in step_candles}
        for asset, side, amount in self.pending:
            if asset not in opens:
                continue  # rejected: no candle at the next step
            open_ = opens[asset]
            if side == "buy":
                q = after_fee(amount) * QTY // open_
                if q == 0:
                    continue  # rejected at the fill: takes no BTC
                self.btc -= amount
                self.qty[asset] += q
            else:
                self.btc += after_fee(amount * open_ // QTY)
                self.qty[asset] -= amount
            self.trades += 1
        self.pending = []

    def decide_one(self, cd, answer, is_last):
        try:
            x = json.loads(answer)
        except Exception:
            x = None
        d = None
        if isinstance(x, dict):
            keys = sorted(x.keys())
            if x.get("action") == "hold" and keys == ["action"]:
                d = ("hold", 0)
            elif x.get("action") in ("buy", "sell") and keys == ["action", "pct"]:
                p = x["pct"]
                if isinstance(p, (int, float)) and not isinstance(p, bool) \
                        and float(p).is_integer() and 20 <= p <= 100:
                    d = (x["action"], int(p))
        if d is None or d[0] == "hold" or is_last:
            return
        want = self.equity() * d[1] // 100
        if d[0] == "buy":
            waiting = sum(a for _s, side, a in self.pending if side == "buy")
            if want > self.btc - waiting:
                return  # rejected: insufficient BTC
            self.pending.append((cd["asset"], "buy", want))
        else:
            selling = sum(a for s, side, a in self.pending
                          if side == "sell" and s == cd["asset"])
            left = self.qty[cd["asset"]] - selling
            if left <= 0:
                return  # rejected: nothing to sell
            q = want * QTY // cd["c"]
            if q == 0:
                return  # rejected: quantity floors to 0
            self.pending.append((cd["asset"], "sell", min(q, left)))

    def run(self, decide):
        last = len(self.steps) - 1
        for k, step in enumerate(self.steps):
            self.fill(step)
            for cd in step:
                self.latest[cd["asset"]] = cd["c"]
                self.decide_one(cd, decide(cd), k == last)
            self.curve.append(self.equity())
        self.pending = []  # leftovers are rejected: decided too late
        for a in self.universe:
            q = self.qty[a]
            if q:
                self.btc += after_fee(q * self.latest[a] // QTY)
                self.qty[a] = 0
        self.curve.append(self.btc)


def score_of(curve, trades):
    peak = curve[0]
    num, den = 1, 1
    for e in curve:
        if e > peak:
            peak = e
        if e * den < num * peak:
            num, den = e, peak
    final = curve[-1]
    return {"final": final, "score": final * num // den,
            "drawdown_ppm": (den - num) * 1_000_000 // den, "trades": trades}


def run_engine(steps, decide, universe=("ETH", "SOL", "RAY")):
    eng = Engine(universe, steps)
    eng.run(decide)
    return score_of(eng.curve, eng.trades)


def subprocess_decide(bot_path):
    proc = subprocess.Popen([sys.executable, bot_path],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, bufsize=1)

    def decide(cd):
        proc.stdin.write(line_of(cd) + "\n")
        proc.stdin.flush()
        return proc.stdout.readline().strip()

    decide.close = lambda: (proc.stdin.close(), proc.wait(timeout=30))
    return decide


def mirrored(steps):
    first = {}
    for step in steps:
        for cd in step:
            first.setdefault(cd["asset"], cd["c"])
    out = []
    for step in steps:
        ns = []
        for cd in step:
            p0 = first[cd["asset"]]
            ns.append({"asset": cd["asset"], "t": cd["t"],
                       "o": p0 * p0 // cd["o"], "c": p0 * p0 // cd["c"],
                       "h": p0 * p0 // cd["l"], "l": p0 * p0 // cd["h"]})
        out.append(ns)
    return out


def return_bootstrap(steps, n=40, block=24, seed=20261207):
    """Resample blocks of per-step returns jointly across assets and
    rebuild continuous candle paths (no price jumps at block seams)."""
    import random
    rng = random.Random(seed)
    series = {}
    for step in steps:
        for cd in step:
            series.setdefault(cd["asset"], []).append(cd)
    assets = sorted(series)
    total = len(steps)
    windows = []
    for _ in range(n):
        idx = []
        while len(idx) < total - 1:
            s = rng.randrange(total - 1)
            for j in range(block):
                idx.append((s + j) % (total - 1))
        idx = idx[: total - 1]
        rebuilt = {}
        for a in assets:
            cds = series[a]
            path = []
            prev_close = cds[0]["o"]
            first = cds[0]
            c0 = max(1, int(first["o"] * (first["c"] / first["o"])))
            path.append({"asset": a, "o": first["o"],
                         "h": max(first["o"], c0), "l": min(first["o"], c0),
                         "c": c0})
            prev_close = c0
            for bi in idx:
                src, prev_src = cds[bi + 1], cds[bi]
                c_new = max(1, int(prev_close * (src["c"] / prev_src["c"])))
                o_new = prev_close
                h_new = max(1, int(max(o_new, c_new)
                                   * (src["h"] / max(src["o"], src["c"]))))
                l_new = max(1, int(min(o_new, c_new)
                                   * (src["l"] / min(src["o"], src["c"]))))
                path.append({"asset": a, "o": o_new, "h": h_new,
                             "l": l_new, "c": c_new})
                prev_close = c_new
            rebuilt[a] = path
        start = steps[0][0]["t"] - STEP_MS
        windows.append([[dict(rebuilt[a][k], t=start + (k + 1) * STEP_MS)
                         for a in assets] for k in range(total)])
    return windows


def row(name, r):
    print("| %-22s | %.4f | %.4f | %6.2f%% | %d |"
          % (name, r["final"] / PBTC, r["score"] / PBTC,
             r["drawdown_ppm"] / 10000.0, r["trades"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=None,
                    help="kit dataset dir (manifest.json + candles/)")
    ap.add_argument("--bot", default=os.path.join(os.path.dirname(__file__),
                                                  "main.py"))
    ap.add_argument("--momentum", default=None,
                    help="optional: the kit's momentum-python baseline main.py")
    ap.add_argument("--bootstrap", type=int, default=0,
                    help="also run this many return-bootstrap windows "
                         "(this bot only)")
    args = ap.parse_args()

    dataset = args.dataset or os.environ.get("BTC_LEDGER_DATASET") \
        or os.path.join(os.path.dirname(__file__), "dataset")
    if not os.path.exists(os.path.join(dataset, "manifest.json")):
        print("practice dataset not found at %s\n"
              "Pass --dataset <kit dataset dir> (the competition kit's "
              "dataset/ folder) or set BTC_LEDGER_DATASET." % dataset)
        return 2
    steps = load_steps(dataset)

    print("| entry                  | final BTC | score | worst DD | trades |")
    decide = subprocess_decide(args.bot)
    bot = run_engine(steps, decide)
    decide.close()
    row("this bot", bot)
    row("hold", run_engine(steps, lambda cd: '{"action":"hold"}'))

    seen = set()

    def bah(cd):
        if cd["asset"] not in seen:
            seen.add(cd["asset"])
            return '{"action":"buy","pct":30}'
        return '{"action":"hold"}'

    row("buy-and-hold 30% x3", run_engine(steps, bah))
    if args.momentum:
        decide = subprocess_decide(args.momentum)
        row("momentum (kit baseline)", run_engine(steps, decide))
        decide.close()

    decide = subprocess_decide(args.bot)
    stress = run_engine(mirrored(steps), decide)
    decide.close()
    row("this bot, mirrored (down)", stress)

    if args.bootstrap:
        scores = []
        for w in return_bootstrap(steps, n=args.bootstrap):
            decide = subprocess_decide(args.bot)
            scores.append(run_engine(w, decide)["score"] / PBTC)
            decide.close()
        scores.sort()
        print("\nreturn bootstrap (%d windows, blocks of 24 steps): "
              "median %.4f, p10 %.4f, min %.4f, max %.4f"
              % (len(scores), scores[len(scores) // 2],
                 scores[len(scores) // 10], scores[0], scores[-1]))

    ok = all(bot[k] == v for k, v in EXPECTED.items())
    print("\nself-check: this bot's practice score %s the documented values "
          "(final %d, score %d, drawdown_ppm %d, trades %d)"
          % ("matches" if ok else "DOES NOT MATCH",
             EXPECTED["final"], EXPECTED["score"],
             EXPECTED["drawdown_ppm"], EXPECTED["trades"]))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
