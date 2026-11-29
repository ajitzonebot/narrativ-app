"""Golden-set accuracy test for forward-statement extraction (owner request 29 Nov 2026). Scores any extractor's rows (the
free reader's Flash-Lite and Flash lanes, langextract, a new prompt or model) against tests/golden/forward_set.json.

The set: documents (transcripts, presentations) on which Claude's research has 2+ drivers or promises that narrativ/verify.py
passed with a quote, a source url and a due date the quote states (docs/data/research.json: in the verified output and
`due_verified`). Each document's text, as verify.fetch_text read it (pypdf / pdfplumber, plus docling's text when it exists),
is committed gzipped in tests/golden/texts/, so scoring needs no network and no data branch. Claude's items are a reference,
not a complete list: a missed item counts against recall; an extra row is unscored (never counted as wrong) unless it is
clearly wrong, which is counted apart by three rules: its quote is not in the document, its quote has a question mark (an
analyst's question; a heuristic: a management answer ending "right?" is flagged too), or its due date is before the
document's date (a past period or an as-of figure, not a forward statement). There is no precision figure: an unscored row
may be a correct statement Claude did not use.

Measures, per source, over the golden documents the source has rows for:
  recall          expected items found by a row whose quote passes verify.quoted_in on the document text, same statement by
                  reader.matches (one quote inside the other, or 60% of the shorter quote's words and all its numbers shared);
                  `recall_any_pct` also counts rows whose quote is not verbatim;
  quote_verified  share of the source's rows whose quote passes verify.quoted_in on the document text;
  due agreement   of the found items, those where a matching row's due falls in the same month as Claude's due, or, for a
                  promise, up to verify.PROMISE_SETTLE_DAYS before it (a promise may be due on the results date that settles
                  the period, the verifier's rule);
  by_kind         recall per Claude item kind (driver kinds: capacity, demand, margin, ...; promise kinds: results, factory, ...).

  python3 scripts/eval_extraction.py                         # reader lanes and langextract runs, printed
  python3 scripts/eval_extraction.py --source reader:lite --json
  python3 scripts/eval_extraction.py --source lx_test --source reader_test:lite --same-docs   # like for like
  python3 scripts/eval_extraction.py --rows my_rows.json     # any extractor: {url: [rows]} or {url: {"rows": [rows]}}
  python3 scripts/eval_extraction.py --write-baseline        # record today's reader recall in tests/golden/baseline.json
  python3 scripts/eval_extraction.py --build                 # rebuild the set (network: fetches the documents' text)
Rows need `quote`; `due` (YYYY-MM-DD) and `kind` are used when present. Documents are matched by file name, so the same NSE
file on nsearchives.nseindia.com and .in is one document (as reader.agreement does).
"""
import argparse
import gzip
import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from narrativ.reader import matches  # noqa: E402
from narrativ.verify import PROMISE_SETTLE_DAYS, norm, quoted_in  # noqa: E402

GOLDEN = ROOT / "tests/golden/forward_set.json"
TEXTS = ROOT / "tests/golden/texts"
BASELINE = ROOT / "tests/golden/baseline.json"
STORE = ROOT / "data/reader/store.json"
LX_TRIAL = ROOT / "data/reader/lx_trial.json"
LX_TEST = ROOT / "data/reader_test/langextract-gemini-3.5-flash-lite.json"
READER_TEST = {"reader_test:lite": ROOT / "data/reader_test/gemini-3.5-flash-lite.json",  # reader --test, 19 Nov 2026: the same
               "reader_test:flash": ROOT / "data/reader_test/gemini-3.8-flash.json"}      # single-call reader lx_test compares with
RESEARCH = ROOT / "docs/data/research.json"
BASELINE_SOURCES = ("reader:lite", "reader:best")
TOLERANCE = 5  # recall points a source may drop below its baseline


def fname(url: str) -> str:
    """Document key: the file name, lower case (the same file is served by both NSE archive hosts)."""
    return str(url or "").split("?")[0].rstrip("/").rsplit("/", 1)[-1].lower()


# --- the golden set ---------------------------------------------------------------------------------------------------

def load_set(path: Path = GOLDEN) -> dict:
    return json.loads(path.read_text())


def doc_text(doc: dict, texts: Path = TEXTS) -> str:
    """The document's committed text; raises if its sha256 differs from the one recorded when the set was built."""
    t = gzip.decompress((texts / doc["text"]["file"]).read_bytes()).decode()
    if hashlib.sha256(t.encode()).hexdigest() != doc["text"]["sha256"]:
        raise ValueError(f"text of {doc['url']} changed since the set was built")
    return t


def due_agrees(expected: dict, due) -> bool:
    """Same month as Claude's due; for a promise also a period end up to PROMISE_SETTLE_DAYS before it."""
    try:
        e, r = date.fromisoformat(str(expected.get("due"))[:10]), date.fromisoformat(str(due)[:10])
    except ValueError:
        return False
    if (e.year, e.month) == (r.year, r.month):
        return True
    return expected.get("type") == "promise" and r <= e <= r + timedelta(days=PROMISE_SETTLE_DAYS)


def _flag(row: dict, verified: bool, doc_date: str | None) -> str | None:
    """Why a row that matches no expected item is clearly wrong, or None (unscored)."""
    if not verified:
        return "quote not in document"
    if "?" in str(row.get("quote") or ""):
        return "question mark"
    due = str(row.get("due") or "")[:10]
    if doc_date and len(due) == 10 and due < doc_date[:10]:
        return "due before document date"
    return None


_VER: dict = {}  # (text sha256, quote) -> verify.quoted_in: the reader lanes share most rows, and each call normalises the text


def _verified(q: str, text: str, sha: str) -> bool:
    k = (sha, q)
    if k not in _VER:
        _VER[k] = bool(q) and quoted_in(q, text)
    return _VER[k]


def score(golden: dict, rows_by_doc: dict, name: str = "rows", texts: Path = TEXTS) -> dict:
    """Score one source. rows_by_doc: {fname(url): [rows]}; a golden document missing from it is `not read` and left out."""
    t = Counter()
    by_kind: dict = defaultdict(Counter)
    flags, per_doc, not_read = Counter(), [], []
    for doc in golden["documents"]:
        rows = rows_by_doc.get(fname(doc["url"]))
        if rows is None:
            not_read.append(doc["symbol"])
            continue
        text = doc_text(doc, texts)
        ver = [_verified(str(r.get("quote") or ""), text, doc["text"]["sha256"]) for r in rows]
        used = [False] * len(rows)
        d = Counter(items=len(doc["items"]), rows=len(rows), verified=sum(ver))
        for it in doc["items"]:
            hit = [i for i, r in enumerate(rows) if matches(it, r)]
            ok = [i for i in hit if ver[i]]
            for i in ok:  # a row whose quote is not in the document is counted as such even when it matches an item
                used[i] = True
            k = by_kind[f"{it['type']}:{it['kind']}"]
            k["items"] += 1
            d["found_any"] += bool(hit)
            if ok:
                d["found"] += 1
                k["found"] += 1
                dues = [rows[i].get("due") for i in ok if rows[i].get("due")]
                d["found_with_due"] += bool(dues)
                d["due_agree"] += any(due_agrees(it, x) for x in dues)
        for i, r in enumerate(rows):
            if not used[i]:
                f = _flag(r, ver[i], doc.get("date"))
                flags[f or "unscored"] += 1
        t.update(d)
        per_doc.append({"symbol": doc["symbol"], "kind": doc["kind"], **dict(d)})
    pct = lambda a, b: round(100 * a / b, 1) if b else None  # noqa: E731
    return {"source": name, "docs_scored": len(per_doc), "docs_not_read": not_read, "items": t["items"], "found": t["found"],
            "recall_pct": pct(t["found"], t["items"]), "recall_any_pct": pct(t["found_any"], t["items"]),
            "rows": t["rows"], "rows_verified": t["verified"], "quote_verified_pct": pct(t["verified"], t["rows"]),
            "found_with_due": t["found_with_due"], "due_agree": t["due_agree"],
            "due_agree_pct": pct(t["due_agree"], t["found_with_due"]),
            "extras": {"unscored": flags["unscored"], "quote_not_in_document": flags["quote not in document"],
                       "question_mark": flags["question mark"], "due_before_document_date": flags["due before document date"]},
            "by_kind": {k: {"items": v["items"], "found": v["found"], "recall_pct": pct(v["found"], v["items"])}
                        for k, v in sorted(by_kind.items())},
            "docs": per_doc}


# --- sources ------------------------------------------------------------------------------------------------------------

def reader_rows(store: dict, lane: str) -> dict:
    """{fname: rows} from data/reader/store.json. lane lite / flash, or best: Flash rows when it has any, else Flash-Lite
    (the choice reader.forward makes)."""
    out = {}
    for url, e in store.items():
        if lane == "best":
            r = next((e[m] for m in ("flash", "lite") if (e.get(m) or {}).get("rows")), None) or \
                next((e[m] for m in ("flash", "lite") if "rows" in (e.get(m) or {})), None)
        else:
            r = e.get(lane) if "rows" in (e.get(lane) or {}) else None
        if r is not None:
            out[fname(url)] = r["rows"]
    return out


def lx_trial_rows(js: dict) -> dict:
    """data/reader/lx_trial.json (scripts/lx_trial.py, 29 Nov 2026): langextract rows per document."""
    return {fname(u): d["lx_rows"] for u, d in (js.get("docs") or {}).items() if "lx_rows" in d}


def per_stock_rows(js: dict) -> dict:
    """data/reader_test/<model>.json (reader --test, narrativ/lxtrial.py): {symbol: {url, rows}}."""
    return {fname(d["url"]): d["rows"] for d in js.values() if isinstance(d, dict) and "rows" in d and d.get("url")}


def generic_rows(js: dict) -> dict:
    """{url: [rows]} or {url: {"rows": [rows]}}."""
    return {fname(u): (v.get("rows") or []) if isinstance(v, dict) else v for u, v in js.items()}


def sources(names: list[str] | None = None) -> dict:
    """{name: rows_by_doc} for the stored rows that exist in this checkout."""
    out = {}
    store = json.loads(STORE.read_text()) if STORE.exists() else None
    for lane in ("lite", "flash", "best"):
        if store is not None:
            out[f"reader:{lane}"] = lambda lane=lane: reader_rows(store, lane)
    if LX_TRIAL.exists():
        out["lx_trial"] = lambda: lx_trial_rows(json.loads(LX_TRIAL.read_text()))
    if LX_TEST.exists():
        out["lx_test"] = lambda: per_stock_rows(json.loads(LX_TEST.read_text()))
    for k, f in READER_TEST.items():
        if f.exists():
            out[k] = lambda f=f: per_stock_rows(json.loads(f.read_text()))
    return {k: f() for k, f in out.items() if not names or k in names}


# --- report and baseline ------------------------------------------------------------------------------------------------

def line(s: dict) -> str:
    return (f"{s['source']:<12} docs {s['docs_scored']:>2}  recall {s['found']}/{s['items']} = {s['recall_pct']}% "
            f"(any quote {s['recall_any_pct']}%)  quote-verified {s['rows_verified']}/{s['rows']} = {s['quote_verified_pct']}%  "
            f"due agree {s['due_agree']}/{s['found_with_due']} = {s['due_agree_pct']}%  extras {s['extras']}")


def baseline_of(results: dict) -> dict:
    return {k: {"recall_pct": results[k]["recall_pct"], "docs_scored": results[k]["docs_scored"], "items": results[k]["items"]}
            for k in BASELINE_SOURCES if k in results}


def regressions(results: dict, base: dict, tol: float = TOLERANCE) -> list[str]:
    """Sources whose recall fell more than `tol` points below the baseline."""
    out = []
    for k, b in (base.get("sources") or {}).items():
        r = results.get(k)
        if r is not None and b.get("recall_pct") is not None and (r["recall_pct"] or 0) < b["recall_pct"] - tol:
            out.append(f"{k}: recall {r['recall_pct']}% < baseline {b['recall_pct']}% - {tol}")
    return out


# --- building the set (network) -----------------------------------------------------------------------------------------

TARGET_DOCS, MAX_PRESENTATIONS = 45, 10


def candidates(research: dict, store: dict, lx_keys: set[str]) -> list[dict]:
    """Documents with 2+ verified dated items (drivers and promises with quote, source, due and due_verified), one per stock,
    in build order: documents a langextract run read, then presentations, then the rest, more items first."""
    by: dict = defaultdict(list)
    for sym, th in research.items():
        for typ, key in (("driver", "drivers"), ("promise", "promises")):
            for it in th.get(key) or []:
                if it.get("quote") and it.get("source") and it.get("due") and it.get("due_verified"):
                    by[(sym, fname(it["source"]))].append((typ, it))
    skey = {fname(u): u for u in store}
    out = []
    for (sym, fn), raw in by.items():
        seen, items = set(), []
        for typ, it in sorted(raw, key=lambda x: x[0] != "driver"):  # a quote used by a driver and a promise counts once
            if norm(it["quote"]) in seen:
                continue
            seen.add(norm(it["quote"]))
            items.append((typ, it))
        if len(items) < 2:
            continue
        e = store.get(skey.get(fn, ""), {})
        kind = e.get("kind") or ("transcript" if "transcript" in fn else None)
        if kind not in ("transcript", "presentation"):
            continue
        url = skey.get(fn) or Counter(it["source"] for _, it in items).most_common(1)[0][0]
        said = Counter(str(it.get("date") or it.get("made_on") or "")[:10] for _, it in items if it.get("date") or it.get("made_on"))
        day = e.get("date") or (said.most_common(1)[0][0] if said else None)  # the store's date, else the date Claude gives
        out.append({"symbol": sym, "url": url, "kind": kind, "date": day, "items": items, "lx": fn in lx_keys,
                    "lite": "rows" in (e.get("lite") or {})})
    # ties in a fixed pseudo-random order (sha1 of the url), not alphabetical
    out.sort(key=lambda c: (not c["lx"], not c["lite"], c["kind"] != "presentation", -len(c["items"]),
                            hashlib.sha1(c["url"].encode()).hexdigest()))
    return out


def golden_item(typ: str, it: dict) -> dict:
    g = {"type": typ, "kind": it.get("kind"), "quote": it["quote"], "due": it["due"], "due_basis": it.get("due_basis"),
         "text": it.get("text") if typ == "driver" else it.get("promise"),
         "said_on": it.get("date") if typ == "driver" else it.get("made_on")}
    for k in ("value", "unit", "target", "id"):
        if it.get(k) is not None:
            g[k] = it[k]
    return g


def build() -> None:
    from narrativ import verify
    from narrativ.docread import source_text
    research = json.loads(RESEARCH.read_text())
    store = json.loads(STORE.read_text())
    lx_keys = set(lx_trial_rows(json.loads(LX_TRIAL.read_text()))) | set(per_stock_rows(json.loads(LX_TEST.read_text())))
    TEXTS.mkdir(parents=True, exist_ok=True)
    docs, used, n_pres, skipped = [], set(), 0, Counter()
    for c in candidates(research, store, lx_keys):
        if len(docs) >= TARGET_DOCS:
            break
        if c["symbol"] in used or (c["kind"] == "presentation" and n_pres >= MAX_PRESENTATIONS and not c["lx"]):
            continue
        base, extra = verify._fetch_text(c["url"]), source_text(c["url"])  # verify.fetch_text, in its two parts
        text = base + "\n" + extra if base and extra else base or extra
        if not text:
            skipped["no text"] += 1
            continue
        items = [golden_item(t, it) for t, it in c["items"] if quoted_in(it["quote"], text)]
        if len(items) < 2:
            skipped["fewer than 2 quotes found in the text"] += 1
            continue
        f = f"{hashlib.sha1(c['url'].encode()).hexdigest()}.txt.gz"
        (TEXTS / f).write_bytes(gzip.compress(text.encode(), mtime=0))
        docs.append({"url": c["url"], "symbol": c["symbol"], "kind": c["kind"], "date": c["date"],
                     "text": {"file": f, "sha256": hashlib.sha256(text.encode()).hexdigest(), "chars": len(text),
                              "via": "pypdf+docling" if base and extra else "docling" if extra else "pypdf"},
                     "items": items})
        used.add(c["symbol"])
        n_pres += c["kind"] == "presentation"
        print(f"[golden] {c['symbol']} {c['kind']}: {len(items)} items, {len(text)} chars")
    out = {"built": str(date.today()), "how": (
        "Documents (transcripts, presentations) on which Claude's research has 2+ drivers or promises that narrativ/verify.py "
        "passed with a quote, a source url and a due date the quote states (docs/data/research.json, due_verified). One document "
        "per stock; documents a langextract run read first, then documents the reader's Flash-Lite lane read: up to 10 "
        "presentations, then transcripts, most items first (ties in sha1(url) order). "
        "Each item's quote was re-checked with verify.quoted_in on the committed text. Built by scripts/eval_extraction.py --build."),
        "limits": (
        "Claude's items are a reference, not a complete list of the document's forward statements: recall is measured on them; a "
        "row that matches none is unscored unless clearly wrong (quote not in the document, a question mark, a due date before the "
        "document's date). Claude's runs see the reader's rows in the packs, so items the reader found are over-represented: on "
        "the 29 Nov 2026 set, Flash-Lite found 112 of 124 items (90%) on the 34 documents it read on or before the stock's last "
        "thesis update, 23 of 41 (56%) on the 10 it read after. Only due dates the quote states are in the set (verify.due_support), "
        "so items dated from context are not tested. Texts are pypdf / pdfplumber (+ docling) as the verifier reads them; a "
        "reader that read another text may have a verbatim quote that fails here."),
        "skipped": dict(skipped), "documents": docs}
    GOLDEN.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n")
    keep = {d["text"]["file"] for d in docs}
    for f in TEXTS.glob("*.txt.gz"):  # texts of documents no longer in the set
        if f.name not in keep:
            f.unlink()
    print(f"[golden] {len(docs)} documents, {sum(len(d['items']) for d in docs)} items -> {GOLDEN.relative_to(ROOT)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source", action="append", help="reader:lite, reader:flash, reader:best, lx_trial, lx_test, "
                    "reader_test:lite, reader_test:flash (default all)")
    ap.add_argument("--same-docs", action="store_true", help="score every source only on the golden documents all of them read")
    ap.add_argument("--rows", action="append", default=[], help="a JSON file of rows: {url: [rows]} or {url: {rows: [...]}}")
    ap.add_argument("--json", action="store_true", help="print the full results as JSON")
    ap.add_argument("--write-baseline", action="store_true", help="record reader recall in tests/golden/baseline.json")
    ap.add_argument("--build", action="store_true", help="rebuild tests/golden/forward_set.json (network)")
    a = ap.parse_args()
    if a.build:
        build()
        return
    golden = load_set()
    src = sources(a.source)
    for p in a.rows:
        src[Path(p).name] = generic_rows(json.loads(Path(p).read_text()))
    if a.same_docs:
        common = set.intersection(*(set(v) for v in src.values())) if src else set()
        src = {k: {d: r for d, r in v.items() if d in common} for k, v in src.items()}
    res = {k: score(golden, v, k) for k, v in src.items()}
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        print(f"golden set: {len(golden['documents'])} documents, {sum(len(d['items']) for d in golden['documents'])} items "
              f"(built {golden['built']})")
        for s in res.values():
            print(line(s))
            print("   by kind: " + ", ".join(f"{k} {v['found']}/{v['items']}" for k, v in s["by_kind"].items()))
    if a.write_baseline:
        BASELINE.write_text(json.dumps({"date": str(date.today()), "tolerance_points": TOLERANCE, "sources": baseline_of(res)},
                                       indent=1) + "\n")
        print(f"baseline written: {BASELINE.relative_to(ROOT)}")
    elif BASELINE.exists() and not a.same_docs:
        bad = regressions(res, json.loads(BASELINE.read_text()))
        if bad:
            print("REGRESSION: " + "; ".join(bad))
            sys.exit(1)


if __name__ == "__main__":
    main()
