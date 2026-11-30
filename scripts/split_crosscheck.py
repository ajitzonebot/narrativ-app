"""Cross-check the published charts for unadjusted splits / bonus issues against eod2_data (weekly: split-check.yml).

eod2 (https://github.com/BennyThadikaran/eod2, GPL-3.0) publishes NSE end-of-day prices adjusted for splits and bonus issues in
https://github.com/BennyThadikaran/eod2_data (daily/<symbol>.csv, about 2 weeks behind). Only the CSVs are read over HTTP; no
code is used.

For each NSE chart in docs/data/charts with a one-day move outside MOVE (beyond the 20% circuit band, so almost always a
corporate action or a relisting), the five day-to-day moves after it are found in eod2's series (each within MATCH). If eod2's close
before them is level with the first (within MATCH_LEVEL), eod2 has the action adjusted and our history does not: reported as
UNADJUSTED with our ratio and the date of eod2's bar. If eod2 shows the same move, it is a real move (or unadjusted there too).
Charts carry no per-bar dates, so the match is by day-to-day moves (a move whose bars came partly from a Yahoo seed may not be found).
BANSALWIRE.NS (29 Nov 2026): our 323.05 -> 65.14 is level in eod2 (64.60 -> 65.15, 6 Oct 2026).

An UNADJUSTED move is not reported when
  - the exchange lists a demerger for the stock within DEMERGER_DAYS of it (NSE corporate actions by symbol, BSE's by scrip code):
    eod2 adjusts some demergers that are real moves for a holder (VEDL 30 Apr 2026, TRIVENI 22 Jul 2026, INDIAGLYCO 2 Sep 2026);
  - it is in KNOWN_REAL (a real move checked by hand, with the reason).
The other exchange actions of the stock near the move, or of the move's ratio, are listed with it.
.BO charts are skipped (eod2 holds NSE symbols only), and so is any symbol eod2 has no file for.
Nothing is repaired here: the owner / Claude checks each one and adds a VERIFIED_SEAMS entry in narrativ/prices.py (or a
KNOWN_REAL entry below for a real move).

Usage: python3 scripts/split_crosscheck.py [--out data/split_check.json] [--md FILE] [--issue] [--skip-if-done] [SYMBOL.NS ...]
  (no symbols: every NSE chart with such a move; prints the Markdown report)
  --issue: opens or updates one GitHub issue labelled "split-check" in ISSUE_REPO (token GITHUB_TOKEN) while any move is
  UNADJUSTED, and closes it when a complete check finds none (pattern: narrativ/audit_publish.py sync_issue). A check that could
  not fetch some eod2 files leaves a closed issue closed and an open one open.
  --skip-if-done: exit when --out already holds a complete check dated today (IST): the GitHub timer backs up the Worker's start."""
import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from narrativ import netlog  # noqa: E402

CHARTS = Path("docs/data/charts")
EOD2 = "https://raw.githubusercontent.com/BennyThadikaran/eod2_data/main/daily/{}.csv"
NSE_ACTIONS = "https://www.nseindia.com/api/corporates-corporateActions"
GH = "https://api.github.com"
LABEL = "split-check"
TITLE = "Split check: charts with unadjusted splits or bonus issues"
MOVE = (0.75, 1.33)    # previous close / close outside this: a jump to check
MATCH = 0.003          # our day-to-day move vs eod2's, after the jump
MATCH_LEVEL = 0.12     # eod2 previous close / close within this of 1: no jump there
RUN = 5                # day-to-day moves after the jump that must match
RECENT = 400           # eod2 rows searched (charts hold the last 260 bars)
PAUSE = 1.0            # seconds between two eod2 fetches (raw.githubusercontent.com), and between exchange lookups
TRIES = 4              # eod2 fetch attempts on 429 / 5xx / network errors (backoff PAUSE x 4^n, at most 60 s, or Retry-After)
DEMERGER_DAYS = 5      # a demerger ex-date this many calendar days from the move explains it
NEAR_DAYS = 10         # other exchange actions this close to the move are listed with it
RATIO_TOL = 0.15       # a split / bonus ratio within this of the move's is listed at any date (narrativ/prices.py SPLIT_TOL)

# Real moves checked by hand: {symbol: {date of eod2's first bar after the move: reason}}.
KNOWN_REAL = {
    "POLICYBZR.NS": {"2026-09-24": "results crash, eod2 same (1886.30 -> 1207.20)"},
}

_DEMERGER = re.compile(r"demerg", re.I)
_PRICE = re.compile(r"split|sub-?division|bonus|consolidat|demerg|arrangement|amalgamat|merger|rights|resolution\s*plan|"
                    r"capital\s*reduction", re.I)  # actions that move the price level (not dividends, meetings, record dates)


def ist_today() -> date:
    return (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()


def jumps(c: list) -> list:
    return [i for i in range(1, len(c)) if c[i] and c[i - 1] and not MOVE[0] <= c[i - 1] / c[i] <= MOVE[1]]


def parse_eod2(text: str) -> list:
    rows = [x.split(",") for x in text.strip().splitlines()[1:]]
    out = []
    for x in rows:
        try:
            out.append((x[0], float(x[4])))
        except (IndexError, ValueError):
            continue
    return out


class Eod2:
    """eod2_data CSVs, at most one request per `pause` seconds. get(sym) -> ("ok", [(date, close)]) | ("missing", None) when
    eod2 has no file (404) | ("error", why) after TRIES attempts."""

    def __init__(self, session=None, pause: float = PAUSE, tries: int = TRIES, sleep=time.sleep, clock=time.monotonic):
        self.s = session or requests.Session()
        self.pause, self.tries, self.sleep, self.clock = pause, tries, sleep, clock
        self.last = None
        self.calls = 0

    def _wait(self):
        if self.last is not None:
            gap = self.pause - (self.clock() - self.last)
            if gap > 0:
                self.sleep(gap)
        self.last = self.clock()

    def get(self, sym: str) -> tuple:
        why = ""
        for i in range(self.tries):
            self._wait()
            self.calls += 1
            try:
                r = self.s.get(EOD2.format(sym.removesuffix(".NS").lower()), timeout=30)
            except requests.RequestException as e:
                why = f"{type(e).__name__}"
            else:
                if r.status_code == 200:
                    rows = parse_eod2(r.text)
                    return ("ok", rows) if rows else ("error", "empty file")
                if r.status_code == 404:
                    return "missing", None
                why = f"http {r.status_code}"
                if r.status_code != 429 and r.status_code < 500:
                    return "error", why
                ra = (r.headers or {}).get("Retry-After", "")
                if ra.isdigit():
                    netlog.retry("other", min(60, int(ra)), again=i < self.tries - 1)  # counted (narrativ/netlog.py)
                    self.sleep(min(60, int(ra)))
                    continue
            if i < self.tries - 1:
                netlog.retry("other", min(60, self.pause * 4 ** i))
                self.sleep(min(60, self.pause * 4 ** i))
        return "error", why


def _moves(xs: list) -> list:
    return [b / a for a, b in zip(xs, xs[1:])]


def check(sym: str, c: list, e: list) -> list:
    """Each jump of the chart closes `c` against eod2's [(date, close)]: dicts with status unadjusted / in_eod2 / not_found / flat."""
    out = []
    ev = [x for _, x in e]
    for i in jumps(c):
        r = round(c[i - 1] / c[i], 3)
        row = {"symbol": sym, "ours": [c[i - 1], c[i]], "ratio": r, "bars_from_end": len(c) - 1 - i}
        ours = _moves(c[i:i + RUN + 1])  # day-to-day moves, not levels: Yahoo-seeded history is also adjusted for dividends
        if len(ours) < 2 or all(abs(x - 1) < 1e-9 for x in ours):
            out.append({**row, "status": "flat"})  # too recent or flat to match
            continue
        hit = next((j for j in range(len(ev) - len(ours) - 1, max(0, len(ev) - RECENT), -1)  # newest first, the chart's span only
                    if all(abs(a - b) <= MATCH for a, b in zip(_moves(ev[j:j + len(ours) + 1]), ours))), None)
        if hit is None:
            out.append({**row, "status": "not_found"})  # eod2 stale, or a different series
            continue
        row.update(date=e[hit][0], eod2=[e[hit - 1][1], e[hit][1]], year_start=e[hit - 1][0][:4] != e[hit][0][:4])
        out.append({**row, "status": "unadjusted" if abs(e[hit - 1][1] / e[hit][1] - 1) <= MATCH_LEVEL else "in_eod2"})
    return out


def _days(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _ratio(subject: str) -> float | None:
    from narrativ.corpfil import split_ratio
    return split_ratio(subject)


def ex_ratios(acts: list) -> dict:
    """{ex date: shares one old share became} from the split / bonus / consolidation subjects, one ratio per kind and date (NSE
    and BSE list the same action), a split and a bonus on one date multiplied (SILVERTUC, ex 6 Mar 2026: bonus 1:1 and Rs 10 to
    Rs 2 = 10), as narrativ/corpfil.py splits() does."""
    day = {}
    for ex, sub, _ in acts:
        if (k := _ratio(sub)) and k > 0:
            day.setdefault(ex, {}).setdefault("bonus" if re.search(r"\bbonus\b", sub, re.I) else "split", k)
    out = {}
    for ex, kinds in day.items():
        r = 1.0
        for k in kinds.values():
            r *= k
        out[ex] = r
    return out


def explain(row: dict, acts: list | None, known: dict) -> tuple:
    """(reason the move is real or None, exchange actions to show with it, ex-dates whose ratio fits the move).
    acts: [[ex date, subject, source]] or None (unavailable)."""
    why = (known.get(row["symbol"]) or {}).get(row["date"])
    if why:
        return f"known real move: {why}", [], []
    acts = acts or []
    dm = [a for a in acts if _DEMERGER.search(a[1]) and _days(a[0], row["date"]) <= DEMERGER_DAYS]
    if dm:
        return f"demerger, ex {dm[0][0]} ({dm[0][2]})", dm, []
    first = (date.fromisoformat(row["date"]) - timedelta(days=30)).isoformat()  # the unadjusted bars are the ones before the ex-date
    fit = sorted(ex for ex, k in ex_ratios(acts).items()
                 if ex >= first and any(abs(row["ratio"] / x - 1) <= RATIO_TOL for x in (k, 1 / k)))
    show = [a for a in acts if _PRICE.search(a[1]) and (a[0] in fit or _days(a[0], row["date"]) <= NEAR_DAYS)]
    return None, show, fit


def repair_note(row: dict, fit: list, listed: bool = True) -> str:
    """Whether narrativ/prices.py repair_splits() covers the move (VERIFIED_SEAMS, the year-start rule, the exchange window)."""
    try:
        from narrativ.prices import VERIFIED_SEAMS, WINDOW_DAYS
    except Exception:  # noqa: BLE001  (pandas / yfinance missing: no note)
        VERIFIED_SEAMS, WINDOW_DAYS = {}, 10
    if any(d == row["date"] for d, _ in VERIFIED_SEAMS.get(row["symbol"], [])):
        return "listed in VERIFIED_SEAMS (narrativ/prices.py)"
    if not fit:
        return "no split or bonus of this ratio listed" if listed else "exchange actions not available"
    if row.get("year_start"):
        return f"first bar of a calendar year, action ex {fit[0]}: narrativ/prices.py _seam takes it (year-start rule)"
    win = [ex for ex in fit if 0 <= (date.fromisoformat(ex) - date.fromisoformat(row["date"])).days <= WINDOW_DAYS + 1]
    if win:
        return f"within {WINDOW_DAYS + 1} days before the ex-date {win[0]}: narrativ/prices.py _seam takes it"
    return f"action ex {fit[0]}, older than the exchange window and not at a year start: needs a VERIFIED_SEAMS entry"


class ExchangeActions:
    """Corporate actions of one stock from NSE (by symbol) and BSE (by scrip code, data/universe_exchange.json), one lookup per
    `pause` seconds. get(sym, since) -> [[ex date, subject, "NSE" | "BSE"]], or None when neither answered."""

    def __init__(self, pause: float = PAUSE):
        self.pause, self.ns, self.codes = pause, None, None

    def _nse(self, sym: str, since: date):
        from narrativ.filings import NSESession
        if self.ns is None:
            self.ns = NSESession()
        x = self.ns.get(NSE_ACTIONS, params={"index": "equities", "symbol": sym.removesuffix(".NS"),
                                             "from_date": f"{since:%d-%m-%Y}", "to_date": f"{ist_today() + timedelta(days=30):%d-%m-%Y}"})
        if x is None:
            return None
        rows = x.get("data", []) if isinstance(x, dict) else (x or [])
        return [[_iso(r.get("exDate")), str(r.get("subject") or "").strip(), "NSE"] for r in rows if _iso(r.get("exDate"))]

    def _bse(self, sym: str, since: date):
        if self.codes is None:
            try:
                u = json.loads(Path("data/universe_exchange.json").read_text())["stocks"]
                self.codes = {s: v[1] for s, v in u.items() if v and len(v) > 1 and v[1]}
            except Exception:  # noqa: BLE001
                self.codes = {}
        code = self.codes.get(sym)
        if not code:
            return None
        from bse import BSE
        Path("data/exchange_tmp").mkdir(parents=True, exist_ok=True)
        with BSE(download_folder=Path("data/exchange_tmp")) as b:
            rows = b.actions(scripcode=str(code)) or []
        out = [[_iso(str(r.get("Ex_date") or "").replace(" ", "-")), str(r.get("Purpose") or "").strip(), "BSE"] for r in rows]
        return [a for a in out if a[0] and a[0] >= since.isoformat()]

    def get(self, sym: str, since: date):
        got, ok = [], False
        for fn in (self._nse, self._bse):
            time.sleep(self.pause)
            try:
                rows = fn(sym, since)
            except Exception as e:  # noqa: BLE001
                print(f"[split-check] {fn.__name__[1:].upper()} actions {sym}: {type(e).__name__}", file=sys.stderr)
                rows = None
            if rows is not None:
                ok = True
                got += [a for a in rows if a not in got]
        return sorted(got) if ok else None


def _iso(s) -> str | None:
    s = str(s or "").strip()
    for f, n in (("%d-%b-%Y", 11), ("%d-%m-%Y", 10), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(s[:n].title(), f).date().isoformat()
        except ValueError:
            continue
    return None


def run(syms: list | None = None, charts: Path | None = None, eod2=None, actions=None, known: dict | None = None,
        today: date | None = None) -> dict:
    """The report: unadjusted moves (with exchange actions), moves explained as real, eod2 coverage. eod2: Eod2-like (.get);
    actions: callable(sym, since) -> [[ex, subject, source]] | None, or None to skip exchange lookups."""
    known = KNOWN_REAL if known is None else known
    charts = charts or CHARTS
    eod2 = eod2 or Eod2()
    today = today or ist_today()
    paths = [charts / f"{s}.json" for s in syms] if syms else sorted(charts.glob("*.NS.json"))
    rep = {"date": today.isoformat(), "charts": len(paths), "with_jumps": 0, "unadjusted": [], "explained": [], "in_eod2": [],
           "not_found": [], "flat": [], "no_eod2": [], "skipped_bse": [], "errors": [], "actions_unavailable": []}
    for p in paths:
        sym = p.name.removesuffix(".json")
        if not sym.endswith(".NS"):
            rep["skipped_bse"].append(sym)
            continue
        try:
            ch = json.loads(p.read_text())
            c = ch["c"]
        except (OSError, ValueError, KeyError) as e:
            rep["errors"].append({"symbol": sym, "why": f"chart unreadable: {type(e).__name__}"})
            continue
        if not jumps(c):
            continue
        rep["with_jumps"] += 1
        status, e = eod2.get(sym)
        if status == "missing":
            rep["no_eod2"].append(sym)
            continue
        if status != "ok":
            rep["errors"].append({"symbol": sym, "why": f"eod2: {e}"})
            continue
        rows = check(sym, c, e)
        acts = None
        if any(r["status"] == "unadjusted" for r in rows) and actions:
            d0 = ch.get("d0") or (today - timedelta(days=400)).isoformat()
            acts = actions(sym, date.fromisoformat(d0) - timedelta(days=30))
            if acts is None:
                rep["actions_unavailable"].append(sym)
        for r in rows:
            if r["status"] != "unadjusted":
                rep[r["status"]].append(r)
                continue
            why, shown, fit = explain(r, acts, known)
            r["actions"] = [{"ex": a[0], "subject": a[1], "source": a[2]} for a in shown]
            if why:
                rep["explained"].append({**r, "why": why})
            else:
                r["note"] = repair_note(r, fit, acts is not None)
                rep["unadjusted"].append(r)
    rep["complete"] = not rep["errors"] and rep["charts"] > 0
    return rep


def markdown(rep: dict) -> str:
    u = rep["unadjusted"]
    lines = [f"Split check of {rep['date']}: {rep['charts']} NSE charts, {rep['with_jumps']} with a one-day move beyond "
             f"{MOVE[0]}-{MOVE[1]}x, compared with eod2_data's split- and bonus-adjusted closes.", ""]
    if u:
        lines += [f"**{len(u)} move(s) UNADJUSTED** (eod2 is level where our chart jumps):", "",
                  "| Stock | Date (eod2) | Our closes | Ratio | eod2 closes | Exchange actions | Note |", "|---|---|---|---|---|---|---|"]
        for r in u:
            acts = "; ".join(f"{a['ex']} {a['subject']} ({a['source']})" for a in r["actions"]) or (
                "not available" if r["symbol"] in rep["actions_unavailable"] else "none listed")
            lines.append(f"| {r['symbol']} | {r['date']} | {r['ours'][0]} -> {r['ours'][1]} | x{r['ratio']} | "
                         f"{r['eod2'][0]} -> {r['eod2'][1]} | {acts} | {r.get('note') or ''} |")
        lines += ["", "Nothing is repaired automatically. Check each move against the exchange's corporate actions, then add a "
                  "`VERIFIED_SEAMS` entry in `narrativ/prices.py` (or a `KNOWN_REAL` entry in `scripts/split_crosscheck.py` for a "
                  "real move)."]
    else:
        lines.append("No UNADJUSTED move.")
    if rep["explained"]:
        lines += ["", "Real moves (not reported): " + "; ".join(f"{r['symbol']} {r['date']} x{r['ratio']}: {r['why']}"
                                                              for r in rep["explained"])]
    lines += ["", f"Also: {len(rep['in_eod2'])} move(s) eod2 shows too, {len(rep['not_found'])} not found in eod2 (stale, or a "
              f"different series), {len(rep['flat'])} too recent to match, {len(rep['no_eod2'])} stock(s) with no eod2 file"
              + (f" ({', '.join(rep['no_eod2'])})" if rep["no_eod2"] else "") + "."]
    if rep["errors"]:
        lines.append(f"Not checked ({len(rep['errors'])}): " + ", ".join(f"{x['symbol']} ({x['why']})" for x in rep["errors"]))
    lines += ["", "Written by the weekly split check (`scripts/split_crosscheck.py`, `.github/workflow-src/split-check.yml`); it "
              "closes this issue when a complete check finds no UNADJUSTED move."]
    return "\n".join(lines)


def sync_issue(rep: dict, gh=None) -> str:
    """One open issue labelled LABEL while anything is UNADJUSTED; closed by a complete check that finds nothing."""
    tok, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("ISSUE_REPO", "")
    if not (tok and repo):
        return "issue: not configured"
    s = gh or requests.Session()
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    r = s.get(f"{GH}/repos/{repo}/issues", params={"labels": LABEL, "state": "open", "per_page": 5}, headers=h, timeout=30)
    if r.status_code != 200:
        return f"issue: list failed (http {r.status_code}), nothing changed"
    open_ = [x for x in r.json() if not x.get("pull_request")]
    body = markdown(rep)
    if rep["unadjusted"]:
        if open_:
            n = open_[0]["number"]
            s.patch(f"{GH}/repos/{repo}/issues/{n}", json={"body": body}, headers=h, timeout=30)
            s.post(f"{GH}/repos/{repo}/issues/{n}/comments", json={"body": body}, headers=h, timeout=30)
            return f"issue #{n} updated"
        r = s.post(f"{GH}/repos/{repo}/issues", json={"title": TITLE, "body": body, "labels": [LABEL]}, headers=h, timeout=30)
        return f"issue opened (http {r.status_code})"
    if not rep["complete"]:
        return f"check incomplete ({len(rep['errors'])} not checked): issue left as it is"
    for x in open_:
        s.post(f"{GH}/repos/{repo}/issues/{x['number']}/comments", json={"body": "No UNADJUSTED move now.\n\n" + body},
               headers=h, timeout=30)
        s.patch(f"{GH}/repos/{repo}/issues/{x['number']}", json={"state": "closed", "state_reason": "completed"}, headers=h, timeout=30)
    return f"{len(open_)} issue(s) closed" if open_ else "no open issue"


def done_today(out: Path, today: date) -> bool:
    try:
        x = json.loads(out.read_text())
    except (OSError, ValueError):
        return False
    return x.get("date") == today.isoformat() and bool(x.get("complete"))


def main(argv: list) -> int:
    ap = argparse.ArgumentParser(description="Cross-check chart jumps against eod2_data's adjusted closes")
    ap.add_argument("symbols", nargs="*")
    ap.add_argument("--out", type=Path, help="write the JSON report here")
    ap.add_argument("--md", type=Path, help="write the Markdown report here")
    ap.add_argument("--issue", action="store_true", help="open / update / close the split-check GitHub issue")
    ap.add_argument("--skip-if-done", action="store_true", help="exit when --out holds a complete check dated today (IST)")
    a = ap.parse_args(argv)
    if a.skip_if_done and a.out and done_today(a.out, ist_today()):
        print(f"[split-check] {a.out} already holds today's complete check: skipped")
        return 0
    rep = run(a.symbols or None, actions=ExchangeActions().get)
    md = markdown(rep)
    print(md)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(rep, indent=1, ensure_ascii=False) + "\n")
    if a.md:
        a.md.write_text(md + "\n")
    if a.issue:
        try:
            print(f"[split-check] {sync_issue(rep)}")
        except Exception as e:  # noqa: BLE001  the report is still written
            print(f"[split-check] issue not updated: {type(e).__name__}")
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ:  # counts only (public run page)
        with open(summ, "a") as f:
            f.write(f"Split check {rep['date']}: {rep['with_jumps']} of {rep['charts']} NSE charts with a jump, "
                    f"{len(rep['unadjusted'])} unadjusted, {len(rep['explained'])} real, {len(rep['errors'])} not checked\n")
    return 0


if __name__ == "__main__":
    netlog.job("split_check")  # requests per source -> data/netlog/split_check.jsonl, committed with the report (split-check.yml)
    sys.exit(main(sys.argv[1:]))
