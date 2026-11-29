"""langextract trial against the free reader (owner request 29 Nov 2026). Runs in Actions (.github/workflow-src/lx-trial.yml).

google/langextract (Apache-2.0, PyPI langextract; not in requirements.txt, the workflow installs it) reads N documents the
free reader's Flash-Lite lane has already read (data/reader/store.json; first the document forward.json shows for each
stock), with a Flash-Lite model, the reader's row kinds, and a prompt and few-shot examples modelled on reader.PROMPT. Each
extraction's quote is located in the text (char_interval) and checked with verify.quoted_in; rows are compared with the
reader's (narrativ/lxtrial_compare.py). Same text as the reader read (packs.doc_text: source cache, then the exchange).

Quota (narrativ/quota.py): every Gemini call goes through quota.Quota.take on a scratch copy of data/reader/usage.json, so
today's reader use counts but the reader's file is not written. The run stops starting calls at --max-calls, or when the
day's calls on the model reach its allowance (minus the story job's reserve) minus --reserve for the reader. A document is
started only if its estimated calls (chunks x passes) fit the calls left and --max-doc-calls. langextract's own retries are
off (max_retries=0): the first HTTP 429 stops the run, and what was read so far is written.
Output: data/reader/lx_trial.json and data/reader/lx_trial.md.

  python3 scripts/lx_trial.py [--docs 20] [--model gemini-3.5-flash-lite] [--passes 1] [--max-calls 100] [--buffer 20000]
  python3 scripts/lx_trial.py --dry-run --offline   # no Gemini: picks documents and estimates calls (needs langextract)
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from narrativ import lxtrial_compare as cmp  # noqa: E402
from narrativ import quota as q  # noqa: E402
from narrativ import reader  # noqa: E402
from narrativ.lxlane import PROMPT, examples  # noqa: E402  the production lane keeps the trial prompt and examples

OUT_JSON, OUT_MD = Path("data/reader/lx_trial.json"), Path("data/reader/lx_trial.md")


def is_429(e: BaseException) -> bool:
    s = str(e)
    return getattr(e, "code", None) == 429 or re.search(r"\b429\b", s) is not None or "RESOURCE_EXHAUSTED" in s


class Stop(Exception):
    """The run's call budget or the day's allowance is used: no more calls."""


class Meter:
    """Stands in for google-genai's client.models: every generate_content call is capped, paced and counted (quota.Quota),
    with its tokens (usage_metadata). The first 429 sets `stopped` and no later call is made."""

    def __init__(self, inner, model: str, quota: q.Quota, budget: int, cap: int | None):
        self.inner, self.model, self.quota, self.budget, self.cap = inner, model, quota, budget, cap
        self.lock = threading.Lock()
        self.calls = self.ok = self.refused = self.errors = 0
        self.prompt_tokens = self.output_tokens = self.total_tokens = 0
        self.stopped: str | None = None

    def attach(self, lm) -> None:
        """Route the langextract Gemini model's calls through this meter (genai.Client.models is a read-only property)."""
        client, meter = lm._client, self

        class Client:
            models = meter

            def __getattr__(self, name):
                return getattr(client, name)
        lm._client = Client()

    def left(self) -> int:
        return max(0, self.budget - self.calls)

    def generate_content(self, *, model, contents, config=None, **kw):
        with self.lock:
            if self.stopped:
                raise Stop(self.stopped)
            if self.calls >= self.budget:
                self.stopped = f"call cap ({self.budget})"
                raise Stop(self.stopped)
        if not self.quota.take(self.model, q.tokens(len(str(contents)), 2000), None, self.cap):
            with self.lock:
                self.stopped = "daily allowance minus the reader's reserve is used"
            raise Stop(self.stopped)
        with self.lock:
            self.calls += 1
        try:
            r = self.inner.generate_content(model=model, contents=contents, config=config, **kw)
        except Exception as e:
            with self.lock:
                if is_429(e):
                    self.refused += 1
                    self.stopped = "HTTP 429"
                else:
                    self.errors += 1
            if is_429(e):
                self.quota.refused(self.model)
            raise
        self.quota.ok(self.model)
        u = getattr(r, "usage_metadata", None)
        with self.lock:
            self.ok += 1
            self.prompt_tokens += getattr(u, "prompt_token_count", None) or 0
            self.output_tokens += getattr(u, "candidates_token_count", None) or 0
            self.total_tokens += getattr(u, "total_token_count", None) or 0
        return r

    def report(self) -> dict:
        return {"calls": self.calls, "ok": self.ok, "refused": self.refused, "errors": self.errors,
                "prompt_tokens": self.prompt_tokens, "output_tokens": self.output_tokens, "total_tokens": self.total_tokens,
                "stopped": self.stopped}


def chunks(text: str, buffer: int) -> int:
    from langextract import chunking
    from langextract.core import tokenizer
    return sum(1 for _ in chunking.ChunkIterator(text=text, max_char_buffer=buffer, tokenizer_impl=tokenizer.RegexTokenizer()))


def doc_text(url: str, kind: str, offline: bool, box: list) -> str | None:
    """The text the reader read (packs.doc_text); offline: only what is on disk (text cache, docling), no download."""
    from narrativ import packs
    if offline:
        from narrativ.docread import text_for
        t = packs.cached_text(url)
        t = packs._prefer_docling(url, t, None)[0] if t else text_for(url)
    else:
        if box[0] is None:
            from narrativ.filings import NSESession
            box[0] = NSESession()
        t = packs.doc_text(url, box[0], kind)[0]
    return t[:reader.MAX_DOC_CHARS] if t and len(t.strip()) >= 500 else None


def make_model(model: str, key: str, workers: int):
    import langextract as lx
    cfg = lx.factory.ModelConfig(model_id=model, provider_kwargs={
        "api_key": key, "max_workers": workers, "temperature": 0.0, "max_retries": 0})
    return lx.factory.create_model(config=cfg, examples=examples(), use_schema_constraints=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--docs", type=int, default=20)
    ap.add_argument("--model", default=reader.LITE)
    ap.add_argument("--passes", type=int, default=1)
    ap.add_argument("--max-calls", type=int, default=100)
    ap.add_argument("--buffer", type=int, default=20_000, help="langextract max_char_buffer (characters a chunk)")
    ap.add_argument("--workers", type=int, default=1)
    ap.add_argument("--max-doc-calls", type=int, default=8, help="skip a document estimated to need more calls")
    ap.add_argument("--reserve", type=int, default=150, help="calls of today's allowance left for the reader")
    ap.add_argument("--kind", default="any", choices=["any", "transcript", "presentation"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    if not re.fullmatch(r"[a-zA-Z0-9._-]+", a.model) or a.passes < 1 or a.buffer < 1000 or a.workers < 1:
        print("bad arguments")
        return 2
    import langextract as lx
    from importlib.metadata import version
    store = json.loads(reader.STORE.read_text()) if reader.STORE.exists() else {}
    fw = json.loads(reader.FORWARD.read_text()) if reader.FORWARD.exists() else {}
    picked = cmp.pick(store, fw, a.docs, a.kind)
    print(f"[lx] {len(picked)} documents picked of {len(store)} in the reader's store")

    key = os.environ.get("GEMINI_API_KEY", "")
    model = a.model
    if not a.dry_run:
        if not key:
            print("[lx] GEMINI_API_KEY is not set")
            return 1
        try:
            have = reader.models(key)
        except Exception as e:  # noqa: BLE001
            print(f"[lx] model list failed ({type(e).__name__}); using {model} as given")
            have = [model]
        if model not in have:
            alt = q.resolve(reader.LITE_LANE, have)
            print(f"[lx] {model} not available to this key; " + (f"using {alt[0]}" if alt else "no Flash-Lite model"))
            if not alt:
                return 1
            model = alt[0]
    # quota: today's use from the reader's file, counted on a scratch copy (the reader's file is not written)
    tmp = Path(tempfile.mkdtemp()) / "usage.json"
    if q.USAGE.exists():
        shutil.copy(q.USAGE, tmp)
    quota = q.Quota(tmp)
    day_cap = q.reader_cap(model) if q.reader_cap(model) is not None else q.limits(model)[2]
    cap = max(0, day_cap - a.reserve)
    budget = min(a.max_calls, max(0, cap - quota.used(model)))
    print(f"[lx] {model}: used today {quota.used(model)}, day cap {day_cap}, reserve {a.reserve} -> budget {budget} calls")

    meter, lm = None, None
    if not a.dry_run:
        lm = make_model(model, key, a.workers)
        meter = Meter(lm._client.models, model, quota, budget, cap)
        meter.attach(lm)
    t_run, box, docs, planned = time.time(), [None], {}, 0
    for url, e in picked:
        rec = docs[url] = {"s": e.get("s"), "kind": e.get("kind"), "date": e.get("date"),
                           "reader_model": e["lite"].get("model"), "reader_read": e["lite"].get("at")}
        text = doc_text(url, e.get("kind"), a.offline, box)
        if not text:
            rec["skip"] = "no text"
            continue
        n_chunks = chunks(text, a.buffer)
        rec.update({"chars": len(text), "chunks": n_chunks, "est_calls": n_chunks * a.passes})
        left = budget - planned if a.dry_run else meter.left()
        if rec["est_calls"] > min(left, a.max_doc_calls):
            rec["skip"] = f"over budget ({rec['est_calls']} calls; {left} left, {a.max_doc_calls} a document)"
            continue
        if a.dry_run:
            planned += rec["est_calls"]
            print(f"[lx] {rec['s']} {rec['kind']}: {len(text)} chars, {n_chunks} chunks")
            continue
        t0, c0 = time.time(), meter.calls
        try:
            res = lx.extract(text_or_documents=text, prompt_description=PROMPT, examples=examples(), model=lm,
                             extraction_passes=a.passes, max_workers=a.workers, batch_length=max(10, a.workers),
                             max_char_buffer=a.buffer, use_schema_constraints=False, show_progress=False)
        except Exception as ex:  # noqa: BLE001  quota stop, 429 or model error: recorded, the run goes on unless stopped
            rec.update({"calls": meter.calls - c0, "secs": round(time.time() - t0, 1),
                        "error": f"{type(ex).__name__}: {str(ex)[:200]}"})
            print(f"[lx] {rec['s']}: {rec['error']}")
            if meter.stopped:
                break
            continue
        lx_rows = [cmp.to_row(x) for x in res.extractions or []]
        base = [dict(r) for r in e["lite"]["rows"]]
        rec.update({"calls": meter.calls - c0, "secs": round(time.time() - t0, 1),
                    "counts": cmp.score_doc(lx_rows, base, text, e.get("date")), "lx_rows": lx_rows,
                    "reader_rows": [{k: r.get(k) for k in ("kind", "quote", "due", "found_by_lx", "due_ok")} for r in base]})
        c = rec["counts"]
        print(f"[lx] {rec['s']} {rec['kind']}: {rec['calls']} calls, {rec['secs']}s, lx {c['lx_rows']} rows "
              f"({c['lx_exact']} exact, {c['lx_quoted']} quoted), reader {c['reader_rows']}, both {c['both_reader']}")
    if a.dry_run:
        n = sum(1 for d in docs.values() if "est_calls" in d and "skip" not in d)
        print(f"[lx] dry run: {n} documents, {planned} calls estimated at {a.passes} pass(es), buffer {a.buffer}")
        return 0
    out = {"date": str(datetime.now(reader.IST).date()), "wall_secs": round(time.time() - t_run, 1),
           "settings": {"model": model, "langextract": version("langextract"), "docs": a.docs, "passes": a.passes,
                        "max_char_buffer": a.buffer, "max_workers": a.workers, "max_calls": a.max_calls,
                        "max_doc_calls": a.max_doc_calls, "reserve": a.reserve, "budget": budget, "kind": a.kind},
           "gemini": meter.report(), "summary": cmp.summarize(docs), "docs": docs}
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    OUT_MD.write_text(cmp.markdown(out))
    print("[lx] " + json.dumps({**out["summary"], **out["gemini"], "wall_secs": out["wall_secs"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
