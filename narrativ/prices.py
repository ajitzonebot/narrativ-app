import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import cast

import pandas as pd
import yfinance as yf

from . import netlog


def download(symbols: list[str], period: str = "2y", chunk: int = 80, min_rows: int = 5) -> dict[str, pd.DataFrame]:
    """Batch-download daily OHLCV. Returns {symbol: df} with columns Open High Low Close Volume."""
    out: dict[str, pd.DataFrame] = {}
    for i in range(0, len(symbols), chunk):
        batch = symbols[i : i + chunk]
        for attempt in range(3):
            try:
                data = yf.download(
                    batch, period=period, interval="1d", group_by="ticker",
                    auto_adjust=True, progress=False, threads=True,
                )
                break
            except Exception as e:  # noqa: BLE001
                print(f"[prices] retry {attempt + 1}: {e}")
                netlog.retry("yahoo", 10 * (attempt + 1), again=attempt < 2)
                time.sleep(10 * (attempt + 1))
        else:
            continue
        for s in batch:
            try:
                df = data[s] if isinstance(data.columns, pd.MultiIndex) else data
                df = df.dropna(subset=["Close"])
                df = df.iloc[prelisting_cut(df):]  # Yahoo's untraded padding before a symbol's first day on the exchange
                if len(df) >= min_rows:  # recent listings kept (16 Nov: 82 stocks under 61 days had no price at all); technicals still need 210
                    out[s] = df[["Open", "High", "Low", "Close", "Volume"]].copy()
            except KeyError:
                pass
        time.sleep(0.5)
    return out


STORE = Path("data/source_cache/prices.pkl")  # kept in the Actions cache, never in git
META = Path("data/source_cache/prices_meta.json")  # {"miss": {symbol: last Yahoo try}, "adj": [recent adjustments]}
MISS_RETRY_DAYS = 7
SHORT_HISTORY = 210   # bars technicals need; a shorter history started from the exchange files keeps asking Yahoo weekly
WINDOW_DAYS = 10      # calendar days of exchange files re-read each run (fills missed days, picks up corrections)
TOL = 0.005           # stored close vs exchange previous close; beyond this the history is re-based


def _ist_today() -> date:
    return (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).date()


def _bse_codes() -> dict:
    try:
        u = json.loads(Path("data/universe_exchange.json").read_text())["stocks"]
        return {s: v[1] for s, v in u.items() if s.endswith(".BO") and v and len(v) > 1 and v[1]}
    except Exception:  # noqa: BLE001
        return {}


def download_cached(symbols: list[str], period: str = "5y", **_) -> dict[str, pd.DataFrame]:
    """Daily prices from the exchanges' end-of-day files; Yahoo only to seed a symbol's history once.

    Each run re-reads the last WINDOW_DAYS of NSE / BSE / index files (cached; normally only today's are downloaded)
    and writes one bar per stock per day. Before writing a day, the stored previous close is compared with the
    exchange's PREV_CLOSE, which NSE adjusts for splits, bonus and rights: a gap beyond TOL re-bases the stored
    history by that ratio (prices x ratio, volume / ratio). Nothing is re-downloaded for corporate actions. BSE's file does not
    adjust it (A1L, bonus 3:1 ex 31 Dec 2025: PrvsClsgPric 1932.90, close 507.40; VGL, Rs 5 -> Rs 2 ex 27 Nov 2026: 52.62 -> 21.12)
    and NSE's does not for a demerger (VEDL 30 Apr 2026: 773.60 -> 271.55): .BO splits and bonus issues come from repair_splits(),
    demergers from repair_demergers().
    Yahoo is used only for symbols with no stored history (new to the universe) or a gap longer than the window;
    symbols Yahoo has nothing for are retried weekly. Ordinary dividends are not adjusted (as on the exchanges)."""
    from .bhav import bse as bse_day, index as idx_day, nse as nse_day
    from .filings import NSESession
    store: dict[str, pd.DataFrame] = {}
    if STORE.exists():
        try:
            store = pd.read_pickle(STORE)
        except Exception as e:  # noqa: BLE001
            print(f"[prices] store unreadable, full fetch: {e}")
    try:
        meta = json.loads(META.read_text()) if META.exists() else {}
    except Exception:  # noqa: BLE001
        meta = {}
    miss = meta.setdefault("miss", {})
    t0 = time.time()
    today = _ist_today()
    codes = _bse_codes()
    try:
        ns = NSESession()
    except Exception as e:  # noqa: BLE001
        print(f"[prices] NSE session failed: {e}")
        ns = None
    def _date(x):
        for f in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(str(x).strip().title(), f).date()
            except ValueError:
                continue
        return None

    files = {}
    for d in [today - timedelta(days=i) for i in range(WINDOW_DAYS, -1, -1)]:
        if not ns:  # weekends included: special sessions (Diwali Muhurat trading) happen on them
            continue
        n = nse_day(ns, d)
        td = _date((n or {}).get("_date"))
        if not n or not td or td in files:
            continue  # holiday, not published yet, failed, or a repeat of an earlier day's file
        b = bse_day(d) or {}
        ix = idx_day(ns, d)
        files[td] = (n, b if _date(b.get("_date")) == td else {}, ix[1] if ix and _date(ix[0]) == td else None)
    w0 = pd.Timestamp(min(files)) if files else None
    applied = set(meta.get("applied", []))
    seeded, actions, aligned, written = [], [], [], 0
    syms = list(dict.fromkeys(symbols))

    def bar(sym, n, b, ix):
        if sym == "^NSEI":
            return ix
        if sym.endswith(".NS"):
            return n.get(sym[:-3])
        return b.get(str(codes.get(sym))) if sym.endswith(".BO") else None

    need_yahoo, short, started = [], set(), []
    cols4 = ["Open", "High", "Low", "Close"]
    for sym in syms:
        df = store.get(sym)
        due = (today - date.fromisoformat(miss.get(sym, "2000-01-01"))).days >= MISS_RETRY_DAYS
        empty = df is None or not len(df)
        if w0 is None or (not empty and df.index[-1] < w0 - pd.Timedelta(days=WINDOW_DAYS)):
            if due:
                need_yahoo.append(sym)
            continue
        if empty or (sym in miss and len(df) < SHORT_HISTORY):
            # no Yahoo history: start it from the exchange files and keep asking Yahoo weekly for the longer one. HINDMOTORS.BO
            # (29 Nov 2026) traded every day in BSE's file but Yahoo's 5-year series held one row, so it never had a price
            if due:
                need_yahoo.append(sym)
                short.add(sym)
            if empty:
                df = pd.DataFrame(columns=cols4 + ["Volume"], index=pd.DatetimeIndex([]), dtype="float64")
        raw = {d: bar(sym, *files[d]) for d in sorted(files)}
        raw = {d: x for d, x in raw.items() if x and x[3]}
        if not raw:
            continue
        old = df[df.index < w0].astype("float64")  # history before the window: final, rewritten only by an adjustment
        wd = sorted(raw)
        events = []  # (date, ratio): exchange previous close vs our previous close
        for i, d in enumerate(wd):
            pc = raw[d][5]
            if not pc:
                continue
            if i:
                base, seam = raw[wd[i - 1]][3], False
            elif len(old):
                base, seam = float(old["Close"].iloc[-1]), old.index[-1] < pd.Timestamp(meta.get("since", "2100-01-01"))
            else:
                continue
            if base and abs(pc / base - 1) > TOL:
                events.append((d, pc / base, seam))
        for d, k, seam in events:
            key = f"{sym}|{d.isoformat()}"
            if key not in applied:  # stored history before the window: adjusted once (later bars are written adjusted)
                if len(old):
                    old.loc[:, cols4] = old[cols4] * k
                    old.loc[:, "Volume"] = old["Volume"] / k
                applied.add(key)
                (aligned if seam else actions).append([sym, d.isoformat(), round(k, 4)])
        rows = []
        for d in wd:
            o, h, lo, c, v, _ = raw[d]
            k = 1.0
            for e, r, _s in events:  # window bars before an ex-date get that ratio, every run (they are re-read raw)
                if d < e:
                    k *= r
            rows.append([(o or c) * k, (h or c) * k, (lo or c) * k, c * k, v / k])
        new = pd.DataFrame(rows, columns=cols4 + ["Volume"], index=pd.DatetimeIndex([pd.Timestamp(d) for d in wd]))
        store[sym] = pd.concat([old, new]) if len(old) else new
        written += len(rows)
        if empty:
            started.append(sym)
    meta.setdefault("since", min(files).isoformat() if files else None)
    meta["applied"] = sorted(applied)[-5000:]
    netlog.cache("yahoo", reused=len(syms) - len(need_yahoo), fetched=len(need_yahoo))  # history in the store vs a Yahoo seed
    if need_yahoo:
        got = download(need_yahoo, period=period)
        for sym in need_yahoo:
            if sym in got and (sym not in short or len(got[sym]) > len(store.get(sym, ()))):  # never a shorter series
                store[sym] = got[sym]
                miss.pop(sym, None)
                seeded.append(sym)
            else:
                miss[sym] = today.isoformat()
    prelisted = cut_prelisting(store)  # Yahoo's untraded padding before a symbol's first day on the exchange (29 Nov 2026)
    LAST_SPLITS["prelisting"] = prelisted
    if prelisted:
        print(f"[prices] Yahoo's untraded bars before the first day on the exchange dropped: "
              f"{', '.join(f'{a} (from {b})' for a, b in prelisted[:20])}")
    try:  # splits and bonus issues the previous-close check missed (feedback #281): from NSE's and BSE's corporate actions lists
        from . import corpfil as _cf
        st_cf = _cf._load()
        sb_cf = st_cf.get("sb") or {}
        if ns and (not sb_cf.get("asof") or sb_cf.get("v") != _cf.SB_VERSION):  # first run with the list (or its new kinds): load it now
            _cf._splits(ns, st_cf, today)
            _cf.STORE.parent.mkdir(parents=True, exist_ok=True)
            _cf.STORE.write_text(json.dumps(st_cf, separators=(",", ":")))
        relisted = cut_relisted(store, _cf.relistings())
        acts = _cf.splits()
        fixed = repair_splits(store, acts, applied)
        dem = _cf.demergers()
        demerged = repair_demergers(store, dem, applied)
        LAST_SPLITS.update({"actions": sum(len(v) for v in acts.values()), "repaired": fixed, "skipped": dict(SPLIT_SKIPS),
                            "relisted": relisted, "candidates": list(SPLIT_CANDIDATES),
                            "demergers": sum(len(v) for v in dem.values()), "demerged": demerged})
        meta["applied"] = sorted(applied)[-5000:]
        if fixed:
            print(f"[prices] splits / bonus repaired: {', '.join(f'{a} {b} x{c}' for a, b, c in fixed[:20])}")
        if demerged:
            print(f"[prices] demergers re-based (the ex-date fall taken as the value spun off): "
                  f"{', '.join(f'{a} {b} x{c}' for a, b, c in demerged[:20])}")
        if relisted:
            print(f"[prices] history before trading recommenced after a resolution plan dropped: "
                  f"{', '.join(f'{a} (plan {b}, trading from {c})' for a, b, c in relisted[:20])}")
    except Exception as e:  # noqa: BLE001
        LAST_SPLITS["error"] = str(e)[:200]
        print(f"[prices] split repair failed: {e}")
    cut = pd.Timestamp(today) - pd.Timedelta(days=5 * 366)
    out = {s: store[s][store[s].index >= cut].astype("float32") for s in syms if s in store}
    STORE.parent.mkdir(parents=True, exist_ok=True)
    pd.to_pickle({**store, **out}, STORE)
    meta["adj"] = (actions + meta.get("adj", []))[:200]
    meta["last_file"] = max(files).isoformat() if files else meta.get("last_file")
    META.write_text(json.dumps(meta))
    print(f"[prices] exchange files for {len(files)} days (latest {max(files) if files else '–'}), {written} bars written, "
          f"{len(actions)} re-based for corporate actions{(': ' + ', '.join(f'{a[0]} {a[1]} x{a[2]}' for a in actions[:10])) if actions else ''}, "
          f"{len(aligned)} aligned to the exchange at the first switch, "
          f"{len(seeded)} seeded from Yahoo, {sum(1 for s in need_yahoo if s not in seeded)} without data (retried weekly), "
          f"{len(started)} started from the exchange files{(': ' + ', '.join(started[:10])) if started else ''}, {time.time() - t0:.0f}s")
    if not files or (max(files) < today and today.weekday() < 5):
        print(f"[prices] today's exchange file not published yet (latest {max(files) if files else '–'})")
    return {s: d.astype("float64") for s, d in out.items()}


LAST_SPLITS: dict = {}  # this run's split / bonus repair, for the health report (run.py)
SPLIT_SKIPS: dict = {}  # why an action was not repaired: {reason: count}
SPLIT_TOL = 0.15  # the day's fall must be within 15% of the split ratio to count as an unadjusted split


def repair_splits(store: dict, actions: dict, applied: set) -> list:
    """Re-base history the exchange previous-close check missed: for each split or bonus (actions {symbol: [[ex, ratio]]}),
    if the close before the ex-date over the close on it is within SPLIT_TOL of the ratio, the bars before the ex-date are
    still in pre-split prices: prices / ratio, volume x ratio. The jump itself decides: adjusted history shows no such
    jump, so a repair is never applied twice. `applied` only records it (BANSALWIRE, 29 Nov 2026: an action marked applied
    while the stored history still held the 323 -> 65 fall was skipped every run). Returns [[symbol, ex date, ratio]];
    SPLIT_SKIPS counts why the others were left alone, for the health report.
    A consolidation is a ratio below 1 (1 -> 10 face value: 0.1) and shows as a rise of 1/ratio; the same test and re-base apply."""
    cols4 = ["Open", "High", "Low", "Close"]
    out = []
    SPLIT_SKIPS.clear()
    SPLIT_CANDIDATES.clear()

    def skip(why):
        SPLIT_SKIPS[why] = SPLIT_SKIPS.get(why, 0) + 1
    for sym, acts in actions.items():
        df = store.get(sym)
        if df is None or not len(df):
            skip("no prices")
            continue
        df = df.sort_index()
        df = df[~df.index.duplicated(keep="last")]
        for ex, k in acts:
            key = f"{sym}|{ex}|ca"
            if not k or k <= 0 or k == 1:
                skip("no ratio")
                continue
            t = pd.Timestamp(ex)
            before, after = df[df.index < t], df[df.index >= t]
            if not len(before) or not len(after):
                skip("outside the price history")
                continue
            c0, c1 = float(before["Close"].iloc[-1]), float(after["Close"].iloc[0])
            hit = (t, k) if c1 > 0 and abs((c0 / c1) / k - 1) <= SPLIT_TOL else _seam(df, t, k, sym)
            if hit is None:
                skip("already adjusted")
                continue
            df = df.astype("float64")
            for _ in range(8):  # Yahoo's year-chunk seams come in series (SILVERTUC.NS: 2023, 2024 and 2026); see _seam
                d, r = hit
                m = df.index < d
                df.loc[m, cols4] = df.loc[m, cols4] / r
                df.loc[m, "Volume"] = df.loc[m, "Volume"] * r
                hit = _seam(df, t, k, sym, before=d)
                if hit is None:
                    break
            store[sym] = df
            applied.add(key)
            out.append([sym, ex, round(k, 4)])
    return out


def repair_demergers(store: dict, demergers: dict, applied: set) -> list:
    """Re-base the history before a demerger ex-date (demergers {symbol: [ex date]}, narrativ/corpfil.demergers()). The exchange
    subject gives no ratio and neither NSE's previous close nor Yahoo adjusts a demerger (VEDL.NS, ex 30 Apr 2026: 773.60 ->
    271.55 in both), so the fall from the close before the ex-date to the close on it is taken as the value spun off (as
    scripts/delisted_history.py adjust() does): open / high / low / close before the ex-date x (close on it / close before),
    volume unchanged (the share count does not change). Only a fall beyond SEAM_BAND (more than 25%) is re-based: a smaller one
    cannot be told from a day's trading, and an adjusted history shows no such fall, so a repair is never applied twice (the jump
    decides, as in repair_splits()). When the exchange-file window re-reads the raw bars before the ex-date, the older history,
    re-based by an earlier run, is re-based again; the rise of about the same ratio this leaves where the window begins (WINDOW_DAYS
    before the ex-date at most) is taken back, as _seam() does for splits. Returns [[symbol, ex date, ratio]]."""
    cols4 = ["Open", "High", "Low", "Close"]
    out = []
    for sym, exs in demergers.items():
        df = store.get(sym)
        if df is None or not len(df):
            continue
        df = df.sort_index()
        df = df[~df.index.duplicated(keep="last")]
        done = False
        for ex in sorted(set(exs)):
            t = pd.Timestamp(ex)
            before, after = df[df.index < t], df[df.index >= t]
            if not len(before) or not len(after):
                continue
            c0, c1 = float(before["Close"].iloc[-1]), float(after["Close"].iloc[0])
            if c1 <= 0 or c0 / c1 <= SEAM_BAND[1]:
                continue
            k = c0 / c1
            df = df.astype("float64")
            m = df.index < t
            df.loc[m, cols4] = df.loc[m, cols4] / k
            c, ix = df["Close"], pd.DatetimeIndex(df.index)
            lo = t - pd.Timedelta(days=WINDOW_DAYS + 1)
            for i in range(len(c) - 1, 0, -1):  # the window seam, newest first
                d = cast(pd.Timestamp, ix[i])
                if d >= t or c.iloc[i] <= 0:
                    continue
                if d < lo:
                    break
                r = float(c.iloc[i - 1]) / float(c.iloc[i])
                if r < 1 and abs(r * k - 1) <= SPLIT_TOL:
                    w = df.index < d
                    df.loc[w, cols4] = df.loc[w, cols4] * k
                    break
            applied.add(f"{sym}|{ex}|dm")
            out.append([sym, ex, round(k, 4)])
            done = True
        if done:
            store[sym] = df
    return out


def _seam(df: pd.DataFrame, ex, k: float, sym: str = "", before=None) -> tuple | None:
    """The unadjusted jump can sit before the ex-date, where the exchange-file window of the run that saw the action began: the
    bars in that window were re-based, the older history was not. BANSALWIRE.NS (29 Nov 2026; NSE ex-date 16 Oct 2026, Rs 5 to
    Re 1): the stored closes fell 323.05 -> 65.14 on 5 -> 6 Oct and 63.12 -> 61.65 on the ex-date, so the check on the ex-date
    passed it as adjusted (eod2_data's adjusted closes match the stored ones from 6 Oct). Looks for the jump on bars from
    WINDOW_DAYS before the ex-date to it, newest first (only bars before `before` when given); returns (first bar after the
    jump, ratio to divide the bars before it by): k for a fall, 1/k for a rise of the same size.
    Yahoo seeds also adjust a split only within calendar-year chunks of their history (29 Nov 2026, each level in eod2_data):
    TRENT.NS bonus 1:2 ex 4 Jun 2026 fell x1.49 on 31 Dec 2025 -> 1 Jan 2026, CGCL.NS (x4, ex 5 Mar 2024) and GPIL.NS (x5, ex
    4 Oct 2024) on 29 Dec 2023 -> 1 Jan 2024, REDTAPE.NS (x4), SHARDAMOTR.NS (x2) and SIGMA.NS (x10, all ex 2025) on 31 Dec
    2024 -> 1 Jan 2025; SILVERTUC.NS (x10, ex 6 Mar 2026) has its 2023 chunk adjusted and 2022, 2024-25 not (x9.8 on 2 Jan 2023,
    x0.099 on 1 Jan 2024, x9.9 on 1 Jan 2026); A1L.BO (split 10:1 ex 8 Jan 2026) has 1-6 Jan 2026 unadjusted between a rise of
    x0.105 on 1 Jan and a fall of x10.5 on 7 Jan (BSE file: 434.05 on 7 Jan, 41.25 on 8 Jan). So a matching move outside SEAM_BAND
    on the first bar of a calendar year is taken at any distance, as is a rise of 1/k, which repair_splits() meets after taking
    the fall above it (the bars between were the unadjusted ones). Called again below each repaired jump until none is left.
    Further back a matching one-day move is NOT repaired by itself: a real crash of 25-40% in five years matches a bonus 1:2 as
    well as an unadjusted seam does. Such a move outside SEAM_BAND is listed in SPLIT_CANDIDATES (health report) to be checked
    (e.g. scripts/split_crosscheck.py against eod2_data), and nothing older is repaired for that action (it would leave the
    listed move in place at a new level); only a move listed in VERIFIED_SEAMS for that stock is repaired."""
    c, ix = df["Close"], pd.DatetimeIndex(df.index)
    lo = ex - pd.Timedelta(days=WINDOW_DAYS + 1)
    targets = [k, 1 / k]
    for i in range(len(c) - 1, 0, -1):
        d = ix[i]
        if d > ex or (before is not None and d >= before) or c.iloc[i] <= 0:
            continue
        r = float(c.iloc[i - 1]) / float(c.iloc[i])
        x = next((x for x in targets if abs(r / x - 1) <= SPLIT_TOL), None)
        if x is None:
            continue
        wide = not SEAM_BAND[0] <= r <= SEAM_BAND[1]
        ok = any(pd.Timestamp(v) == d and abs(q / x - 1) <= SPLIT_TOL for v, q in VERIFIED_SEAMS.get(sym, []))
        if d >= lo or ok or (wide and ix[i - 1].year != d.year):
            return d, x
        if wide:
            SPLIT_CANDIDATES.append(f"{sym} {d.date()} x{round(r, 2)} (ex {ex.date()})")
            return None
    return None


# One-day falls before the exchange window, checked by hand against eod2_data's adjusted closes and the exchange's corporate
# actions (29 Nov 2026): {symbol: [(first bar after the fall, ratio)]}. Applied only while the fall is still in the history.
# Both below are also Yahoo year-chunk seams, which _seam() now takes by itself; kept as the record of the check.
VERIFIED_SEAMS = {
    "TRENT.NS": [("2026-01-01", 1.5)],       # bonus 1:2, NSE ex 4 Jun 2026; stored 4272.69 -> 2860.71 on 31 Dec -> 1 Jan, eod2 level
    "SILVERTUC.NS": [("2026-01-01", 10.0)],  # bonus 1:1 + Rs 10 to Rs 2 split, NSE ex 6 Mar 2026; 1094.73 -> 110.30, eod2 level
}
SPLIT_CANDIDATES: list = []  # older matching moves left alone this run, for the health report
SEAM_BAND = (0.75, 1.33)  # previous close / close; a one-day move outside it, older than the window, is taken as unadjusted


def cut_relisted(store: dict, relists: dict) -> list:
    """Drop the history before trading recommenced after an IBC resolution plan (relists {symbol: [ex date]}). No ratio links
    the old price to the new one: LORDSMARK.BO (BSE 501261, 29 Nov 2026) was Kratos Energy, whose plan (NCLT order 28 Jul 2025,
    BSE 'Resolution Plan -Suspension' ex 20 Nov 2025) extinguished the promoters' shares, cut each public holding to 5% and allotted
    42.66 crore new shares to Lord's Mark Industries' holders (new ISIN INE567L01025); the stored history kept a frozen 13354 that
    trading resumed from at about 63 on 10 Jul 2026 (hi52 13354, ret_6m -99.5%). Recommencement is the first bar on or after the
    ex-date with volume (Yahoo fills a suspension with flat zero-volume bars). Returns [[symbol, ex date, first traded date]]."""
    out = []
    for sym, exs in relists.items():
        df = store.get(sym)
        if df is None or not len(df):
            continue
        for ex in sorted(exs):
            traded = df[(df.index >= pd.Timestamp(ex)) & (df["Volume"] > 0)]
            if not len(traded) or not (df.index < traded.index[0]).any():
                continue  # still suspended, or already cut
            df = df[df.index >= traded.index[0]]
            store[sym] = df
            out.append([sym, ex, traded.index[0].date().isoformat()])
    return out


LISTING_GAP_DAYS = 60  # calendar days with no Yahoo row at all: the symbol was not trading on that exchange


def prelisting_cut(df: pd.DataFrame) -> int:
    """Position of the first bar to keep: Yahoo pads a symbol's .NS series before its first day on NSE with untraded bars
    (volume 0, open = high = low = close) at some old price. 29 Nov 2026, BSE-listed companies that started trading on NSE
    (eod2_data's series begins on that day): RAJPALAYAM.NS 314.26 x3 then 794.01 on 20 Apr 2026, also BATLIBOI, SICAGEN (20 Apr),
    SAYAJIHOTL (22 Apr), KSE 640.04 -> 187.06, LANCER 149.70 -> 11.07, VTMLTD (17 Aug), LAKSHMIMIL 2401.98 -> 7991.46 (18 Aug);
    EVONILE, GOODYEAR, GRAUWEIL, KOVAI, ARIHANT (20 Apr) keep rows of 2021-23 before a gap of 2-4 years with no row, padded the
    same way. The padding is dropped (with all bars before it) when it starts the series (no trade, no price), or when it spans a
    gap of more than LISTING_GAP_DAYS with no row and the first traded close is outside SEAM_BAND of it: FORCEMOT.NS has the
    same padding and a 63-day gap from 26 Oct 2023 (a hole in Yahoo's data, not a listing) but resumes within the band, and keeps
    its history. A bar of the padding kind inside a traded history (a suspension, a quiet day) stays."""
    if df is None or len(df) < 2 or "Volume" not in df:
        return 0
    v = df["Volume"].fillna(0).to_numpy(dtype="float64")
    c = df["Close"].to_numpy(dtype="float64")
    flat = (v <= 0) & (abs(df["Open"].to_numpy(dtype="float64") - c) <= 1e-6 * abs(c)) \
        & (abs(df["High"].to_numpy(dtype="float64") - c) <= 1e-6 * abs(c)) & (abs(df["Low"].to_numpy(dtype="float64") - c) <= 1e-6 * abs(c))
    days = pd.Series(df.index).diff().dt.days.fillna(0).to_numpy()  # days[i]: calendar days from row i-1 to row i
    keep, prev = 0, -1
    for i in [int(x) for x in (v > 0).nonzero()[0]]:
        if i - prev > 1 and flat[prev + 1:i].all() and (prev < 0 or (days[prev + 1:i + 1].max() > LISTING_GAP_DAYS and c[i] > 0
                                                                       and not SEAM_BAND[0] <= c[i - 1] / c[i] <= SEAM_BAND[1])):
            keep = i
        prev = i
    return keep


def cut_prelisting(store: dict, syms=None) -> list:
    """prelisting_cut() applied to the stored histories (the Yahoo seeds already kept). Returns [[symbol, first kept date]]."""
    out = []
    for sym in list(syms if syms is not None else store):
        df = store.get(sym)
        if df is None or not (i := prelisting_cut(df)):
            continue
        store[sym] = df.iloc[i:]
        out.append([sym, df.index[i].date().isoformat()])
    return out


def _download_long(symbols: list[str], period: str) -> dict[str, pd.DataFrame]:
    """download() keeps only series longer than 60 rows; for new listings that is fine (technicals need it too)."""
    return download(symbols, period=period)


def extra_prices(universe: set[str], bench_close: pd.Series) -> dict:
    """docs/data/extra_prices.json: the latest NSE close of every symbol in the exchange file that is not a scored stock
    (ETFs such as GOLDBEES, SILVER; other series), plus the Nifty 50, for the app's Portfolio (owner's holdings are priced
    on the phone; nothing about them is stored here). Read from the cached NSE end-of-day file, no download."""
    import csv
    import io
    from .bhav import DIR, _f
    files = sorted((f for f in DIR.glob("nse_*.csv") if f.stat().st_size > 0), reverse=True)
    if not files:
        return {}
    rd = csv.reader(io.StringIO(files[0].read_text()))
    head = [h.strip() for h in next(rd, [])]
    ix = {h: i for i, h in enumerate(head)}
    if "CLOSE_PRICE" not in ix:
        return {}
    px, ser, fdate = {}, {}, None
    for row in rd:  # every series (ETFs are not always EQ); EQ preferred when a symbol has several
        row = [c.strip() for c in row]  # noqa: PLW2901 strip cells in place
        if len(row) < len(head):
            continue
        sym, se = row[ix["SYMBOL"]], row[ix["SERIES"]]
        fdate = fdate or (row[ix["DATE1"]] if "DATE1" in ix else None)
        if f"{sym}.NS" in universe or (sym in ser and (ser[sym] == "EQ" or se != "EQ")):
            continue
        close, prev = _f(row[ix["CLOSE_PRICE"]]), _f(row[ix["PREV_CLOSE"]])
        if close:
            px[sym], ser[sym] = [round(close, 2), round((close / prev - 1) * 100, 2) if prev else None], se
    b = bench_close.dropna()
    if len(b) >= 2:
        px["NIFTY 50"] = [round(float(b.iloc[-1]), 2), round((float(b.iloc[-1]) / float(b.iloc[-2]) - 1) * 100, 2)]
    out = {"date": fdate or files[0].stem[4:], "note": "Latest NSE close and day change (%) of listed symbols that are not scored stocks (ETFs etc.), and the Nifty 50.",
           "prices": px}
    Path("docs/data/extra_prices.json").write_text(json.dumps(out, separators=(",", ":")))
    print(f"[prices] extra prices for {len(px)} symbols (ETFs and others) from {out['date']}")
    return out
