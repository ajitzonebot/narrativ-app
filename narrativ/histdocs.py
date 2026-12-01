"""Past calls for promise history: cover letters followed to the transcript (owner, 1 Dec 2026: "yeah cover letters should be
read").

A promise_history item (narrativ/promisehist.py) lists a stock's past call filings (`history_docs`). Many are one-page cover
letters ("the transcript is available at <link>"): issue log 652369c101 AJANTPHARM, 3a9c2d969b RML, 0102ceaf27 CEATLTD (all
4 letters, no text). The research run could not open them and blocked the stock. The latest-call packs already follow a
letter's links (narrativ/packs.py doc_text, website_docs); this module does the same for past calls, in the research packs job
(packs.yml), and keeps each outcome in docs/data/history_docs.json:

    {"checked": {<filing url>: {"date": "2026-12-01", "url": <readable document url> | null, "why": <reason> | null}}}

`url` equal to the filing: the filing itself is a readable transcript. Another url: the document the letter links to (the item
then carries it as `url` and the letter as `filing`, quote with the url). `why`: no readable document, one of WHYS. The feed
(narrativ/next.py) swaps the links in the served item and lists the unreadable calls as `unreadable_calls`; an item whose every
listed call is unreadable is not served, and the next queue build (promisehist.item `skip`) lists the older calls instead, so
the stock walks past them. A failure is tried again after RETRY_DAYS (a site may come back); a readable outcome is kept.
"""
import json
import re
import time
from datetime import date, timedelta
from pathlib import Path

STORE = Path("docs/data/history_docs.json")
WHY_BLOCKED = "site blocks automated reads"
WHY_NO_LINK = "no public transcript: letter has no link"
WHY_SCRIPTS = "page builds its document list with scripts"
WHY_NOT_FOUND = "transcript for this call not found on the pages the letter links to"
WHYS = (WHY_BLOCKED, WHY_NO_LINK, WHY_SCRIPTS, WHY_NOT_FOUND)
RETRY_DAYS = 7
MINUTES = 12.0       # time budget per packs job (the packs themselves come first)
NOTE = "the exchange filing is a cover letter; this is the document it links to: quote with this url"
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def load(path: Path = STORE) -> dict:
    try:
        d = json.loads(path.read_text()) if path.exists() else {}
    except (ValueError, OSError):
        d = {}
    return d if isinstance(d.get("checked"), dict) else {"checked": {}}


def save(store: dict, path: Path = STORE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, ensure_ascii=False, indent=0, sort_keys=True))


def unreadable(store: dict) -> set[str]:
    """Filing urls with no readable document (for promisehist.item `skip`)."""
    return {u for u, e in (store.get("checked") or {}).items() if isinstance(e, dict) and e.get("why")}


def apply_item(it: dict, store: dict) -> dict | None:
    """The item with each past call's readable url (the letter kept as `filing`) and its unreadable calls moved to
    `unreadable_calls`; None when every listed call is unreadable."""
    ch = store.get("checked") or {}
    keep, bad = [], []
    for d in it.get("history_docs") or []:
        e = ch.get(d.get("url")) if isinstance(d, dict) else None
        if e and e.get("why"):
            bad.append({**d, "why": e["why"]})
        elif e and e.get("url") and e["url"] != d.get("url"):
            keep.append({**d, "url": e["url"], "filing": d["url"], "source_note": NOTE})
        else:
            keep.append(d)
    if not bad and keep == list(it.get("history_docs") or []):
        return it
    if not keep:
        return None
    return {**it, "history_docs": keep, "unreadable_calls": bad}


def _due(e: dict | None, today: date) -> bool:
    """Whether a filing url is to be checked now: never checked, or a failure older than RETRY_DAYS."""
    if not e:
        return True
    if not e.get("why"):
        return False
    try:
        return (today - date.fromisoformat(str(e.get("date"))[:10])).days >= RETRY_DAYS
    except ValueError:
        return True


def call_tokens(d: str) -> set[str]:
    """Words a call's own transcript link or title carries: its quarter (a call discusses the quarter that ended before it:
    Q2 FY27 for a call in Oct-Dec 2026), the call's month and year, its date. Lowercase, letters and digits only."""
    c = date.fromisoformat(d[:10])
    qe = date(c.year, ((c.month - 1) // 3) * 3 + 1, 1) - timedelta(days=1)  # the quarter that ended before the call's quarter
    fy = qe.year + 1 if qe.month >= 4 else qe.year
    q = {6: 1, 9: 2, 12: 3, 3: 4}[qe.month]
    mon = MONTHS[c.month - 1]
    return {f"q{q}fy{fy % 100:02d}", f"q{q}fy{fy}", f"q{q}{fy % 100:02d}", f"{mon}{c.year}", f"{mon}{c.year % 100:02d}",
            c.strftime("%d%m%Y"), c.strftime("%Y%m%d"), c.strftime("%d%m%y")}


def matches(text: str, d: str) -> bool:
    """A transcript link (url and its text) that names the call's quarter or date."""
    t = re.sub(r"[^a-z0-9]", "", text.lower())
    t = re.sub(r"(january|february|march|april|june|july|august|september|october|november|december)",
               lambda m: m.group(1)[:3], t)
    return any(k in t for k in call_tokens(d))


def resolve(url: str, call_date: str | None, ns, P=None) -> dict:
    """{"url": readable document url} or {"why": reason} for one past call filing. P: narrativ.packs (tests pass a stub)."""
    if P is None:
        from . import packs as P
    txt, _pages = P._text(url, ns)
    if txt is None:
        return {}  # the exchange filing itself did not load: nothing recorded, tried again next job
    if not P.thin_text(txt):
        return {"url": url}
    txt2, _p2, src = P.doc_text(url, ns, "transcript")
    if src != url and txt2 and not P.thin_text(txt2):
        return {"url": src}
    links = P.letter_links(url, ns, txt)
    if not links:
        return {"why": WHY_NO_LINK}
    pages = [u for u in links if not u.lower().split("?")[0].endswith(".pdf")]
    if pages and call_date:
        for w in P.website_docs(pages, cap=12):
            if w.get("kind") == "transcript" and matches(f"{w['url']} {w.get('title') or ''}", call_date):
                t3, _p3 = P._text(w["url"], ns)
                if t3 and not P.thin_text(t3):
                    return {"url": w["url"]}
    st = [P.WEB_STATUS.get(u) for u in links]
    if any(s == "unreachable" or s in P.BLOCKED_STATUS for s in st):
        return {"why": WHY_BLOCKED}
    from . import browser
    if not browser.enabled() and any(u in P.NO_PDF_PAGES for u in pages):
        return {"why": WHY_SCRIPTS}  # its HTML links no PDF and no browser ran here: the list is likely filled in by a script
    return {"why": WHY_NOT_FOUND}


def run(items: list[dict], ns_factory, today: date, minutes: float = MINUTES, store: dict | None = None, P=None) -> dict:
    """The packs job: past calls of promise_history items (backlog order, most important stocks first) not yet checked, within
    `minutes`. Saves the store; -> {checked, readable, letters_followed, unreadable, not_reached}."""
    store = store if store is not None else load()
    ch = store.setdefault("checked", {})
    t0, ns = time.time(), None
    rep = {"checked": 0, "readable": 0, "letters_followed": 0, "unreadable": 0, "not_reached": 0}
    for it in items:
        if it.get("task") != "promise_history":
            continue
        for d in it.get("history_docs") or []:
            u = d.get("url") if isinstance(d, dict) else None
            if not u or not _due(ch.get(u), today):
                continue
            if time.time() - t0 > minutes * 60:
                rep["not_reached"] += 1
                continue
            ns = ns or ns_factory()
            try:
                r = resolve(u, d.get("date"), ns, P)
            except Exception as e:  # noqa: BLE001
                print(f"[history] {u[-60:]}: {type(e).__name__}: {str(e)[:80]}")
                continue
            if not r:
                continue
            rep["checked"] += 1
            ch[u] = {"date": str(today), "url": r.get("url"), "why": r.get("why")}
            if r.get("why"):
                rep["unreadable"] += 1
            else:
                rep["readable"] += 1
                rep["letters_followed"] += int(r["url"] != u)
    save(store)
    print(f"[history] {json.dumps(rep)}")
    return rep
