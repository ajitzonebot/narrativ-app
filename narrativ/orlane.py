"""Lane F: a second, independent reader on OpenRouter's free tier (owner, 30 Nov 2026: "50 calls should be enough. lets add
it, if in future if have many queue ill buy 10 dollar").

Model: OR_MODEL, NVIDIA Nemotron 3 Ultra 550B (free). Reader test of 30 Nov 2026 (data/reader_test, 15 transcripts Claude
reviewed): found 80% of Claude's items (Gemini Flash 74% on 4, Flash-Lite 51% on 56), 90% of its quotes verbatim, about 4
minutes a document. Its rows pass the reader's own checks (reader.clean: verbatim quote, numbers), are stored apart (store
`or`), are tagged source "openrouter" and are shown after the Gemini lanes' rows when they are not the same statement
(reader.extras); a row two lanes found is marked agree=True (reader.label_agreement).

Which documents: the stocks Claude reviews next and the top-ranked stocks Claude has not reviewed (the Flash lane's list,
reader._plan), latest transcript first, each once. Budget: OpenRouter's free calls are 50 a day per account (UTC day; 1,000
after a one-time 10-credit purchase); the lane reads only while the key's own count (`free_model_daily_requests.remaining`)
is above OR_RESERVE, kept for reader tests, and at most OR_DOCS_PER_DAY documents a run. Three failed documents in a row,
or a second 429, stop the lane. Without OPENROUTER_API_KEY, or when the model is no longer free, the lane is skipped.
"""
import json
import time
from collections import Counter
from datetime import datetime

from narrativ import openrouter, packs

OR_MODEL = "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free"
OR_DOCS_PER_DAY = 40
OR_RESERVE = 8      # free calls a day left for reader tests (a document is 1 call, 2-3 when a response format is refused)
OR_TRIES = 3        # failures after which the lane stops trying a document


def todo(flash_list: list[dict], store: dict) -> list[dict]:
    """The Flash lane's documents (already in reading order) the lane has not read and has not failed OR_TRIES times."""
    out = []
    for d in flash_list:
        e = (store.get(d["url"]) or {}).get("or") or {}
        if "rows" not in e and (e.get("fails") or 0) < OR_TRIES:
            out.append(d)
    return out


def run(docs: list[dict], store: dict, lock, stop_at: float, ns_box: list, log: Counter) -> None:
    from narrativ import reader as R
    key = openrouter.key()
    if not key:
        print("[reader] or lane: no OPENROUTER_API_KEY; skipped")
        return
    mid = OR_MODEL.removeprefix(openrouter.PREFIX)
    try:
        free = {m["id"]: m for m in openrouter.free_models(key)}
    except Exception as e:  # noqa: BLE001
        print(f"[reader] or lane: model list failed ({type(e).__name__}); skipped")
        return
    if mid not in free:
        print(f"[reader] or lane: {mid} is no longer a free model; skipped")
        log["or_skipped_not_free"] += 1
        return
    ctx = free[mid].get("context")
    fails_row = 0
    for d in docs:
        if log["or_read"] >= OR_DOCS_PER_DAY or time.time() > stop_at:
            break
        left = openrouter.free_left(key)
        if left is not None and left <= OR_RESERVE:
            print(f"[reader] or lane: {left} free calls left today; stopping")
            log["or_stop_quota"] += 1
            break
        with lock:
            if ns_box[0] is None:
                from narrativ.filings import NSESession
                ns_box[0] = NSESession()
            text, _pages, _src = packs.doc_text(d["url"], ns_box[0], d.get("kind"))
            e = store.setdefault(d["url"], {"s": d["s"], "kind": d["kind"], "date": d["date"]})
            if not text or len(text.strip()) < 500:
                e["or"] = {"model": OR_MODEL, "fails": OR_TRIES, "error": "no text layer or not reachable"}
                continue
        t0 = time.time()
        raw, meta = openrouter.read(key, OR_MODEL, R.PROMPT, text[:R.MAX_DOC_CHARS], R.SCHEMA, ctx)
        if meta.get("error"):
            with lock:
                prev = e.get("or") or {}
                e["or"] = {"model": OR_MODEL, "fails": (prev.get("fails") or 0) + 1, "error": str(meta["error"])[:200]}
            log["or_errors"] += 1
            print(f"[reader] or {d['s']}: {meta['error']}")
            fails_row += 1
            if meta.get("refused") or fails_row >= 3:
                print("[reader] or lane: stopping (refused twice, or 3 failures in a row)")
                break
            time.sleep(openrouter.PACE)
            continue
        fails_row = 0
        rows, drop = R.clean(raw, text)
        for r in rows:
            r["source"] = "openrouter"
        with lock:
            e["or"] = {"model": OR_MODEL, "at": str(datetime.now(R.IST).date()), "secs": round(time.time() - t0, 1),
                       "rows": rows, "dropped": drop, "finish": meta.get("finish"), "cut": meta.get("cut")}
            R.STORE.write_text(json.dumps(store, ensure_ascii=False, indent=0))
        log["or_read"] += 1
        log["or_rows"] += len(rows)
        log["or_dropped"] += sum(v for k, v in drop.items() if not k.startswith("flagged"))
        print(f"[reader] or {d['s']} {d['kind']}: {len(rows)} kept, {drop or 'none dropped'}, {time.time() - t0:.0f}s")
        time.sleep(openrouter.PACE)
