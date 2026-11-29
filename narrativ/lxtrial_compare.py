"""Comparison logic for the langextract trial (scripts/lx_trial.py, owner request 29 Nov 2026). No network, no langextract.

langextract rows are compared with the free reader's rows on the same document (narrativ/reader.py, Flash-Lite lane):
  - same statement = reader.matches (one quote inside the other, or most words shared and every number present);
  - only langextract rows whose quote passes verify.quoted_in are matched, as reader.clean keeps only those;
  - char_interval: located (not None), exact (alignment_status match_exact), span_verbatim (the text at the interval equals
    the quote, whitespace aside);
  - due: a YYYY-MM-DD due that verify.due_support finds stated in the quote (read against the document date).
"""
import re

from narrativ.reader import DUE, KINDS, matches
from narrativ.verify import due_support, quoted_in

NONE = {"", "none", "null", "n/a", "na"}


def _ws(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _attr(a: dict, k: str) -> str | None:
    v = a.get(k)
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    return None if v is None or str(v).strip().lower() in NONE else str(v).strip()


def to_row(x) -> dict:
    """One langextract Extraction (or any object with its fields) -> a row in the reader's shape, plus span and alignment."""
    a = getattr(x, "attributes", None) or {}
    ci = getattr(x, "char_interval", None)
    span = [ci.start_pos, ci.end_pos] if ci is not None and ci.start_pos is not None and ci.end_pos is not None else None
    st = getattr(x, "alignment_status", None)
    kind = str(getattr(x, "extraction_class", "") or "").strip().lower()
    return {"kind": kind if kind in KINDS else "other", "quote": str(getattr(x, "extraction_text", "") or ""),
            "text": _attr(a, "summary"), "value": _attr(a, "value"), "unit": _attr(a, "unit"), "due": _attr(a, "due"),
            "speaker": _attr(a, "speaker"), "conditions": _attr(a, "conditions"), "span": span,
            "alignment": getattr(st, "value", st)}


def _due_ok(r: dict, said_on: str | None) -> bool | None:
    """None: no due; True: a well-formed due the quote states; False otherwise."""
    d = r.get("due")
    if not d:
        return None
    return bool(DUE.match(str(d))) and due_support(str(d), str(r.get("quote") or ""), said_on) is not None


def score_doc(lx: list[dict], reader_rows: list[dict], text: str, said_on: str | None = None) -> dict:
    """Flags each langextract row (located, exact, span_verbatim, quoted, in_reader, due_ok) and each reader row (found_by_lx,
    due_ok) in place, and returns the document's counts."""
    for r in lx:
        s = r.get("span")
        r["located"] = s is not None
        r["exact"] = r.get("alignment") == "match_exact"
        r["span_verbatim"] = bool(s) and _ws(text[s[0]:s[1]]) == _ws(r["quote"])
        r["quoted"] = bool(r["quote"]) and quoted_in(r["quote"], text)
        r["due_ok"] = _due_ok(r, said_on)
    kept = [r for r in lx if r["quoted"]]
    for r in kept:
        r["in_reader"] = any(matches(r, o) for o in reader_rows)
    for r in reader_rows:
        r["found_by_lx"] = any(matches(r, o) for o in kept)
        r["due_ok"] = _due_ok(r, said_on)
    n = lambda rows, k: sum(1 for r in rows if r.get(k))  # noqa: E731
    return {"reader_rows": len(reader_rows), "lx_rows": len(lx), "lx_located": n(lx, "located"), "lx_exact": n(lx, "exact"),
            "lx_span_verbatim": n(lx, "span_verbatim"), "lx_quoted": len(kept),
            "both_reader": n(reader_rows, "found_by_lx"), "reader_only": len(reader_rows) - n(reader_rows, "found_by_lx"),
            "both_lx": n(kept, "in_reader"), "lx_only": len(kept) - n(kept, "in_reader"),
            "lx_dated": sum(1 for r in lx if r["due_ok"] is not None), "lx_due_ok": n(lx, "due_ok"),
            "reader_dated": sum(1 for r in reader_rows if r["due_ok"] is not None), "reader_due_ok": n(reader_rows, "due_ok")}


def pct(a: int, b: int) -> float | None:
    return round(100 * a / b, 1) if b else None


def summarize(docs: dict) -> dict:
    """Totals over the documents langextract read (those with counts), with the shares the trial reports."""
    read = [d["counts"] for d in docs.values() if d.get("counts")]
    t = {k: sum(c[k] for c in read) for k in (read[0] if read else {})}
    g = t.get
    return {"docs_read": len(read), "docs_skipped": sum(1 for d in docs.values() if not d.get("counts")), **t,
            "lx_exact_pct": pct(g("lx_exact", 0), g("lx_rows", 0)), "lx_located_pct": pct(g("lx_located", 0), g("lx_rows", 0)),
            "lx_span_verbatim_pct": pct(g("lx_span_verbatim", 0), g("lx_rows", 0)),
            "lx_quoted_pct": pct(g("lx_quoted", 0), g("lx_rows", 0)),
            "reader_found_by_lx_pct": pct(g("both_reader", 0), g("reader_rows", 0)),
            "lx_in_reader_pct": pct(g("both_lx", 0), g("lx_quoted", 0)),
            "lx_due_ok_pct": pct(g("lx_due_ok", 0), g("lx_dated", 0)),
            "reader_due_ok_pct": pct(g("reader_due_ok", 0), g("reader_dated", 0))}


def pick(store: dict, forward: dict, n: int, kind: str = "any") -> list[tuple[str, dict]]:
    """Up to n documents the reader's Flash-Lite lane read with at least one row, one per stock: first the documents
    forward.json shows, then the newest; ties by URL. The baseline is always the Flash-Lite rows (store `lite`), also where
    forward.json shows Flash's rows for that document."""
    shown = {v.get("url") for v in (forward.get("stocks") or {}).values()}
    c = [(u, e) for u, e in store.items() if (e.get("lite") or {}).get("rows")
         and e.get("kind") in ("transcript", "presentation") and kind in ("any", e.get("kind"))]
    c.sort(key=lambda ue: ue[0])
    c.sort(key=lambda ue: str(ue[1].get("date") or ""), reverse=True)
    c.sort(key=lambda ue: ue[0] not in shown)  # stable sorts: shown first, then newest, then URL
    out, seen = [], set()
    for u, e in c:
        if e.get("s") in seen:
            continue
        seen.add(e.get("s"))
        out.append((u, e))
        if len(out) >= n:
            break
    return out


def markdown(res: dict) -> str:
    s, g, st = res["summary"], res["gemini"], res["settings"]
    P = {k: "n/a" if v is None else f"{v}%" for k, v in s.items() if k.endswith("_pct")}
    lines = [f"# langextract trial {res['date']}", "",
             f"Model {st['model']}, langextract {st['langextract']}, extraction_passes {st['passes']}, max_char_buffer "
             f"{st['max_char_buffer']}, max_workers {st['max_workers']}. Baseline: the free reader's Flash-Lite rows on the same "
             "documents (data/reader/store.json).", "",
             f"- Documents read: {s['docs_read']} (skipped or stopped: {s['docs_skipped']})",
             f"- Gemini calls: {g['calls']} ({g['refused']} refused with 429, {g['errors']} other errors); tokens in "
             f"{g['prompt_tokens']}, out {g['output_tokens']}, total {g['total_tokens']}; wall time {res['wall_secs']} s"
             + (f"; stopped: {g['stopped']}" if g.get("stopped") else "")]
    if s["docs_read"]:
        lines += [
            f"- langextract rows: {s['lx_rows']}; exact char_interval {P['lx_exact_pct']}, located {P['lx_located_pct']}, "
            f"text at the interval equals the quote {P['lx_span_verbatim_pct']}; quote passes verify.quoted_in {P['lx_quoted_pct']}",
            f"- Reader rows: {s['reader_rows']}; found by both {s['both_reader']} ({P['reader_found_by_lx_pct']} of the reader's), "
            f"reader only {s['reader_only']}",
            f"- langextract rows with a verified quote: {s['lx_quoted']}; also in the reader's {s['both_lx']} "
            f"({P['lx_in_reader_pct']}), langextract only {s['lx_only']}",
            f"- Due dates stated in the quote (verify.due_support): langextract {s['lx_due_ok']} of {s['lx_dated']} "
            f"({P['lx_due_ok_pct']}), reader {s['reader_due_ok']} of {s['reader_dated']} ({P['reader_due_ok_pct']})"]
    lines += ["", "| Stock | Kind | Calls | Secs | Reader rows | LX rows | Exact | Quoted | Both | Reader only | LX only |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for d in res["docs"].values():
        c = d.get("counts") or {}
        lines.append(f"| {d['s']} | {d['kind']} | {d.get('calls', 0)} | {d.get('secs', '')} | {c.get('reader_rows', '')} | "
                     f"{c.get('lx_rows', d.get('error', d.get('skip', '')))} | {c.get('lx_exact', '')} | {c.get('lx_quoted', '')} | "
                     f"{c.get('both_reader', '')} | {c.get('reader_only', '')} | {c.get('lx_only', '')} |")
    return "\n".join(lines) + "\n"
