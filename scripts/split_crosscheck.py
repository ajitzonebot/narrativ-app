"""Cross-check the published charts for unadjusted splits / bonus issues against eod2_data (research aid, not run by any workflow).

eod2 (https://github.com/BennyThadikaran/eod2, GPL-3.0) publishes NSE end-of-day prices adjusted for splits and bonus issues in
https://github.com/BennyThadikaran/eod2_data (daily/<symbol>.csv). Only the CSVs are read over HTTP; no code is used.

For each NSE chart in docs/data/charts with a one-day move outside MOVE (beyond the 20% circuit band, so almost always a
corporate action or a relisting), the five day-to-day moves after it are found in eod2's series (each within MATCH). If eod2's close
before them is level with the first (within MATCH_LEVEL), eod2 has the action adjusted and our history does not: reported as
UNADJUSTED with our ratio. If eod2 shows the same move, it is a real move (or unadjusted there too). Charts carry no per-bar
dates, so the match is by day-to-day moves (a move whose bars came partly from a Yahoo seed may not be found).
BANSALWIRE.NS (29 Nov 2026): our 323.05 -> 65.14 is level in eod2 (64.60 -> 65.15, 6 Oct 2026).

Usage: python3 scripts/split_crosscheck.py [SYMBOL.NS ...]   (no symbols: every NSE chart with such a move)"""
import json
import sys
import time
from pathlib import Path

import requests

CHARTS = Path("docs/data/charts")
EOD2 = "https://raw.githubusercontent.com/BennyThadikaran/eod2_data/main/daily/{}.csv"
MOVE = (0.75, 1.33)    # previous close / close outside this: a jump to check
MATCH = 0.003          # our day-to-day move vs eod2's, after the jump
MATCH_LEVEL = 0.12     # eod2 previous close / close within this of 1: no jump there
RUN = 5                # day-to-day moves after the jump that must match
RECENT = 400           # eod2 rows searched (charts hold the last 260 bars)


def jumps(c: list) -> list:
    return [i for i in range(1, len(c)) if c[i] and c[i - 1] and not MOVE[0] <= c[i - 1] / c[i] <= MOVE[1]]


def eod2_closes(sym: str) -> list | None:
    r = requests.get(EOD2.format(sym.removesuffix(".NS").lower()), timeout=30)
    if r.status_code != 200:
        return None
    rows = [x.split(",") for x in r.text.strip().splitlines()[1:]]
    return [(x[0], float(x[4])) for x in rows if len(x) > 4 and x[4]]


def _moves(xs: list) -> list:
    return [b / a for a, b in zip(xs, xs[1:])]


def check(sym: str, c: list, e: list) -> list:
    out = []
    ev = [x for _, x in e]
    for i in jumps(c):
        ours = _moves(c[i:i + RUN + 1])  # day-to-day moves, not levels: Yahoo-seeded history is also adjusted for dividends
        if len(ours) < 2 or all(abs(x - 1) < 1e-9 for x in ours):
            out.append(f"{sym}: move {c[i - 1]} -> {c[i]} too recent or flat to match")
            continue
        hit = next((j for j in range(len(ev) - len(ours) - 1, max(0, len(ev) - RECENT), -1)  # newest first, the chart's span only
                    if all(abs(a - b) <= MATCH for a, b in zip(_moves(ev[j:j + len(ours) + 1]), ours))), None)
        r = round(c[i - 1] / c[i], 3)
        if hit is None:
            out.append(f"{sym}: move {c[i - 1]} -> {c[i]} (x{r}) not found in eod2 (stale, or a different series)")
        elif abs(e[hit - 1][1] / e[hit][1] - 1) <= MATCH_LEVEL:
            out.append(f"{sym}: UNADJUSTED move {c[i - 1]} -> {c[i]} (x{r}); eod2 is level on {e[hit][0]} "
                       f"({e[hit - 1][1]} -> {e[hit][1]})")
        else:
            out.append(f"{sym}: move {c[i - 1]} -> {c[i]} (x{r}) is in eod2 too ({e[hit - 1][1]} -> {e[hit][1]} on {e[hit][0]})")
    return out


def main(argv: list) -> None:
    syms = argv or sorted(p.stem for p in CHARTS.glob("*.NS.json"))
    for sym in syms:
        c = json.loads((CHARTS / f"{sym}.json").read_text())["c"]
        if not jumps(c):
            continue
        e = eod2_closes(sym)
        time.sleep(0.5)
        if not e:
            print(f"{sym}: not in eod2_data")
            continue
        for line in check(sym, c, e):
            print(line)


if __name__ == "__main__":
    main(sys.argv[1:])
