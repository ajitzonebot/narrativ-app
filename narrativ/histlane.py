"""Lane H: promise history read by the free models; Claude confirms in batches (owner, 1 Dec 2026: "yes do it, make sure this
change doesnt affect anything, make entire code aligned with this new PR", on moving promise-history extraction to the free
lanes with Claude confirming the rows).

Before: a `promise_history` item (narrativ/promisehist.py) had Claude read up to 4 past call transcripts whole, find every dated
or numeric forward statement and grade the due ones against later filings. Now the reader job (narrativ/reader.py daily) reads
those calls first:

  read    the calls the backlog's promise_history items list (cover letters followed: narrativ/histdocs.py), queue order
          (verified Buys first), with the Flash-Lite lane (reader.LITE_LANE), at most READ_CALLS documents a day and never
          below RESERVE calls of a model's day allowance (the lite lane, lane E and the story job share it). The reader's own
          checks keep a row (reader.clean: quote verbatim, numbers of the text in the quote), plus lane E's: the value with
          its unit in the quote (verify.value_check) and a due date only when the quote states the period, read against the
          call date (verify.due_support; else the period the quote implies, flagged). Only dated or numeric statements are
          kept (RESEARCH.md promise_history step 2). Lane D (Gemma) checks each dated row as it does the reader's.
  grade   a kept statement whose due date has passed gets a proposed outcome: the first document of the stock dated after the
          due date that the lanes can read (a later past call, else the latest call or presentation in data/reader/docs.json)
          is asked, in one call for all its due statements (GRADE_PROMPT), whether it states what happened; an answer counts
          only with a quote found word for word in that document. At most GRADE_CALLS a day.
  publish docs/data/history_rows.json: per stock, each call read with its rows and proposed grades, the calls the lane could
          not read, and the date each still-unread call was first listed (`pending`).

The feed (narrativ/next.py, confirm_item) then serves a promise_history item whose calls are read as a confirm item (group
"history_confirm"): the rows with their quotes, sources, call dates, dues and proposed grades. Claude confirms or rejects
each one and writes the confirmed ones as today (theses.json `promises` with `from_history: true`, `promise_history`
progress, the same verifier). A reader row never counts until Claude confirms it (RULES.md R4, RESEARCH.md). Calls the lane
could not read (scanned, no text, blocked) are listed as `claude_reads`: Claude reads those itself, as before. An item whose
calls the lane has not read yet waits up to WAIT_DAYS, then goes to Claude as before.
"""
import json
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from narrativ import histdocs as HD
from narrativ.verify import due_support, infer_due, quoted_in, value_check

NAME = "hist"                 # the lane's key in data/reader/store.json (per document url, beside lite / flash / lx / or)
ROWS = Path("docs/data/history_rows.json")
BACKLOG, QUEUE = Path("docs/data/backlog.json"), Path("docs/data/queue.json")
READ_CALLS = 150              # past calls read a day
GRADE_CALLS = 60              # grading calls a day
RESERVE = 60                  # calls of a model's day allowance the lane leaves (lite lane, lane E, the story job)
TRIES = 3                     # failures after which the lane stops trying a document
WAIT_DAYS = 3                 # the feed holds an item whose calls are not read yet this long, then serves it to Claude
GRADES = ("delivered", "beat", "partly", "missed", "delayed")  # = promisehist.GRADED
CONFIRM_REASON = ("promise history, read by the free models: confirm or reject each row in `free_rows` (the statement, its "
                  "quote and call, the due date and any proposed grade with the outcome's quote) and write the confirmed ones as "
                  "promises with from_history (RESEARCH.md promise_history, confirm items); read only the calls in "
                  "`claude_reads` yourself")

GRADE_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
        "n": {"type": "integer"},
        "status": {"type": "string", "enum": [*GRADES, "unknown"]},
        "text": {"type": "string"},
        "quote": {"type": "string"}},
        "required": ["n", "status"]}}},
    "required": ["items"]}

GRADE_PROMPT = """You read one filed document of an Indian listed company (an earnings call transcript or an investor presentation),
dated {date}. Below are statements management made on earlier calls, each with the period it was due. For each statement, say
whether THIS document states what happened:
- delivered: done as said; beat: exceeded; partly: in part, or less than a quarter late; missed: did not happen, or the
  guidance was cut; delayed: management moved the date; unknown: this document does not say.
- quote: copy the sentence(s) that state the outcome exactly as written in the document, character for character, 1 to 3
  sentences. Never paraphrase. Empty when unknown. A quote that is not found verbatim is discarded.
- text: one plain line saying what the document states. Numbers only if they are in the quote.
- Never guess: unknown unless the document states the outcome of that same statement.

STATEMENTS:
{rows}
"""


def _d(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def _load(p: Path, default):
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except (ValueError, OSError):
        return default


def items(queue: dict | None = None, backlog: dict | None = None) -> list[dict]:
    """The promise_history items in serve order (queue.json first, then backlog.json)."""
    q = queue if queue is not None else _load(QUEUE, {})
    b = backlog if backlog is not None else _load(BACKLOG, {})
    out, seen = [], set()
    for it in list((q or {}).get("items") or []) + list((b or {}).get("items") or []):
        if it.get("task") == "promise_history" and it.get("symbol") and it["symbol"] not in seen:
            seen.add(it["symbol"])
            out.append(it)
    return out


def todo(hist_items: list[dict], hstore: dict, store: dict) -> list[dict]:
    """Past calls to read, in serve order: each readable call of each item (cover letters followed) the lane has not read and
    has not failed TRIES times."""
    out = []
    for it in hist_items:
        served = HD.apply_item(it, hstore)
        for d in (served or {}).get("history_docs") or []:
            u = d.get("url")
            e = ((store.get(u) or {}).get(NAME)) or {}
            if u and "rows" not in e and (e.get("fails") or 0) < TRIES:
                out.append({"s": it["symbol"], "url": u, "date": d.get("date"), "filing": d.get("filing"), "kind": "transcript"})
    return out


def accept(raw: list[dict] | None, text: str, said_on: str | None) -> tuple[list[dict], dict]:
    """Rows kept from one call: the reader's checks (reader.clean), the value with its unit in the quote, a due date only when
    the quote states the period (else the one it implies, flagged), and only dated or numeric statements."""
    from narrativ import reader as R
    rows, drop = R.clean(list(raw or []), text)
    drop = Counter(drop)
    kept: list[dict] = []
    for r in rows:
        if r.get("value") is not None and value_check(r["value"], r.get("unit"), r["quote"], text):
            drop["unit: value not stated with this unit"] += 1
            continue
        if r.get("due") and due_support(r["due"], r["quote"], said_on) is None:
            inf = infer_due(r["quote"], said_on)
            r["due_unsupported"] = r["due"]
            r["due"] = inf[0] if inf else None
            drop["flagged: due not stated in quote"] += 1
        if not r.get("due") and r.get("value") is None:
            drop["not dated or numeric"] += 1
            continue
        if r.get("kind") == "risk":
            drop["a risk, not a promise"] += 1
            continue
        if any(R.matches(r, k) for k in kept):
            drop["same statement twice"] += 1
            continue
        r["source"] = "history"
        kept.append(r)
    return kept, dict(drop)


def run(lane: list[str], key: str, store: dict, lock, stop_at: float, ns_box: list, log: dict, quota, checks: list | None,
        hist_items: list[dict] | None = None) -> None:
    """Read the listed past calls (see the module note). Writes the store as it goes, like the other lanes."""
    from narrativ import packs
    from narrativ import reader as R
    hist_items = items() if hist_items is None else hist_items
    hstore = HD.load(HD.STORE)
    docs = todo(hist_items, hstore, store)
    log[f"{NAME}_todo"] = len(docs)
    bad400: Counter = Counter()
    today = str(datetime.now(R.IST).date())
    for d in docs:
        if log[f"{NAME}_read"] >= READ_CALLS or time.time() > stop_at:
            break
        ok = [m for m in lane if quota.left(m) > RESERVE]
        if not ok:
            log[f"{NAME}_stop_reserve"] += 1
            break
        with lock:
            if ns_box[0] is None:
                from narrativ.filings import NSESession
                ns_box[0] = NSESession()
            text, _pages, _src = packs.doc_text(d["url"], ns_box[0], "transcript")
            e = store.setdefault(d["url"], {"s": d["s"], "kind": "transcript", "date": d["date"]})
            if not text or len(text.strip()) < 500:
                e[NAME] = {"model": ok[0], "at": today, "fails": TRIES, "error": "no text layer or not reachable"}
                log[f"{NAME}_no_text"] += 1
                continue
        from narrativ.quota import tokens
        est = tokens(min(len(text), R.MAX_DOC_CHARS) + len(R.PROMPT))
        raw, meta, model, called = R._read_lane(ok, key, text, est, stop_at, quota, bad400, log, NAME)
        if not called:
            break
        if model is None:
            continue
        meta.pop("_t0", None)
        if meta.get("error"):
            with lock:
                prev = e.get(NAME) or {}
                e[NAME] = {"model": model, "fails": (prev.get("fails") or 0) + 1, "error": str(meta["error"])[:200]}
            log[f"{NAME}_errors"] += 1
            continue
        rows, drop = accept(raw, text, d["date"])
        with lock:
            e[NAME] = {"model": model, "at": today, "rows": rows, "dropped": drop, "call_date": d["date"]}
            if d.get("filing"):
                e[NAME]["filing"] = d["filing"]
            R.STORE.write_text(json.dumps(store, ensure_ascii=False, indent=0))
            if checks is not None:  # lane D: Gemma checks each dated row against the text around its quote
                for i, r in enumerate(rows):
                    if r.get("due") or r.get("value") is not None:
                        checks.append((d["url"], NAME, i, R.context(text, r["quote"]), r))
        log[f"{NAME}_read"] += 1
        log[f"{NAME}_rows"] += len(rows)
        print(f"[reader] {NAME} {d['s']} call {d['date']} ({model}): {len(rows)} kept, {drop or 'none dropped'}")


def _docs_of(store: dict, docs_index: list[dict]) -> dict:
    """Per stock, every document the lanes can read, oldest first: past calls read by this lane (call date) and the reader's
    indexed latest documents (data/reader/docs.json)."""
    by: dict = {}
    for u, e in store.items():
        h = e.get(NAME) or {}
        if "rows" in h and e.get("s"):
            by.setdefault(e["s"], {})[u] = (str(h.get("call_date") or e.get("date") or "")[:10], "transcript")
    for d in docs_index or []:
        if d.get("s") and d.get("url"):
            by.setdefault(d["s"], {}).setdefault(d["url"], (str(d.get("date") or "")[:10], d.get("kind") or "transcript"))
    return {s: sorted(((dt, u, k) for u, (dt, k) in m.items() if dt), key=lambda x: x[0]) for s, m in by.items()}


def due_rows(store: dict, today: date) -> dict:
    """Per stock: [(url, index, row)] of kept rows whose due date has passed and not graded yet."""
    out: dict = {}
    for u, e in store.items():
        for i, r in enumerate(((e.get(NAME) or {}).get("rows")) or []):
            due = _d(r.get("due"))
            if due and due < today and not r.get("proposed"):
                out.setdefault(e.get("s"), []).append((u, i, r))
    return out


def settling_doc(docs: list[tuple], due: date, tried: set | None = None) -> tuple | None:
    """The first document dated after the due date (it reports the period that settles the statement) that was not asked
    about this statement before (`tried`: documents that did not state the outcome; the next one may)."""
    return next((x for x in docs if x[0] > str(due) and x[1] not in (tried or ())), None)


def check_grades(raw: list[dict] | None, batch: list[tuple], text: str, doc_url: str, doc_date: str, model: str) -> dict:
    """{batch index: proposed grade} for answers with a status that grades and a quote found word for word in the document."""
    out = {}
    for a in raw or []:
        try:
            n = int(a.get("n")) - 1
        except (TypeError, ValueError):
            continue
        q = str(a.get("quote") or "")
        if not (0 <= n < len(batch)) or a.get("status") not in GRADES or not q or not quoted_in(q, text):
            continue
        out[n] = {"status": a["status"], "text": str(a.get("text") or "")[:300], "quote": q, "source": doc_url, "date": doc_date,
                  "model": model}
    return out


def grade(lane: list[str], key: str, store: dict, lock, stop_at: float, ns_box: list, log: dict, quota,
          docs_index: list[dict] | None = None) -> None:
    """Proposed outcomes for the statements now due (see the module note)."""
    from narrativ import packs
    from narrativ import reader as R
    from narrativ.quota import tokens
    today = datetime.now(R.IST).date()
    docs = _docs_of(store, docs_index if docs_index is not None else _load(R.DOCS, {}).get("docs") or [])
    bad400: Counter = Counter()
    for s, rows in due_rows(store, today).items():
        groups: dict = {}
        for u, i, r in rows:
            x = settling_doc(docs.get(s) or [], _d(r["due"]), set(r.get("grade_tried") or []))
            if x is None:
                continue  # nothing filed after the due date yet: tried again on a later run
            groups.setdefault(x, []).append((u, i, r))
        for (dt, doc_url, kind), batch in groups.items():
            if log[f"{NAME}_graded_calls"] >= GRADE_CALLS or time.time() > stop_at:
                return
            ok = [m for m in lane if quota.left(m) > RESERVE]
            if not ok:
                return
            with lock:
                if ns_box[0] is None:
                    from narrativ.filings import NSESession
                    ns_box[0] = NSESession()
                text, _p, _src = packs.doc_text(doc_url, ns_box[0], kind)
            if not text or len(text.strip()) < 500:
                continue
            listing = "\n".join(f"{n + 1}. (said {(store.get(u) or {}).get(NAME, {}).get('call_date')}, due {r['due']}) "
                                f"\"{r['quote']}\"" for n, (u, _i, r) in enumerate(batch))
            prompt = GRADE_PROMPT.format(date=dt, rows=listing)
            raw, meta, model, called = R._read_lane(ok, key, text, tokens(min(len(text), R.MAX_DOC_CHARS) + len(prompt), 1500),
                                                    stop_at, quota, bad400, log, f"{NAME}_grade", prompt, GRADE_SCHEMA)
            if not called:
                return
            if model is None or (meta or {}).get("error"):
                continue  # refused or failed: not the document's answer; asked again on a later run
            log[f"{NAME}_graded_calls"] += 1
            got = check_grades(raw, batch, text, doc_url, dt, model)
            with lock:
                for n, (u, i, r) in enumerate(batch):
                    cur = (((store.get(u) or {}).get(NAME) or {}).get("rows") or [])
                    if i < len(cur) and cur[i].get("quote") == r.get("quote"):
                        if n in got:
                            cur[i]["proposed"] = got[n]
                            log[f"{NAME}_graded"] += 1
                        else:  # this document does not state the outcome: the next later one is asked
                            cur[i]["grade_tried"] = sorted(set(cur[i].get("grade_tried") or []) | {doc_url})
                R.STORE.write_text(json.dumps(store, ensure_ascii=False, indent=0))


def publish(store: dict, hist_items: list[dict] | None = None, today: date | None = None, path: Path = ROWS) -> dict:
    """docs/data/history_rows.json: per stock the calls read with their rows, the calls the lane could not read, and the
    first date each listed call was seen still unread (`pending`), carried from the last file."""
    today = today or date.today()
    prev = _load(path, {})
    hist_items = items() if hist_items is None else hist_items
    stocks: dict = {}
    for u, e in store.items():
        h = e.get(NAME) or {}
        if not h or not e.get("s"):
            continue
        st = stocks.setdefault(e["s"], {"calls": [], "failed": []})
        if "rows" in h:
            st["calls"].append({"date": h.get("call_date") or e.get("date"), "url": u, "filing": h.get("filing"),
                                "model": h.get("model"), "read": h.get("at"), "rows": h["rows"]})
        elif (h.get("fails") or 0) >= TRIES:
            st["failed"].append({"date": e.get("date"), "url": u, "why": h.get("error")})
    for st in stocks.values():
        st["calls"].sort(key=lambda c: str(c.get("date") or ""), reverse=True)
    pend_prev = (prev or {}).get("pending") or {}
    hstore = HD.load(HD.STORE)
    pending = {}
    for it in hist_items:
        for d in (HD.apply_item(it, hstore) or {}).get("history_docs") or []:
            u = d.get("url")
            h = ((store.get(u) or {}).get(NAME)) or {}
            if u and "rows" not in h and (h.get("fails") or 0) < TRIES:
                pending[u] = pend_prev.get(u) or str(today)
    doc = {"date": str(today), "note": "Found by the free AI models in past earnings calls; quotes verified word for word by code. "
           "Not counted until Narrativ.ai (Claude) confirms them in the stock's research.", "stocks": stocks, "pending": pending}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=0))
    return doc


def confirm_item(it: dict, rows_doc: dict | None, today: str) -> tuple[str, dict]:
    """How the feed serves a promise_history item (after histdocs.apply_item): ("confirm", item with `free_rows` and
    `claude_reads`), ("wait", item) while a listed call is not read yet and was first listed under WAIT_DAYS ago, or
    ("claude", item unchanged) when the lane read none of its calls (Claude reads them, as before), or before the lane first
    published its rows (docs/data/history_rows.json without a date)."""
    if not (rows_doc or {}).get("date"):
        return "claude", it
    sym = it.get("symbol")
    st = ((rows_doc or {}).get("stocks") or {}).get(sym) or {}
    calls = {c.get("url"): c for c in st.get("calls") or []}
    failed = {f.get("url") for f in st.get("failed") or []}
    pend = (rows_doc or {}).get("pending") or {}
    t = _d(today) or date.today()
    read, mine, waiting = [], [], False
    for d in it.get("history_docs") or []:
        u = d.get("url")
        if u in calls:
            read.append({**calls[u], "call": d.get("title"), "date": d.get("date") or calls[u].get("date")})
        elif u in failed:
            mine.append(d)
        else:
            since = _d(pend.get(u)) or _d(it.get("data_date")) or t
            if (t - since).days < WAIT_DAYS:
                waiting = True
            else:
                mine.append(d)
    if waiting:
        return "wait", it
    if not read:
        return "claude", it
    return "confirm", {**it, "free_rows": read, "claude_reads": mine,
                       "reason": f"{CONFIRM_REASON}. {it.get('reason') or ''}".strip()}


def wait_reason() -> str:
    return f"promise history: past calls queued for the free reader (served to Claude after {WAIT_DAYS} days if not read)"
