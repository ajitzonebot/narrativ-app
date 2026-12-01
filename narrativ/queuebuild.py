"""Research queue build, shared by the daily run and the queue-only rebuild (owner, 30 Nov 2026: "yes we can do 1 2 3").

The daily run (run.py, "Claude queue") gathers, after the levels, decisions, gates and ranking, everything the queue rules
read that is not on disk as files, into a compact state (`snapshot`), saves it as data/queue_state.json.gz and builds the
queue from it with `build`. The queue-only rebuild runs the same `build` on that saved state and the research and memory
on disk now, with no download:

    python3 -m narrativ.queuebuild      # or: python run.py --queue-only

It rewrites only docs/data/queue.json, docs/data/backlog.json, docs/data/queue_status.json and the packs trigger
(data/packs_trigger.json): never picks, stock pages, charts or packs. Same groups, same order, same skips as the daily run
(tests/test_queuebuild.py: on the same stored inputs the output equals the daily run's queue). Every item carries
`data_date`, the daily build it comes from; queue_status.json shows it as `data_date`.

What the state holds (STATE_VERSION 1): the data date, the universe in order, per stock the priority, profile tag and the
Stability / Quality / Valuation tiers (`ev`), the decision fields the queue reads (`dec`: d, candidate, verified,
incomplete, gates as their 2-letter rule ids, the "Verification pending" lines), the readiness rank, the in-funnel list and
the priority order (`top`), audit flags of the Buy candidates and requested stocks, the latest-call wait reasons of the Buy
candidates (narrativ/latest_call.waiting: these read the call-schedule letters, a download), the owner's review requests,
the exchange filings per stock (`filings`) and those whose cached text is a cover letter or audio link (`thin`), the free
readers' dated stocks (`fwd`), the subject-line red flags (`annc`, also read by the research packs job), price shocks
(`shock`: 1-day and 10-session returns), dead source links from the verifier (`dead`), the unexplained price falls
(`pb`, as docs/data/price_breaks.json), the past call transcripts for promise history (`hist_rows`) and the verified outlook
scans (`scan_raw`, with a hash of each raw research record: research changed since the build reads Claude's own scan).
Research, memory (docs/data/stocks) and the forward ledger are read from disk, so work done since the daily run counts.

The refill (narrativ/requeue.py --refill, republish.yml) runs it when the light refill (narrativ/refill.py) cannot reach
config.REFILL_MIN_REVIEW / REFILL_MIN_CATALYST, before the Worker's extra daily run (worker/worker.js refillPlan).
"""
import gzip
import hashlib
import json
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

OUT = Path("docs/data")
STATE = Path("data/queue_state.json.gz")
TRIGGER = Path("data/packs_trigger.json")
STATE_VERSION = 1
IST = timezone(timedelta(hours=5, minutes=30))
BUY = ("Strong Buy", "Buy")
FLAG_KEYS = ("A2", "A4", "A5", "G1", "G2", "G3", "G4")  # flags the packs list (narrativ/packs.py build: flags_to_review)
QUEUE_FLAGS = ("A2", "A4", "G2")                       # flags that queue a red-flag review (group "flag")


def _load(p: Path, default):
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except ValueError:
        return default


def thesis_hash(th: dict | None) -> str:
    return hashlib.sha1(json.dumps(th or {}, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def unread_bad_news(th: dict | None, rec: dict | None, today: date) -> list[dict]:
    """Red filings of the last funnel.BAD_NEWS_DAYS days not yet read by Claude (owner, 28 Nov 2026). Read = `news_read`
    (the recheck's date: it read the red filings up to that day), or a full review / flag review dated after the filing
    (same day: the review may predate it). Other edits (a re-sourced quote) do not count."""
    from . import events as EV
    from . import funnel as FN
    th = th or {}
    nr = str(th.get("news_read") or "")[:10]
    rv = max([str(x)[:10] for x in [(th.get("audit") or {}).get("date")] + [(v or {}).get("date") for v in (th.get("flag_reviews") or {}).values()] if x]
             or [""])
    cut = str(today - timedelta(days=FN.BAD_NEWS_DAYS))
    seen = {r.get("url") for r in th.get("news_reviews") or []}  # a filing reviewed one by one (real or false alarm) is read
    return [e for e in (rec or {}).get("events") or [] if e.get("sev") == "red" and (d := str(e.get("date") or "")) >= cut
            and d > nr and d >= rv and e.get("url") not in seen and EV.sourced(e)]  # 5b56412333: no link, nothing to quote


def shock(close) -> list[float] | None:
    """[1-day return %, 10-session return %] when the price fell 10% in a day or 20% in 10 sessions, else None."""
    if close is None or len(close) <= 11:
        return None
    r1, r10 = float(close.iloc[-1] / close.iloc[-2] - 1) * 100, float(close.iloc[-1] / close.iloc[-11] - 1) * 100
    return [r1, r10] if (r1 <= -10 or r10 <= -20) else None


def audit_order(syms: list, dec: dict, rank: dict) -> list[str]:
    """Every Buy / Strong Buy candidate and every passed Buy whose research is incomplete, in readiness order; a passed
    review whose research is not complete (RULES.md R7 / R8: verified "pending") first."""
    def d(s):
        return dec.get(s) or {}
    return sorted([s for s in syms if d(s).get("candidate") in BUY or d(s).get("incomplete")],
                  key=lambda s: (not (d(s).get("verified") == "pending" or d(s).get("incomplete")), rank[s]))


def snapshot(today: date, syms: list, ev: dict, dec: dict, rank_of: dict, infunnel: list, top: list, aflags: dict,
             wait: dict, requested: list, ex: dict, fwd: dict, annc: dict, shocks: dict, vreport: dict, pb: list,
             hist_rows: dict, theses: dict, raw_theses: dict) -> dict:
    """The daily run's queue inputs that are not files on disk, compact and JSON-safe (see the module docstring)."""
    from .packs import cached_text, thin_text
    from .promisehist import SLACK_DAYS, reach
    dc = {}
    for s in syms:
        d0 = dec.get(s) or {}
        x = {k: d0[k] for k in ("d", "candidate", "verified", "incomplete") if d0.get(k)}
        if d0.get("gates"):
            x["gates"] = [str(g)[:2] for g in d0["gates"]]
        pend = [m for m in d0.get("missing") or [] if str(m).startswith("Verification pending: ")]
        if pend:
            x["missing"] = pend
        dc[s] = x
    rank = {s: rank_of[s] for s in syms}
    audit = audit_order(syms, dc, rank)
    filings = {s: list((v or {}).get("filings") or []) for s, v in ex.items() if (v or {}).get("filings")}
    thin = sorted({f["url"] for fl in filings.values() for f in fl if f.get("url") and (t := cached_text(f["url"])) is not None
                   and thin_text(t)})
    lo = str(reach(today) - timedelta(days=SLACK_DAYS))
    hr = {s: [list(r[:4]) for r in rows or [] if len(r) >= 4 and r[1] == "transcript" and r[3] and str(r[0])[:10] >= lo]
          for s, rows in hist_rows.items()}
    dead = {}
    for s, rep in (vreport or {}).items():
        d_ = sorted({r["reason"].split(": ", 1)[1].split(" -> ")[0] for r in (rep or {}).get("rejected") or []
                     if str(r.get("reason", "")).startswith("source not reachable: ")})
        if d_:
            dead[s] = d_
    return {"v": STATE_VERSION, "date": str(today), "built": datetime.now(IST).isoformat(timespec="minutes"),
            "syms": list(syms),
            "ev": {s: [ev[s]["pr"], ev[s]["vd"], *((ev[s]["L"].get(k) or {}).get("t") for k in ("surv", "qual", "val"))] for s in syms},
            "dec": dc, "rank": rank, "infunnel": list(infunnel), "top": list(top),
            "aflags": {s: aflags.get(s) or [] for s in dict.fromkeys(audit + [r["symbol"] for r in requested])},
            "wait": {s: w for s, w in wait.items() if w}, "requested": requested, "filings": filings, "thin": thin,
            "fwd": sorted(s for s, v in (fwd or {}).items() if (v or {}).get("dated")),
            "annc": {s: {k: list(v) for k, v in (a or {}).items() if k in FLAG_KEYS and v and v[0] == 1}
                     for s, a in annc.items() if any(k in FLAG_KEYS and v and v[0] == 1 for k, v in (a or {}).items())},
            "shock": shocks, "dead": dead, "pb": pb, "hist_rows": hr,
            "scan_raw": {s: th["scan_raw"] for s, th in theses.items() if th.get("scan_raw")},
            "th_hash": {s: thesis_hash(th) for s, th in raw_theses.items()}}


def save(st: dict, path: Path | None = None) -> None:
    p = path or STATE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(gzip.compress(json.dumps(st, ensure_ascii=False, separators=(",", ":"), default=str).encode(), mtime=0))


def load(path: Path | None = None) -> dict | None:
    p = path or STATE
    try:
        st = json.loads(gzip.decompress(p.read_bytes()))
    except (OSError, ValueError, EOFError):
        return None
    return st if isinstance(st, dict) and st.get("v") == STATE_VERSION else None


def verified_view(raw_theses: dict, research: dict, st: dict | None) -> dict:
    """The verified research as the daily run holds it, from docs/data/research.json (the published verified research,
    which republish.py keeps current) plus the verified outlook scan (`scan_raw`, not published) from the state. Research
    changed since the build (its hash differs) takes Claude's own scan; a stock not yet republished takes its raw record."""
    sr, hh = (st or {}).get("scan_raw") or {}, (st or {}).get("th_hash") or {}
    out = {}
    for s, th in raw_theses.items():
        v = dict(research.get(s) or th or {})
        if hh.get(s) == thesis_hash(th):
            if s in sr:
                v["scan_raw"] = sr[s]
        elif (th or {}).get("scan"):
            v["scan_raw"] = th["scan"]
        out[s] = v
    return out


def build(st: dict, theses: dict, raw_theses: dict, mem: dict, today: date | None = None) -> dict:
    """The research queue (PLAN.md section 4) from the state, the verified (`theses`) and raw research and the memory.
    -> {queue, backlog (items past the cap, then first studies), history (promise history), notes ({symbol: line the
    daily run puts first in the decision's `missing`}), waits (Buy candidates waiting for the latest call), grade}."""
    from . import config
    from . import events as EV
    from . import overdue as OD
    from . import pricebreak as PBK
    from . import promisehist as PH
    from . import requeue as RQ
    from .next import first_study_item
    from .overdue import researched_on
    from .packs import new_documents
    from .util import iso_date
    today = today or date.fromisoformat(st["date"])
    syms, ev, dec, rank = st["syms"], st["ev"], st["dec"], st["rank"]
    uni, fwd, thin, filings = set(syms), set(st.get("fwd") or []), set(st.get("thin") or []), st.get("filings") or {}
    aflags, annc = st.get("aflags") or {}, st.get("annc") or {}

    def text_of(u):  # the cached text of a filing, as the build saw it: only whether it is a cover letter / audio link
        return "" if u in thin else None

    def D(s):
        return dec.get(s) or {}

    def pr(s):
        return ev[s][0]
    queue, seen, spill = [], set(), []  # spill: items past the cap, kept for the live feed (backlog.json, narrativ/next.py)
    notes, waits = {}, []

    def q(sym, why, task, extra=None, pos=None):
        if sym in seen or (config.SPILL_MAX is not None and len(spill) >= config.SPILL_MAX) or sym not in uni and sym not in mem:
            return
        seen.add(sym)
        item = {"symbol": sym, "name": (mem.get(sym) or {}).get("name") or sym, "reason": why, "task": task, **(extra or {})}
        if pos:  # the queue group, for why_pos (narrativ/requeue.py POS)
            item["pos"] = pos
        fil = filings.get(sym)
        if fil and "filings" not in item:
            item["filings"] = fil
        if sym in ev:
            item["priority"] = ev[sym][0]
            item["verdict"] = ev[sym][1]
        (queue if len(queue) < config.RESEARCH_PER_DAY else spill).append(item)

    # every Buy / Strong Buy must pass Claude's independent audit before the app shows it as buyable (top priority after
    # requests), in readiness order: the stocks most likely to be good buys now are reviewed first (and lead the Top 10)
    for r in st.get("requested") or []:  # the owner asked: a full review (every check), unless Claude reviewed it in the last 7 days
        a = ((raw_theses.get(r["symbol"]) or {}).get("audit") or {}).get("date")
        if not a or (today - date.fromisoformat(str(a)[:10])).days > 7:
            q(r["symbol"], f"requested ({r['via']}): full review (verify every number, connect the dots, verdict)", "review",
              {"checks": aflags.get(r["symbol"]) or [], "requested": True}, "requested")

    def new_docs(s):
        return new_documents(filings.get(s), (raw_theses.get(s) or theses.get(s) or {}).get("updated"), text_of)
    for s in audit_order(syms, dec, rank):  # idea 2: results due soon, a scheduled call, or results out and the call not yet
        why = (st.get("wait") or {}).get(s)
        if why:
            waits.append(s)
            notes[s] = why
            continue
        d = D(s)
        if d.get("incomplete") or d.get("verified") == "pending":  # R7 / R8: complete what the passed review lacks
            gaps = d.get("incomplete") or [m.replace("Verification pending: ", "") for m in d.get("missing") or []
                                           if m.startswith("Verification pending: ")]
            nd = (theses.get(s) or {}).get("no_dated_driver") or {}
            ndd = iso_date(nd.get("date"))
            # the gaps are plain() text ("No dated driver ..."): issue log 33dc480e61 (29 Nov 2026)
            if (RQ.driver_gap_only(gaps) and ndd and (today - ndd).days < config.RECENT_RESEARCH_DAYS and not new_docs(s)):
                notes[s] = (f"No dated driver in the filings Narrativ.ai read on {ndd}: back in the research queue when a new "
                            "document is filed")
                continue
            q(s, f"rules say {d.get('candidate') or d['d']}: the review passed but the research is not complete "
                 "(RULES.md R7, R8; no verified badge until it is): " + "; ".join(gaps[:6]), "review",
              {"checks": aflags.get(s) or [], "complete": gaps}, "complete")
            continue
        if d.get("verified") == "pass":  # a current passing review, held only by a data correction (funnel.apply_buy_rules):
            continue                     # nothing for a review to do (issue log 53b6a09065, GALAPREC.NS; requeue.resort the same)
        q(s, f"rules say {d['candidate']}: full review (verify every number, connect the dots, verdict) before it is shown as buyable",
          "review", {"checks": aflags.get(s) or []}, "candidate")
    # queue hygiene (narrativ/overdue.py): overdue kill switches / must-go-right items / promises go first among the rechecks,
    # and a recheck is only queued when there is something to check: a real new document (not a cover letter, audio link or
    # call intimation) filed since the thesis was updated, a new announcement, or an overdue item
    hold_buy = {s for s in syms if D(s).get("d") in ("Strong Buy", "Buy", "Hold") or D(s).get("candidate") in BUY}
    odp = OD.plan(raw_theses, mem, today, new_docs, hold_buy, config.OVERDUE_COOLDOWN_DAYS, verified=theses)
    od_syms = {s for s, _, _ in odp["overdue"]}

    def q_overdue(top_):
        for s, items, is_top in odp["overdue"]:
            if is_top == top_:
                nd = new_docs(s)
                q(s, OD.reason(items), "recheck", {"overdue": items[:8], "filings": nd[:3]}, "overdue_top" if top_ else "overdue")
    q_overdue(True)  # a kill switch past due on a Buy / Hold: above everything except reviews
    # RULES.md R4: scores say Buy and only the dated trigger is missing: research can supply it (dated, quoted driver)
    # stocks where the free readers found a dated, verified forward statement go first (narrativ/reader.py; Claude still confirms)
    for s in sorted([s for s in syms if list(D(s).get("gates") or []) == ["R4"]], key=lambda s: (s not in fwd, rank[s]))[:6]:
        q(s, "scores say Buy but no dated trigger (RULES.md R4): find an order win, commissioning date or guidance raise with its date",
          "enrich", pos="trigger")
    q_overdue(False)

    def new_since(e, th):
        """Filed after the last research, or re-typed red (red_seen, a rule fix) on or after it: research dates have no time,
        so a same-day research may predate the re-typing; it stays queued until a later research day (at most a day of repeats)."""
        r = researched_on(th)
        return (e.get("date") or "") > r or (e.get("red_seen") or "") >= r
    for s, th in theses.items():
        evs = ([e for e in (mem.get(s) or {}).get("events", []) if e["sev"] == "red" and new_since(e, th) and EV.sourced(e)]
               or unread_bad_news(th, mem.get(s), today))
        if evs:  # unread_bad_news: a Buy held by bad news stays queued until a recheck records news_read
            q(s, "bad news filed since the last research: check kill switches and the thesis", "recheck", {"events": evs[:5]}, "bad_news")
    try:  # ledger stage 4: a material target behind, missed, lowered or not restated since the last research -> recheck
        from . import monitor as _MO
        for s, th in theses.items():
            bad = [x for x in _MO.context(s, today)["signals"] if x.get("material") == 1 and x.get("dir") in ("bad", "flag")
                   and x.get("kind") != "filing" and x.get("date", "") > researched_on(th)]
            if bad:
                q(s, "a material forward target went wrong since the last research (behind, missed, lowered or not restated): "
                     "check it against the filings and the thesis", "recheck", {"targets": [{k: x.get(k) for k in ("status", "text", "date")}
                                                                                         for x in bad[:5]]}, "target")
    except Exception as e:  # noqa: BLE001
        print(f"[ledger] queue: {e}")
    for s, th in theses.items():
        u = th.get("updated")
        new = [x for x in new_docs(s) if u and "transcript" in str(x.get("text", "")).lower()]
        if new:
            q(s, "new transcript filed: re-check promises and kill switches", "recheck", {"filings": new[:3]}, "transcript")
    for s, th in theses.items():  # AlphaStreet removed (owner, 28 Nov 2026): quotes citing its transcription move to the company's own
        n_as = json.dumps(th, default=str).count("api.alphastreet.co.in")
        if n_as:
            q(s, f"{n_as} quote(s) cite AlphaStreet's transcription, which is no longer used: re-source each quote from the exchange or "
                 "company transcript of the same call (same words), or drop it if the official transcript does not have it", "recheck",
              {"alphastreet_quotes": n_as}, "resource")
    for s, dead in (st.get("dead") or {}).items():  # quotes whose source link is dead: research swaps in a live copy of the same document
        if dead and s in theses:
            q(s, "source link no longer opens: replace it with a live copy of the same document (NSE archive, BSE AttachHis, company site) and keep the quote", "recheck", {"dead_links": dead[:5]}, "dead_link")
    for s in sorted(sorted(mem), key=lambda s: -(ev[s][0] if s in ev else 0)):
        due = [c for c in (mem[s] or {}).get("checkpoints", []) if c["status"] == "due"]
        if due and s in theses and (s in od_syms or new_docs(s)):  # nothing new to read and nothing overdue: no recheck
            q(s, "checkpoint due and a new document is filed", "recheck", {"checkpoints": due}, "checkpoint")

    def evs_any(s, th):  # any announcement filed since the last research
        return OD.events_since((mem.get(s) or {}).get("events"), th)
    for s, th in theses.items():  # watch: inspection observations (VAI, Form 483), court / tax / pollution board orders
        evs = [e for e in (mem.get(s) or {}).get("events", []) if e["sev"] == "watch" and new_since(e, th)]
        if evs:
            q(s, "possible bad news filed since the last research (inspection observations, court, tax or pollution board order): "
                 "open the filing, check kill switches and the thesis", "recheck", {"events": evs[:5]}, "watch")
    shocks = st.get("shock") or {}
    for s, th in theses.items():
        evs = [e for e in (mem.get(s) or {}).get("events", []) if e["sev"] == "green" and (e.get("date") or "") > researched_on(th)]
        if evs:
            q(s, "new announcement since the last research (order, capacity, approval or corporate action): update triggers", "recheck", {"events": evs[:5]}, "news")
        if s in shocks and (s in od_syms or new_docs(s) or evs_any(s, th)):  # a shock with nothing filed has nothing to check
            r1, r10 = shocks[s]
            q(s, f"price shock ({r1:+.1f}% today, {r10:+.1f}% in 10 sessions): look for a filed reason", "recheck", pos="shock")

    # decision-first: stocks that would be Buy-rated if a verified forward driver existed, then flagged filings to review,
    # then the rest of the funnel by priority (each gets a pack prepared by narrativ.packs)
    def has_driver(s):
        th = theses.get(s) or {}
        return bool((th.get("scan_raw") or {}).get("guidance") or (th.get("scan_raw") or {}).get("order_book") or th.get("drivers")
                    or any(p.get("status") == "pending" for p in th.get("promises", [])))

    def fresh(s):  # researched recently: an enrich now would mostly re-read the same documents
        r = researched_on(theses.get(s) or raw_theses.get(s) or {})
        return r > "2000" and (today - date.fromisoformat(r)).days < config.RECENT_RESEARCH_DAYS

    def no_story_hold(s):  # the quick check found no story: no new hunt until something new is filed or 90 days pass (phase 2)
        t = (raw_theses.get(s) or {}).get("triage") or {}
        d = iso_date(t.get("date"))
        return t.get("outcome") == "no_story" and bool(d) and (today - d).days < config.THESIS_STALE_DAYS and not new_docs(s)
    n_enrich = [0]

    def enrich(s, why, pos=None):
        # a never-studied stock is a first study (quick check first), not a driver hunt: with no caps the hunts took all 500+
        # of them on 28 Nov 2026 and the first-study list came out empty
        if s not in raw_theses:
            return
        if (config.ENRICH_PER_DAY is None or n_enrich[0] < config.ENRICH_PER_DAY) and not fresh(s) and s not in seen and not no_story_hold(s):
            n_enrich[0] += 1
            q(s, why, "enrich", pos=pos)
    top = st["top"]
    near = [s for s in top if not has_driver(s) and all(0 < t <= 3 for t in ev[s][2:5])]
    near.sort(key=lambda s: s not in fwd)  # stable: the free readers found a dated row -> first, then priority
    for s in near:
        enrich(s, f"one forward driver away from a Buy/Hold call (priority {pr(s)})", "near")
    # researched but no outlook scan (consistency check K3, owner 28 Nov 2026: "every information ties back to the stock"):
    # drivers were added without the scan, so the Outlook level cannot be rated; Claude writes the scan, highest priority first
    no_scan = sorted([s for s, th in theses.items() if th.get("drivers") and not (th.get("scan_raw") or th.get("scan")) and s in ev],
                     key=lambda s: -pr(s))
    for s in no_scan[:config.SCAN_GAP_PER_DAY]:
        q(s, "outlook scan missing: the research has drivers but no scan (guidance, order book, must-go-right items, kill switches, "
             "bull / base / bear): write the scan from the latest call and results", "enrich", {"complete": ["outlook scan"]}, "no_scan")
    for s, gp in odp["gaps"][:config.GAP_ENRICH_PER_DAY]:  # scan items with no quote / source / due date: only Claude can fill them
        q(s, OD.gap_reason(gp), "enrich", {"scan_gaps": gp[:8]}, "gaps")
    for s in top:
        fl = [k for k in (annc.get(s) or {}) if k in QUEUE_FLAGS and k not in ((theses.get(s) or {}).get("flag_reviews") or {})]
        if fl:
            q(s, f"subject-line red flag(s) {', '.join(fl)}: open the filing, confirm or dismiss", "review_flag", {"flags": fl}, "flag")
    for s in top:
        if not has_driver(s):
            enrich(s, f"no forward driver yet (priority {pr(s)})", "no_driver")
    for s, th in theses.items():
        if OD.stale_due(th, today, config.THESIS_STALE_DAYS, lambda s=s, th=th: s in od_syms or new_docs(s) or evs_any(s, th)):
            q(s, OD.STALE_REASON, "recheck", pos="stale")
    # grading (owner, 30 Nov 2026: "on the promise tracking, can we also add them in queue"): drivers' forward targets past due
    # and not graded, after every other group, no cap (narrativ/overdue.py plan "grade"; cooldown and new-document rules as overdue)
    for s, items in odp["grade"]:
        q(s, OD.grade_reason(items), "recheck", {"overdue": items[:8], "filings": new_docs(s)[:3]}, "grade")
    grade_of = dict(odp["grade"])
    for x in queue + spill:  # a stock queued in an earlier group carries its ungraded targets into the pack
        if x["symbol"] in grade_of and "overdue" not in x:
            x["overdue"] = grade_of[x["symbol"]][:8]
    # unexplained price falls (narrativ/pricebreak.py; owner, 30 Nov 2026: no cap): good stocks first, then the rest, by priority;
    # a stock already queued for something else carries the ask on its item instead
    try:  # fail-soft: a price-break error must not stop the queue being written
        for x in st.get("pb") or []:
            s, g = x["symbol"], bool(x.get("good"))
            ask = PBK.reason(x, g)
            cur = next((y for y in queue + spill if y["symbol"] == s), None)
            if cur is not None:
                cur["price_break"] = ask
                cur.update(PBK.since_field(x))
                if x.get("looks"):  # its look schedule (narrativ/pblooks.py)
                    cur["pb_looks"] = x["looks"]
                continue
            q(s, ask, "recheck" if s in raw_theses else "enrich",
              {"price_break": x["line"], **PBK.since_field(x)} | ({"pb_looks": x["looks"]} if x.get("looks") else {})
              | ({} if s in raw_theses else {"first_study": True}),
              "price_break" if g else "price_break_other")
    except Exception as e:  # noqa: BLE001
        print(f"[pricebreak] queue failed: {type(e).__name__}: {e}")
    gap_of = dict(odp["gaps"])
    for x in queue:  # every queued stock carries its scan gaps into the pack
        if x["symbol"] in gap_of and "scan_gaps" not in x:
            x["scan_gaps"] = gap_of[x["symbol"]][:8]
    RQ.label_positions(queue)  # why_pos: each item's group and place, in plain words (owner, 28 Nov 2026)
    # live feed (owner, 28 Nov 2026: "if we are done with top priority items, then we can feed the unread stories"): stocks that
    # pass every check, have enough data to score and were never studied; free readers' dated finds first, then priority
    first = [s for s in sorted(st["infunnel"], key=lambda s: (s not in fwd, -pr(s)))
             if s not in raw_theses and s not in seen and ev[s][1] != "Not enough data"][:config.FIRST_STUDY_PACKS]
    backlog = [{**x, "why_pos": "Missed today's queue cap; served when the queue's earlier work is done"} for x in spill] + [
        {**first_study_item(s, (mem.get(s) or {}).get("name"), pr(s), ev[s][1]),
         "why_pos": f"Never studied: {i + 1} of {len(first)} unread stories, served when the queue's top work is done"}
        for i, s in enumerate(first)]
    # promise history (narrativ/promisehist.py; owner, 30 Nov 2026: "upto 2 - 3 years of calls would be good"): every researched
    # stock whose past calls are not read back 3 years, after all other work, no cap; verified Buys, Buy candidates, readiness.
    # Kept out of the packs (the item lists its past calls); written to backlog.json after the backlog
    hist, in_q = [], seen | {x["symbol"] for x in backlog}
    rows_of = st.get("hist_rows") or {}
    from . import histdocs as HD
    no_doc = HD.unreadable(HD.load(OUT / HD.STORE.name))  # past calls whose cover letter could not be followed (packs job)
    for s in sorted((s for s in raw_theses if s in dec and s not in in_q),
                    key=lambda s: PH.order_key(D(s).get("d"), D(s).get("verified"), D(s).get("candidate"), rank.get(s))):
        if (h := PH.item(s, (mem.get(s) or {}).get("name"), raw_theses.get(s), rows_of.get(s), today, no_doc)):
            hist.append(h)
    for i, h in enumerate(hist):
        h["why_pos"] = (f"Promise history: {i + 1} of {len(hist)}, served after all other work (verified Buys first, then Buy "
                        "candidates, then how ready it is to buy)")
    for x in queue + backlog + hist:
        x["data_date"] = str(today)
    print(f"[queue] grading {len(odp['grade'])} stocks, promise history {len(hist)} stocks")
    return {"queue": queue, "backlog": backlog, "history": hist, "notes": notes, "waits": waits, "grade": len(odp["grade"])}


def write_trigger(queue: dict, backlog: dict, theses: dict, by: str, now: datetime, path: Path | None = None) -> dict:
    """data/packs_trigger.json: the items the research packs job (narrativ/packs.py `build`) would serve that have no pack
    from it yet (none, a light pack, or a pack the daily run built before the job existed). republish.yml starts packs.yml
    when `wanted` > 0. Written only when the list changed. -> the trigger."""
    from .packs import wanted
    p = path or TRIGGER
    w = wanted(queue, backlog, theses, str(now.astimezone(IST).date()))
    tr = {"at": now.astimezone(IST).isoformat(timespec="minutes"), "by": by, "data_date": queue.get("date"), "wanted": len(w),
          "symbols": w[:100]}
    old = _load(p, {})
    if {k: old.get(k) for k in ("data_date", "wanted", "symbols")} != {k: tr[k] for k in ("data_date", "wanted", "symbols")}:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(tr, indent=1, ensure_ascii=False))
    return tr


def main(now: datetime | None = None, st: dict | None = None, status: bool = True) -> dict:
    """Queue-only rebuild: queue.json and backlog.json from the stored state of the last daily build (`st`, default
    data/queue_state.json.gz) and the research and memory on disk; then, with `status`, queue_status.json and the packs
    trigger (narrativ/requeue.py writes both itself after the refill). No download, no other file. -> a report."""
    from . import memory as M
    from . import queuewatch as QW
    t0 = time.time()
    now = (now or datetime.now(IST)).astimezone(IST)
    st = st or load()
    if not st:
        print(f"[queue-only] no stored state ({STATE}): a daily run must build the queue")
        return {"ok": False, "why": "no stored state"}
    raw = _load(OUT / "theses.json", {})
    theses = verified_view(raw, _load(OUT / "research.json", {}), st)
    res = build(st, theses, raw, M.all_records())
    dd = st["date"]
    at = now.isoformat(timespec="minutes")
    q = {"date": dd, "items": res["queue"], "rebuilt": at}
    b = {"date": dd, "items": res["backlog"] + res["history"], "rebuilt": at}
    (OUT / "queue.json").write_text(json.dumps(q, indent=1, ensure_ascii=False))
    (OUT / "backlog.json").write_text(json.dumps(b, indent=1, ensure_ascii=False))
    rep = {"ok": True, "data_date": dd, "built": st.get("built"), "at": at, "queue": len(res["queue"]),
           "backlog": len(res["backlog"]), "history": len(res["history"]), "seconds": round(time.time() - t0, 1)}
    if not status:
        print(f"[queue-only] {json.dumps(rep)}")
        return rep
    try:
        tr = write_trigger(q, b, raw, "queue-only", now)
        rep["packs_wanted"] = tr["wanted"]
    except Exception as e:  # noqa: BLE001
        print(f"[queue-only] packs trigger failed: {type(e).__name__}: {e}")
    try:
        QW.write(now, q, raw, extra={"queue_only": rep})
    except Exception as e:  # noqa: BLE001
        print(f"[queue-only] queue status failed: {type(e).__name__}: {e}")
    print(f"[queue-only] {json.dumps(rep)}")
    return rep


if __name__ == "__main__":
    main()
