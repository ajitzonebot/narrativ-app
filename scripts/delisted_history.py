"""Delisted and disappeared NSE stocks for the earlier-period ranking test (BENCHMARK.md "Earlier period, delisted
included"): their daily prices from NSE's own end-of-day files, their corporate actions, and their quarterly results.

    python scripts/delisted_history.py bhav       # NSE daily bhavcopies 2019 onward -> data/study_cache/bhav_hist/ (gitignored)
    python scripts/delisted_history.py table      # one long table of every EQ / BE / BZ row -> data/study_cache/bhav_eq.pkl
    python scripts/delisted_history.py gone       # symbols that traded in the window and no longer trade -> data/replay/2022_2024/delisted_list.json
    python scripts/delisted_history.py fin        # their quarterly results (narrativ/histfin.backfill) -> data/replay/2022_2024/delisted_fin.json.gz
    python scripts/delisted_history.py meta       # their BSE industry / sector -> data/replay/2022_2024/delisted_meta.json
    python scripts/delisted_history.py actions    # their corporate actions and why they stopped trading (NSE APIs)
    python scripts/delisted_history.py prices     # adjusted daily prices for them -> data/study_cache/delisted_*.pkl
    python scripts/delisted_history.py yahoo-fix --ohlc .../ohlc_winners.pkl --prices .../prices_10y.pkl
                                                  # repaired copies of the Yahoo caches -> data/study_cache/*_fixed.pkl
    python scripts/delisted_history.py bias       # how many scored stocks later disappeared -> data/replay/2022_2024/delisted_bias.json

Sources (all public, no login): NSE archives (nsearchives.nseindia.com) bhavcopies, the old daily format
content/historical/EQUITIES/YYYY/MON/cmDDMONYYYYbhav.csv.zip up to 5 Jul 2024 and products/content/sec_bhavdata_full_DDMMYYYY.csv
after it; content/equities/symbolchange.csv (symbol changes) and content/equities/delisted.csv (NSE's delisting list, which
stops in Nov 2020); the corporate actions and results APIs on www.nseindia.com that narrativ/corpfil.py and narrativ/filings.py
already use. NSE publishes these under its website terms of use (no open-data licence): research use here, raw files are kept
in the gitignored cache, only derived tables are committed.

The bhavcopy close is not adjusted for splits or bonuses (IRCTC, 1:5 split ex 28 Oct 2021: PREVCLOSE 4130.15 on the ex-date in
both formats), so `prices` re-bases the history before each split / bonus ex-date from NSE's corporate actions (the ratio from
narrativ/corpfil.split_ratio, applied only when the day's move matches it, as narrativ/prices.repair_splits does) and builds an
"Adj Close" that also takes out cash dividends (Yahoo's convention), so delisted stocks are measured like the survivors.
Research only: nothing in the pipeline or the app reads these files.
"""
import argparse
import csv
import gzip
import io
import json
import re
import sys
import time
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/study_cache/bhav_hist"
TABLE = ROOT / "data/study_cache/bhav_eq.pkl"
ACTS = ROOT / "data/study_cache/delisted_actions.json"
OHLC = ROOT / "data/study_cache/delisted_ohlc.pkl"           # for the replay (scoring)
RET = ROOT / "data/study_cache/delisted_prices.pkl"          # for the reports: exit at the last close
RET_FORCED = ROOT / "data/study_cache/delisted_prices_forced0.pkl"  # forced exits worth nothing
FIN_CACHE = ROOT / "data/study_cache/delisted_fin"
OUT_DIR = ROOT / "data/replay/2022_2024"
GONE = OUT_DIR / "delisted_list.json"
FIN = OUT_DIR / "delisted_fin.json.gz"
META = OUT_DIR / "delisted_meta.json"
WIN = ("2022-11-01", "2025-01-31")  # month ends Nov 2022 to Jan 2025 (BENCHMARK.md, earlier period)
HIST_FROM, DAILY_FROM = "2019-03-31", "2022-12-31"
FORCED = ("insolvency", "compulsory delisting", "suspended")
ARCH = "https://nsearchives.nseindia.com"
OLD_LAST = date(2024, 7, 5)  # the last old-format file NSE serves; sec_bhavdata_full after it
SERIES = ("EQ", "BE", "BZ")
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}


def log(*a):
    print(*a, flush=True)


# ---- bhav -------------------------------------------------------------------------------------------------------------
def _name(d: date) -> tuple[str, str]:
    if d <= OLD_LAST:
        mon = d.strftime("%b").upper()
        return f"cm{d:%d}{mon}{d:%Y}bhav.csv.zip", f"{ARCH}/content/historical/EQUITIES/{d:%Y}/{mon}/cm{d:%d}{mon}{d:%Y}bhav.csv.zip"
    return f"sec_{d:%Y%m%d}.csv.gz", f"{ARCH}/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv"


def bhav(cache: Path, start: date, end: date, sleep: float) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers.update(UA)
    d, got, none = start, 0, 0
    while d <= end:
        if d.weekday() < 5:
            name, url = _name(d)
            p = cache / name
            if not p.exists():
                for i in range(4):
                    try:
                        r = s.get(url, timeout=60)
                    except requests.RequestException:
                        time.sleep(5 * (i + 1))
                        continue
                    if r.status_code == 404 or (r.status_code == 200 and r.content[:1] == b"<"):
                        p.write_bytes(b"")  # no file that day (holiday)
                        none += 1
                        break
                    if r.status_code == 200:
                        p.write_bytes(r.content if name.endswith(".zip") else gzip.compress(r.content))
                        got += 1
                        break
                    time.sleep(5 * (i + 1))
                time.sleep(sleep)
                if (got + none) % 100 == 0:
                    log(f"[bhav] {d}: {got} files, {none} holidays")
        d += timedelta(days=1)
    log(f"[bhav] done: {got} new files, {none} days without a file")


def _rows(p: Path):
    raw = p.read_bytes()
    if not raw:
        return
    if p.name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            txt = z.read(z.namelist()[0]).decode("latin1")
        for r in csv.DictReader(io.StringIO(txt)):
            if r.get("SERIES") in SERIES:
                yield (r["TIMESTAMP"], r["SYMBOL"], r["SERIES"], r["OPEN"], r["HIGH"], r["LOW"], r["CLOSE"], r["PREVCLOSE"],
                       r["TOTTRDQTY"], float(r["TOTTRDVAL"]) / 1e7, r.get("ISIN"))
    else:
        txt = gzip.decompress(raw).decode("latin1")
        rd = csv.reader(io.StringIO(txt))
        head = [h.strip() for h in next(rd)]
        ix = {h: i for i, h in enumerate(head)}
        for row in rd:
            row = [c.strip() for c in row]  # noqa: PLW2901
            if len(row) < len(head) or row[ix["SERIES"]] not in SERIES:
                continue
            yield (row[ix["DATE1"]], row[ix["SYMBOL"]], row[ix["SERIES"]], row[ix["OPEN_PRICE"]], row[ix["HIGH_PRICE"]],
                   row[ix["LOW_PRICE"]], row[ix["CLOSE_PRICE"]], row[ix["PREV_CLOSE"]], row[ix["TTL_TRD_QNTY"]],
                   float(row[ix["TURNOVER_LACS"]] or 0) / 100, None)


def table(cache: Path, out: Path) -> None:
    recs = []
    files = sorted(cache.iterdir())
    for i, p in enumerate(files):
        recs.extend(_rows(p))
        if i % 250 == 0:
            log(f"[table] {i}/{len(files)} files, {len(recs)} rows")
    df = pd.DataFrame(recs, columns=["date", "s", "series", "open", "high", "low", "close", "prev", "qty", "value_cr", "isin"])
    df["date"] = pd.to_datetime(df["date"], format="mixed", dayfirst=True)
    for c in ("open", "high", "low", "close", "prev", "qty"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # a symbol in two series on one day (rare: EQ and BE): keep EQ, then BE, then BZ, as narrativ/bhav.nse does
    df["rank"] = df["series"].map({k: i for i, k in enumerate(SERIES)})
    df = df.sort_values(["s", "date", "rank"]).drop_duplicates(["s", "date"]).drop(columns="rank")
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_pickle(out)
    log(f"[table] {len(df)} rows, {df['s'].nunique()} symbols, {df['date'].min().date()} to {df['date'].max().date()} -> {out}")


# ---- gone -------------------------------------------------------------------------------------------------------------
def _csv(cache: Path, name: str) -> list[list[str]]:
    p = cache / name
    if not p.exists():
        r = requests.get(f"{ARCH}/content/equities/{name}", headers=UA, timeout=60)
        r.raise_for_status()
        p.write_bytes(r.content)
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(p.read_bytes().decode("latin1"))) if row]


def gone(cache: Path, tab: Path, out: Path) -> dict:
    """Symbols with an EQ / BE / BZ trade inside the window that no longer trade on NSE (no trade in the last 10 sessions of
    the table, also not under a new symbol from NSE's symbol-change list). `liquid`: a 63-session median turnover of at least
    Rs 1 crore a day at some point in 2020-2024, the rule data/benchmark/histfin_symbols.json used for the survivors' history
    backfill."""
    df = pd.read_pickle(tab)
    days = sorted(df["date"].unique())
    alive = set(df[df["date"].isin(days[-10:])]["s"])
    chg = {}
    for r in _csv(cache, "symbolchange.csv")[1:]:
        if len(r) >= 4 and r[1] and r[2]:
            chg[r[1]] = r[2]
    nse_delisted = {r[0]: {"date": r[2], "type": r[3]} for r in _csv(cache, "delisted.csv")[1:] if len(r) >= 4}

    def final(s: str) -> str:
        seen = set()
        while s in chg and s not in seen:
            seen.add(s)
            s = chg[s]
        return s

    g = df[~df["s"].str.contains(r"-RE\d*$", regex=True)].groupby("s").agg(first=("date", "min"), last=("date", "max"))  # rights entitlements
    g["final"] = [final(s) for s in g.index]
    g = g[~g.index.isin(alive) & ~g["final"].isin(alive)]
    chains = g.groupby("final").agg(first=("first", "min"), last=("last", "max"))
    chains = chains[(chains["last"] >= WIN[0]) & (chains["first"] <= WIN[1])]
    members = {f: sorted(g.index[g["final"] == f]) for f in chains.index}
    stocks = {}
    for f, row in chains.iterrows():
        d = df[df["s"].isin(members[f])].sort_values("date")
        liq = d[(d["date"] >= "2019-10-01") & (d["date"] <= "2024-12-31")]
        med = liq["value_cr"].rolling(63, min_periods=63).median()
        isin = d["isin"].dropna()
        stocks[f"{f}.NS"] = {
            "symbols": members[f], "isin": isin.iloc[-1] if len(isin) else None, "first": str(row["first"].date()),
            "last": str(row["last"].date()), "days": int(len(d)), "last_series": d["series"].iloc[-1],
            "last_close": float(d["close"].iloc[-1]),
            "liquid": bool(((med >= 1) & (liq["date"] >= "2020-01-01")).any()),
            "median_turnover_cr_last_63": round(float(d["value_cr"].tail(63).median()), 3),
            "nse_delisted_list": nse_delisted.get(f)}
    res = {"generated": date.today().isoformat(), "window": list(WIN), "table_last": str(days[-1].date()),
           "rule": "EQ / BE / BZ trade inside the window, no trade in the last 10 sessions (also not under a new symbol)",
           "count": len(stocks), "liquid": sum(v["liquid"] for v in stocks.values()), "stocks": stocks}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    log(f"[gone] {len(stocks)} symbols gone ({res['liquid']} liquid at some point in 2020-2024) -> {out}")
    return res


# ---- fin --------------------------------------------------------------------------------------------------------------
def fin(lst: Path, cache: Path, out: Path, minutes: float, only: str | None) -> None:
    """Quarterly results of the gone stocks with narrativ/histfin.backfill (NSE results API + XBRL, declared-period parser),
    one record per stock in `cache`, packed into `out`. Quarters kept as the survivors have them in the replay: from Mar 2019
    for a liquid stock (the history backfill's scope and depth), from DAILY_FROM otherwise (the daily store's 16 quarters
    start there for most survivors)."""
    from narrativ import filings as F
    from narrativ import histfin
    stocks = json.loads(lst.read_text())["stocks"]
    cache.mkdir(parents=True, exist_ok=True)
    ns, t0, n = F.NSESession(), time.time(), 0
    for s, v in stocks.items():
        if only and (only == "liquid") != v["liquid"]:
            continue
        p = cache / f"{s}.json"
        if p.exists() and json.loads(p.read_text()).get("done"):
            continue
        if time.time() - t0 > minutes * 60:
            break
        histfin.FROM_QE = HIST_FROM if v["liquid"] else DAILY_FROM
        try:
            rec = histfin.backfill(s, ns)
        except Exception as e:  # noqa: BLE001
            log(f"[fin] {s}: {e}")
            continue
        rec["from_qe"] = histfin.FROM_QE
        p.write_text(json.dumps(rec, separators=(",", ":")))
        n += 1
        if n % 10 == 0:
            log(f"[fin] {n} stocks, {ns.calls} requests, {time.time() - t0:.0f}s")
    pack = {}
    for s in stocks:
        p = cache / f"{s}.json"
        if p.exists():
            r = json.loads(p.read_text())
            if r.get("quarters"):
                pack[s] = {k: r[k] for k in ("symbol", "quarters", "basis", "status", "from_qe") if k in r}
    out.write_bytes(gzip.compress(json.dumps(pack, separators=(",", ":")).encode()))
    log(f"[fin] {n} fetched this run; {len(pack)} of {len(stocks)} gone stocks have quarterly results -> {out}")


# ---- meta -------------------------------------------------------------------------------------------------------------
def meta(lst: Path, cache: Path, out: Path) -> None:
    """Industry and sector of the gone stocks from BSE's 4-level classification (bse library equityMetaInfo, as
    narrativ/classify.py), by ISIN -> BSE scrip code from BSE bhavcopies taken while they still traded."""
    import tempfile

    from bse import BSE
    stocks = json.loads(lst.read_text())["stocks"]
    code = {}
    h = {**UA, "Referer": "https://www.bseindia.com/"}
    for name in ("EQ_ISINCODE_021122.zip", "EQ_ISINCODE_010623.zip", "EQ_ISINCODE_011223.zip",
                 "BhavCopy_BSE_CM_0_0_0_20240603_F_0000.CSV", "BhavCopy_BSE_CM_0_0_0_20250602_F_0000.CSV"):
        p = cache / f"bse_{name}"
        if not p.exists():
            r = requests.get(f"https://www.bseindia.com/download/BhavCopy/Equity/{name}", headers=h, timeout=60)
            p.write_bytes(r.content if r.status_code == 200 and r.content[:1] != b"<" else b"")
        raw = p.read_bytes()
        if not raw:
            continue
        txt = zipfile.ZipFile(io.BytesIO(raw)).read(zipfile.ZipFile(io.BytesIO(raw)).namelist()[0]).decode("latin1") \
            if name.endswith(".zip") else raw.decode("latin1")
        for r in csv.DictReader(io.StringIO(txt)):
            r = {k.strip(): (v or "").strip() for k, v in r.items() if k}  # noqa: PLW2901
            isin, c = r.get("ISIN_CODE") or r.get("ISIN"), r.get("SC_CODE") or r.get("FinInstrmId")
            if isin and c:
                code.setdefault(isin, c)
    b = BSE(tempfile.mkdtemp())
    res = {}
    for s, v in stocks.items():
        c = code.get(v.get("isin") or "")
        x = {}
        if c:
            try:
                x = b.equityMetaInfo(c) or {}
            except Exception:  # noqa: BLE001
                x = {}
            time.sleep(0.3)
        res[s] = {"i": x.get("IGroup") or None, "sec": x.get("Sector") or None, "b": x.get("ISubGroup") or x.get("Industry") or None,
                  "bse": c}
    b.exit()
    out.write_text(json.dumps(res, indent=0, sort_keys=True))
    log(f"[meta] {sum(1 for v in res.values() if v['sec'])} of {len(res)} with a BSE sector -> {out}")


# ---- actions ----------------------------------------------------------------------------------------------------------
REASONS = (  # first match over the announcements around the last trade, newest first
    ("merger", re.compile(r"amalgamation|merger|scheme of arrangement|hive ?off|demerger", re.I)),
    ("insolvency", re.compile(r"resolution plan|insolvency|liquidat|\bcirp\b|\bnclt\b", re.I)),
    ("voluntary delisting", re.compile(r"voluntary delisting|delisting offer|reverse book|delisting regulations|exit offer", re.I)),
    ("compulsory delisting", re.compile(r"compulsory delisting|compulsorily delisted", re.I)),
    ("suspended", re.compile(r"suspension of trading|suspended|penal action|non-?compliance", re.I)),
)


def reason(rows: list[dict]) -> tuple[str, str]:
    """Why a stock stopped trading, from its NSE announcements (desc + text), newest first: the first REASONS pattern found
    in the 15 newest; "unknown" when none matches. A best effort: wording varies and is not checked by hand."""
    for x in rows[:15]:
        t = f"{x.get('desc') or ''} {x.get('attchmntText') or ''}"
        for k, rx in REASONS:
            if rx.search(t):
                return k, t.strip()[:160]
    return "unknown", ""


def actions(lst: Path, out: Path) -> None:
    from narrativ import filings as F
    data = json.loads(lst.read_text())
    st = json.loads(out.read_text()) if out.exists() else {}
    ns = F.NSESession()
    for s, v in data["stocks"].items():
        if s in st:
            continue
        acts, ann = [], []
        for sym in v["symbols"]:
            x = ns.get(F.BASE + "/api/corporates-corporateActions", {"index": "equities", "symbol": sym})
            acts += [{"ex": r.get("exDate"), "sub": (r.get("subject") or "").strip()[:200]} for r in (x if isinstance(x, list) else [])]
            last = date.fromisoformat(v["last"])
            y = ns.get(F.BASE + "/api/corporate-announcements",
                       {"index": "equities", "symbol": sym, "from_date": f"{last - timedelta(days=150):%d-%m-%Y}",
                        "to_date": f"{last + timedelta(days=60):%d-%m-%Y}"})
            ann += [{"dt": r.get("an_dt"), "desc": r.get("desc"), "attchmntText": (r.get("attchmntText") or "")[:300]}
                    for r in (y if isinstance(y, list) else (y or {}).get("data") or [])]
            time.sleep(0.35)
        st[s] = {"actions": acts, "announcements": ann[:40]}
        out.write_text(json.dumps(st))
    for s, v in data["stocks"].items():
        v["reason"], v["reason_text"] = reason(st.get(s, {}).get("announcements") or [])
    data["reasons"] = {k: sum(1 for v in data["stocks"].values() if v["reason"] == k) for k in [r[0] for r in REASONS] + ["unknown"]}
    lst.write_text(json.dumps(data, indent=1))
    log(f"[actions] {len(st)} stocks; reasons {data['reasons']} -> {lst}")


# ---- prices -----------------------------------------------------------------------------------------------------------
_DIV = re.compile(r"dividend[^/]*?(?:rs|re|inr)\.?\s*(\d+(?:\.\d+)?)", re.I)


def adjust(d: pd.DataFrame, acts: list[dict]) -> tuple[pd.DataFrame, list]:
    """Raw bhavcopy rows (date-indexed open / high / low / close / qty) -> Open High Low Close Volume re-based for splits and
    bonuses, plus "Adj Close" that also takes out cash dividends. A split / bonus is applied when the close before the ex-date
    over the close on it is within 15% of the ratio (narrativ/prices.SPLIT_TOL; same test as prices.repair_splits); one that
    does not match is listed and left alone. A demerger (no ratio in NSE's subject) takes the fall on its ex-date as the value
    spun off (the ex-day return is set to zero). Dividend factor 1 - amount / close before the ex-date (raw prices)."""
    from narrativ import corpfil, prices
    o = pd.DataFrame({"Open": d["open"], "High": d["high"], "Low": d["low"], "Close": d["close"], "Volume": d["qty"]}).astype("float64")
    raw = o["Close"].copy()
    day: dict = {}
    divs: dict = {}
    demerger: set = set()
    for a in acts:
        ex = corpfil._d(a.get("ex"))
        if not ex:
            continue
        sub = a.get("sub") or ""
        if k := corpfil.split_ratio(sub):
            day.setdefault(ex, {}).setdefault("bonus" if re.search(r"\bbonus\b", sub, re.I) else "split", k)
        elif re.search(r"demerger", sub, re.I):
            demerger.add(ex)
        elif re.search(r"dividend", sub, re.I):
            divs[ex] = divs.get(ex, 0.0) + sum(float(x) for x in _DIV.findall(sub))
    log_ = []
    for ex, ks in sorted(day.items()):
        k = float(pd.Series(list(ks.values())).prod())
        t = pd.Timestamp(ex)
        before, after = raw[raw.index < t], raw[raw.index >= t]
        if not len(before) or not len(after) or k == 1:
            continue
        ok = abs((before.iloc[-1] / after.iloc[0]) / k - 1) <= prices.SPLIT_TOL
        log_.append([ex, round(k, 4), bool(ok)])
        if ok:
            m = o.index < t
            o.loc[m, ["Open", "High", "Low", "Close"]] /= k
            o.loc[m, "Volume"] *= k
    for ex in sorted(demerger):  # the spun-off value is not in the subject: the fall on the ex-date is taken as all of it
        t = pd.Timestamp(ex)
        before, after = o["Close"][o.index < t], o["Close"][o.index >= t]
        if len(before) and len(after) and after.iloc[0] < before.iloc[-1]:
            k = float(before.iloc[-1] / after.iloc[0])
            o.loc[o.index < t, ["Open", "High", "Low", "Close"]] /= k
            log_.append([ex, round(k, 4), True, "demerger"])
    adj = o["Close"].copy()
    for ex, amt in sorted(divs.items()):
        t = pd.Timestamp(ex)
        before = raw[raw.index < t]
        if amt > 0 and len(before) and before.iloc[-1] > amt:
            adj[adj.index < t] *= 1 - amt / before.iloc[-1]
    o["Adj Close"] = adj
    return o, log_


def build_prices(tab: Path, lst: Path, acts_path: Path, ohlc_out: Path, ret_out: Path, forced_out: Path) -> None:
    """OHLC store for the replay (as traded, re-based for splits / bonuses) and two return stores for the reports: after the
    last trade the price is held flat to the end of the table (exit at the last close: the portfolio test and alphalens then
    count the stock's real path to its last day instead of dropping it), or, for the forced exits (`forced`), set to 0.01% of
    the last close the day after (shareholders lose what was left)."""
    df = pd.read_pickle(tab)
    data = json.loads(lst.read_text())
    acts = json.loads(acts_path.read_text())
    cal = pd.DatetimeIndex(sorted(df["date"].unique()))
    ohlc, ret, forced, logs = {}, {}, {}, {}
    for s, v in data["stocks"].items():
        v["forced"] = v.get("reason") in FORCED or (v.get("reason") == "unknown" and v.get("last_series") == "BZ")
        d = df[df["s"].isin(v["symbols"])].sort_values("date").drop_duplicates("date", keep="last").set_index("date")
        o, lg = adjust(d, (acts.get(s) or {}).get("actions") or [])
        if lg:
            logs[s] = lg
        ohlc[s] = o[["Open", "High", "Low", "Close", "Volume"]]
        after = cal[cal > o.index[-1]]
        tail = pd.DataFrame({"Close": o["Close"].iloc[-1], "Adj Close": o["Adj Close"].iloc[-1], "Volume": 0.0}, index=after)
        r = pd.concat([o[["Close", "Adj Close", "Volume"]], tail])
        ret[s] = r
        if v["forced"] and len(after):
            f = r.copy()
            f.loc[after, ["Close", "Adj Close"]] *= 1e-4
            forced[s] = f
        else:
            forced[s] = r
    pd.to_pickle(ohlc, ohlc_out)
    pd.to_pickle(ret, ret_out)
    pd.to_pickle(forced, forced_out)
    bad = {s: [x for x in lg if not x[2]] for s, lg in logs.items() if any(not x[2] for x in lg)}
    data["splits_bonuses"] = {s: lg for s, lg in logs.items()}
    data["forced_rule"] = f"reason in {list(FORCED)}, or reason unknown and last traded in the BZ series"
    lst.write_text(json.dumps(data, indent=1))
    log(f"[prices] {len(ohlc)} stocks; splits / bonuses applied {sum(x[2] for lg in logs.values() for x in lg)}, "
        f"not matching the price move {sum(len(x) for x in bad.values())} {bad}; forced exits "
        f"{sum(1 for v in data['stocks'].values() if v['forced'])}")


# ---- bias -------------------------------------------------------------------------------------------------------------
def bias(scores: Path, lst: Path, prices: Path, out: Path) -> dict:
    """How big the survivor bias is in the replay with delisted stocks included: per month end, how many scored stocks,
    candidates and Top 10 picks later stopped trading, and their 6-month forward return (exit at the last close, and with
    forced exits worth nothing) against the stocks that survived. Forward returns from the month-end close, 126 trading days,
    Adj Close (survivors: the Yahoo store; gone: the bhavcopy-built stores)."""
    sc = pd.read_csv(scores)
    data = json.loads(lst.read_text())["stocks"]
    sc["gone"] = sc["s"].isin(data)
    surv = pickle_load(prices)
    stores = {"exit at last close": {**surv, **pickle_load(RET)}, "forced exits worth nothing": {**surv, **pickle_load(RET_FORCED)}}

    def fwd(store: dict, s: str, T: str, n: int = 126) -> float | None:
        d = store.get(s)
        if d is None:
            return None
        c = d["Adj Close"] if "Adj Close" in d.columns else d["Close"]
        c = c[~c.index.duplicated()].dropna()
        i = c.index.searchsorted(pd.Timestamp(T), side="right") - 1
        if i < 0 or i + n >= len(c) or c.index[i] < pd.Timestamp(T) - pd.Timedelta(days=7):
            return None
        return float(c.iloc[i + n] / c.iloc[i] - 1)

    for k, st in stores.items():
        sc[k] = [fwd(st, s, T) for s, T in zip(sc["s"], sc["date"])]
    by_month = []
    for T, g in sc.groupby("date"):
        by_month.append({"date": T, "scored": int(len(g)), "scored_gone_later": int(g["gone"].sum()),
                         "candidates": int(g["cand"].sum()), "candidates_gone_later": int((g["gone"] & (g["cand"] == 1)).sum()),
                         "top10_gone_later": int((g["gone"] & g["top10"].notna()).sum())})

    def grp(m) -> dict:
        x = sc[m]
        o = {"stock_months": int(len(x)), "stocks": int(x["s"].nunique())}
        for k in stores:
            v = x[k].dropna()
            o[k] = {"n": int(len(v)), "mean_pct": round(100 * v.mean(), 2) if len(v) else None,
                    "median_pct": round(100 * v.median(), 2) if len(v) else None}
        return o

    gone_scored = sorted(sc[sc["gone"]]["s"].unique())
    res = {"generated": date.today().isoformat(), "scores": str(scores.relative_to(ROOT)), "horizon_trading_days": 126,
           "gone_in_list": len(data), "gone_scored": len(gone_scored),
           "gone_scored_by_reason": {r: sum(1 for s in gone_scored if data[s].get("reason") == r)
                                     for r in sorted({v.get("reason") for v in data.values()})},
           "gone_ever_candidate": sorted(sc[sc["gone"] & (sc["cand"] == 1)]["s"].unique()),
           "gone_ever_top10": sorted(sc[sc["gone"] & sc["top10"].notna()]["s"].unique()),
           "groups": {"scored, survived": grp(~sc["gone"]), "scored, gone later": grp(sc["gone"]),
                      "scored, gone later, forced exit": grp(sc["gone"] & sc["s"].map(lambda s: bool((data.get(s) or {}).get("forced")))),
                      "candidates, survived": grp(~sc["gone"] & (sc["cand"] == 1)),
                      "candidates, gone later": grp(sc["gone"] & (sc["cand"] == 1))},
           "by_month": by_month}
    out.write_text(json.dumps(res, indent=1))
    log(f"[bias] {res['gone_scored']} gone stocks scored at some month end; {len(res['gone_ever_candidate'])} ever a candidate, "
        f"{len(res['gone_ever_top10'])} ever in the Top 10 -> {out}")
    return res


def pickle_load(p: Path) -> dict:
    return pd.read_pickle(p)


# ---- yahoo-fix --------------------------------------------------------------------------------------------------------
SEAM = 1.25  # a one-day move of more than 25% either way that NSE's own close-to-close move does not show (by 25%+)


def seams(y: pd.Series, b: pd.Series) -> list[tuple[pd.Timestamp, float]]:
    """One-day moves in a Yahoo close series `y` that the exchange's raw close-to-close move `b` does not show: [(day, factor)]
    where factor = Yahoo move / NSE move; multiplying the Yahoo bars before `day` by it makes that day's move the exchange's.
    Compared on the days both have. Yahoo adjusts some splits only within calendar-year chunks of its history (narrativ/prices.py
    _seam: GPIL.NS x5 fall on 1 Jan 2024, split ex 4 Oct 2024), which shows as a crash or jump on a day NSE traded flat. A real
    split shows the other way round (NSE's raw close falls, Yahoo's adjusted one does not) and is left alone."""
    import math
    y, b = y.dropna(), b.dropna()
    ix = y.index.intersection(b.index)
    if len(ix) < 2:
        return []
    ry = (y.reindex(ix) / y.reindex(ix).shift(1)).iloc[1:]
    rb = (b.reindex(ix) / b.reindex(ix).shift(1)).iloc[1:]
    out = []
    for p, d in zip(ix[:-1], ix[1:]):
        if (d - p).days > 5:  # a trading gap (suspension, relisting): no one-day move to compare
            continue
        a, c = float(ry[d]), float(rb[d])
        if a > 0 and c > 0 and abs(math.log(a)) > math.log(SEAM) and abs(math.log(a / c)) > math.log(SEAM):
            out.append((d, a / c))
    return out


def demergers(path: Path = ROOT / "data/study_cache/nse_demergers.json") -> dict:
    """{symbol.NS: [ex dates]} of demergers 2019 onward from NSE's market-wide corporate actions (a year per request)."""
    if path.exists():
        return json.loads(path.read_text())
    from narrativ import corpfil
    from narrativ import filings as F
    ns, out = F.NSESession(), {}
    for a, b in corpfil._ranges(date(2019, 1, 1), date.today(), 365):
        x = ns.get(F.BASE + "/api/corporates-corporateActions",
                   {"index": "equities", "from_date": f"{a:%d-%m-%Y}", "to_date": f"{b:%d-%m-%Y}"})
        if x is None:
            raise RuntimeError(f"corporate actions {a}..{b} failed")
        for r in corpfil._rows(x):
            if re.search(r"demerger", r.get("subject") or "", re.I) and (ex := corpfil._d(r.get("exDate"))):
                out.setdefault(f"{r.get('symbol')}.NS", [])
                if ex not in out[f"{r.get('symbol')}.NS"]:
                    out[f"{r.get('symbol')}.NS"].append(ex)
        time.sleep(1)
    path.write_text(json.dumps(out, indent=0, sort_keys=True))
    return out


def yahoo_fix(tab: Path, ohlc_in: Path, prices_in: Path, ohlc_out: Path, prices_out: Path, log_out: Path) -> None:
    """Copies of the Yahoo caches with the seams `seams` finds re-based, and demergers treated as `adjust` treats them for the
    delisted stocks (Yahoo leaves the fall on the ex-date in its history). The caches in the main checkout are only read."""
    df = pd.read_pickle(tab)
    chg = {r[1]: r[2] for r in _csv(CACHE, "symbolchange.csv")[1:] if len(r) >= 4 and r[1] and r[2]}

    def final(s: str) -> str:
        seen = set()
        while s in chg and s not in seen:
            seen.add(s)
            s = chg[s]
        return s

    df["f"] = df["s"].map(final)
    raw = {f"{f}.NS": g.drop_duplicates("date", keep="last").set_index("date")["close"] for f, g in df.groupby("f")}
    dem = demergers()
    fixed: dict = {}
    for path, out, cols, vol in ((ohlc_in, ohlc_out, ["Open", "High", "Low", "Close"], True),
                                 (prices_in, prices_out, ["Close", "Adj Close"], False)):
        store = pd.read_pickle(path)
        for s, d in store.items():
            if s not in raw or d is None or not len(d):
                continue
            d = d[~d.index.duplicated(keep="last")].sort_index().astype("float64")
            hits = seams(d["Close"], raw[s])
            for day, k in hits:
                m = d.index < day
                d.loc[m, cols] = d.loc[m, cols] * k
                if vol:
                    d.loc[m, "Volume"] = d.loc[m, "Volume"] / k
            for ex in dem.get(s, []):  # as `adjust` does for the delisted stocks: the ex-date fall is the value spun off
                t = pd.Timestamp(ex)
                before, after = d["Close"][d.index < t], d["Close"][d.index >= t]
                if len(before) and len(after) and after.iloc[0] < before.iloc[-1] and after.index[0] - t < pd.Timedelta(days=5):
                    k = float(after.iloc[0] / before.iloc[-1])
                    d.loc[d.index < t, cols] = d.loc[d.index < t, cols] * k
                    hits.append((t, 1 / k))
            if hits:
                store[s] = d
                fixed.setdefault(s, {})[path.name] = [[str(x.date()), round(k, 4)] for x, k in hits]
        pd.to_pickle(store, out)
    log_out.write_text(json.dumps(fixed, indent=0, sort_keys=True))
    log(f"[yahoo-fix] {len(fixed)} symbols re-based at {sum(len(v.get(ohlc_in.name, [])) for v in fixed.values())} seams "
        f"(OHLC) -> {ohlc_out.name}, {prices_out.name}; list {log_out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gone")
    f = sub.add_parser("fin")
    f.add_argument("--minutes", type=float, default=120)
    f.add_argument("--only", choices=("liquid", "illiquid"), default=None)
    sub.add_parser("meta")
    sub.add_parser("actions")
    sub.add_parser("prices")
    bi = sub.add_parser("bias")
    bi.add_argument("--scores", type=Path, default=OUT_DIR / "scores_delisted.csv.gz")
    bi.add_argument("--prices", type=Path, default=ROOT / "data/study_cache/prices_10y.pkl", help="survivors' Yahoo store")
    y = sub.add_parser("yahoo-fix")
    y.add_argument("--ohlc", type=Path, default=ROOT / "data/study_cache/ohlc_winners.pkl")
    y.add_argument("--prices", type=Path, default=ROOT / "data/study_cache/prices_10y.pkl")
    b = sub.add_parser("bhav")
    b.add_argument("--cache", type=Path, default=CACHE)
    b.add_argument("--start", default="2019-01-01")
    b.add_argument("--end", default=str(date.today() - timedelta(days=1)))
    b.add_argument("--sleep", type=float, default=0.3)
    t = sub.add_parser("table")
    t.add_argument("--cache", type=Path, default=CACHE)
    t.add_argument("--out", type=Path, default=TABLE)
    a = ap.parse_args()
    if a.cmd == "bhav":
        bhav(a.cache, date.fromisoformat(a.start), date.fromisoformat(a.end), a.sleep)
    elif a.cmd == "table":
        table(a.cache, a.out)
    elif a.cmd == "gone":
        gone(CACHE, TABLE, GONE)
    elif a.cmd == "fin":
        fin(GONE, FIN_CACHE, FIN, a.minutes, a.only)
    elif a.cmd == "meta":
        meta(GONE, CACHE, META)
    elif a.cmd == "actions":
        actions(GONE, ACTS)
    elif a.cmd == "prices":
        build_prices(TABLE, GONE, ACTS, OHLC, RET, RET_FORCED)
    elif a.cmd == "yahoo-fix":
        yahoo_fix(TABLE, a.ohlc.resolve(), a.prices.resolve(), ROOT / "data/study_cache/ohlc_winners_fixed.pkl",
                  ROOT / "data/study_cache/prices_10y_fixed.pkl", OUT_DIR / "yahoo_seams.json")
    elif a.cmd == "bias":
        bias(a.scores.resolve(), GONE, a.prices.resolve(), OUT_DIR / "delisted_bias.json")


if __name__ == "__main__":
    main()
