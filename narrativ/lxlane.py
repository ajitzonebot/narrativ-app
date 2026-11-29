"""Lane E of the free reader (narrativ/reader.py): google/langextract on earnings-call transcripts (owner request 29 Nov 2026).

Why transcripts only: the trial of 29 Nov 2026 (scripts/lx_trial.py, data/reader/lx_trial.md; gemini-3.5-flash-lite, 1 pass,
20,000-character chunks, 39 calls on 19 documents) found many extra verified forward statements in call transcripts (AVG,
DEEDEV, ZFCVINDIA, OMINFRAL, BCSSL) and none or few in presentations (0 rows on 4 of them).

What it does: after lane A (Flash-Lite, the same model) has finished, langextract reads the transcripts the reader's lanes
have already read (docs.json order: Claude's queue, then readiness), up to reader.LX_CALLS_PER_DAY Gemini calls a day. Each
extraction becomes a row in the reader's shape and is kept only if it passes the reader's checks plus two more:
  - quote verbatim in the document (verify.quoted_in, through reader.clean, which also flags numbers in `text` not in the quote);
  - value and unit stated in the quote (verify.value_check; every number of a range such as "18 to 20" must be in the quote);
  - due date stated in the quote (verify.due_support, Indian fiscal periods); an unsupported due is replaced by the one period
    the quote names (verify.infer_due) or removed (`due_unsupported` keeps the model's date), never kept as a date;
  - not boilerplate (boilerplate() below): generic macro or risk language with no company-specific number, date or item, an
    analyst's question, or a fragment too short to stand on its own.
Kept rows are stored apart from the reader's (store.json, entry `lx`), tagged source "langextract" and the model; the reader's
rows are never changed. Readers of the store (reader.forward, packs.attach_reader, dbsync) add the langextract rows that are
not the same statement as a reader row (reader.lx_extra, reader.matches) after the reader's rows.

Calls (narrativ/quota.py): every Gemini call goes through Quota.take on the reader's own usage file and is also counted under
`lx` for the model and day. The lane stops at LX_CALLS_PER_DAY lane calls a day, or when the model's day count reaches its
allowance (minus the story job's reserve, quota.reader_cap) minus LX_RESERVE calls kept for the reader (the trial's rule). A
document is started only if its chunks fit the calls left and LX_MAX_DOC_CALLS. langextract's own retries are off: a 5xx is
retried once for that chunk after LX_RETRY_WAIT seconds (the trial lost NOCIL to one 503), the first 429 stops the lane. Any
failure stays inside the lane (reader._stage); without langextract installed the lane is skipped with one line.
"""
import importlib
import json
import math
import re
import threading
import time
from datetime import datetime

from narrativ import packs
from narrativ import reader as R
from narrativ.lxtrial_compare import to_row
from narrativ.quota import Quota, limits, reader_cap, tokens
from narrativ.verify import due_support, infer_due, nums, value_check

PROMPT = """You read one filed document of an Indian listed company (an earnings call transcript or an investor presentation).
Extract every forward-looking statement by management that could move future earnings: revenue or profit guidance, order wins
and order book, capacity additions and commissioning dates, capex plans, margin outlook, new products or markets, demand
commentary, and risks management names.

Rules:
- extraction class: one of guidance, order, capacity, capex, margin, product, demand, risk, other.
- extraction text: the sentence(s) exactly as written in the document, character for character, 1 to 3 sentences. Never
  paraphrase, fix grammar or join text from different places. Extractions must not overlap.
- summary: one plain sentence saying what was said. Numbers in summary must appear in the extraction text.
- value / unit: the main number and its unit as stated (e.g. 1000, Rs crore; 20, %); none if there is none.
- due: the date or period it refers to, as YYYY-MM-DD (end of that period, e.g. FY27 -> 2027-03-31, Q3 FY27 -> 2026-12-31);
  none if there is none.
- speaker: the management speaker's name when the document gives it; none otherwise.
- conditions: any qualifier or condition stated ("only if", "subject to approval", "we have withdrawn that guidance"); none
  if there is none.
- Only management statements, not analysts' questions or assumptions, and not past results. Facts only; if nothing
  qualifies, extract nothing.
"""

EX1 = ("Moderator: The next question is from Priya Shah of Axis Capital.\n"
       "Priya Shah: What is the timeline for the new plant, and will margins hold?\n"
       "Rajesh Menon: Our new plant in Gujarat with 12,000 tonnes capacity will be commissioned by Q3 FY27. We are guiding for "
       "revenue growth of about 18% to 20% in FY27, subject to raw material prices staying stable. Our order book stands at "
       "Rs. 2,450 crore, which is 2.1 times last year's revenue. Higher freight costs on the Red Sea route could weigh on export "
       "margins.")
EX2 = ("Outlook\n"
       "Q2 FY27 revenue grew 12% YoY to Rs 1,204 crore.\n"
       "Capex of Rs 600 crore planned for FY27, funded through internal accruals.\n"
       "EBITDA margin expected at 14-15% in H2 FY27, once the Pune line is fully ramped up.")


def examples():
    import langextract as lx
    E = lx.data.Extraction

    def e(kind, text, summary, value="none", unit="none", due="none", speaker="none", conditions="none"):
        return E(extraction_class=kind, extraction_text=text, attributes={
            "summary": summary, "value": value, "unit": unit, "due": due, "speaker": speaker, "conditions": conditions})
    return [
        lx.data.ExampleData(text=EX1, extractions=[
            e("capacity", "Our new plant in Gujarat with 12,000 tonnes capacity will be commissioned by Q3 FY27.",
              "A 12,000 tonne plant in Gujarat is due to be commissioned by Q3 FY27.", "12000", "tonnes", "2026-12-31",
              "Rajesh Menon"),
            e("guidance", "We are guiding for revenue growth of about 18% to 20% in FY27, subject to raw material prices staying stable.",
              "Revenue growth is guided at about 18% to 20% for FY27.", "18 to 20", "%", "2027-03-31", "Rajesh Menon",
              "subject to raw material prices staying stable"),
            e("order", "Our order book stands at Rs. 2,450 crore, which is 2.1 times last year's revenue.",
              "The order book is Rs. 2,450 crore, 2.1 times last year's revenue.", "2450", "Rs crore", "none", "Rajesh Menon"),
            e("risk", "Higher freight costs on the Red Sea route could weigh on export margins.",
              "Higher Red Sea freight costs could weigh on export margins.", speaker="Rajesh Menon"),
        ]),
        lx.data.ExampleData(text=EX2, extractions=[
            e("capex", "Capex of Rs 600 crore planned for FY27, funded through internal accruals.",
              "Capex of Rs 600 crore is planned for FY27 from internal accruals.", "600", "Rs crore", "2027-03-31"),
            e("margin", "EBITDA margin expected at 14-15% in H2 FY27, once the Pune line is fully ramped up.",
              "EBITDA margin is expected at 14-15% in H2 FY27.", "14-15", "%", "2027-03-31",
              conditions="once the Pune line is fully ramped up"),
        ]),
    ]


# ---------------------------------------------------------------- boilerplate filter
# Tuned on the trial's 40 langextract-only verified rows (data/reader/lx_trial.json, hand-labelled 29 Nov 2026; tests/
# test_lx_lane.py keeps them as fixtures). Dropped there: ZFCVINDIA's macro lines ("Ongoing geopolitical tensions, shift in
# global trade policy and tariffs ...", "Inflation, energy prices, and evolving interest rate environment remain key
# near-term watch points.", "... we expect demand to remain healthy ... across Europe."), an analyst's question (DEEDEV
# "can you give us a broad split ...?") and two fragments ("Maybe even more.", "Double digit, upper teens.").
_PERIOD = re.compile(r"\b(?:fy|q[1-4]|h[12]|quarter|financial year|fiscal|next year|coming year|this year|current year|"
                     r"first half|second half|rest of the year|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|june?|"
                     r"july?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b", re.I)  # "May" has a year
# a company-specific item: what the company makes, sells, builds, wins or plans
_ITEM = re.compile(r"\b(?:plants?|capacit(?:y|ies)|orders?|order book|contracts?|customers?|clients?|products?|projects?|"
                   r"facilit(?:y|ies)|lines?|segments?|divisions?|subsidiar(?:y|ies)|exports?|launch\w*|commission\w*|"
                   r"start of production|sop|capex|guidance|guiding|targets?|tenders?|bids?|pipeline|brands?|dealers?|"
                   r"acquisitions?|approvals?|stores?|branch(?:es)?|margins?|revenues?|ebitda|volumes?|market share|"
                   r"utili[sz]ation|expansion|debt|pricing|price hikes?|price increases?|raw materials?|business(?:es)?|"
                   r"operations|loans?|aum|npas?|slippages?|credit costs?|disbursements?|deposits?)\b", re.I)
# generic macro, risk or demand language
_MACRO = re.compile(r"geopolit|inflation|interest rate|commodit|energy price|crude|oil price|currenc|forex|exchange rate|"
                    r"tariff|trade polic|supply chain|uncertaint|volatil|macro|recession|slowdown|monsoon|global econom|"
                    r"headwind|\bwar\b|conflict|election|watch points?|factors to watch|demand fundamentals|"
                    r"sustained demand|remains? (?:healthy|resilient|robust|strong|stable|positive|buoyant)", re.I)
# a capitalised word inside a sentence names something (a product, a plant's town, a customer), unless it is one of these
# places, bodies or macro terms
_PLACES = set("""i india indian indians us u.s u.s. usa america american americas uk europe european eu china chinese asia asian
west east middle north south africa african japan gulf red sea strait hormuz russia russian ukraine israel iran government
rbi gst gdp cpi wpi fed lng opec usd inr covid covid-19 sir madam management moderator""".split())
_QWORD = re.compile(r"(?i)(?:what|how|when|why|where|which|who|whom|can|could|would|will|is|are|was|were|do|does|did|should|"
                    r"shall|any|has|have)\b")


def _names(quote: str) -> bool:
    for s in re.split(r"(?<=[.?!:;])\s+", quote):
        for raw in s.split()[1:]:
            w = raw.strip("()[]\"',.;:!?")
            if w[:1].isupper() and w.lower() not in _PLACES:
                return True
    return False


def specific(quote: str) -> bool:
    """The quote names something only this company can be held to: a number, a period or date, a business item, or a name
    (a capitalised word inside a sentence that is not a place, a public body or a macro term)."""
    return bool(re.search(r"\d", quote) or _PERIOD.search(quote) or _ITEM.search(quote) or _names(quote))


_TAG = re.compile(r"[,\s]+(?:right|okay|ok|you know|no|na|isn't it|sir)\s*\?$", re.I)
_SENT = re.compile(r"(?<!\b[A-Z][a-z]\.)(?<=[.?!])\s+")  # sentence ends, not after "Mr." / "Rs."


def question(quote: str) -> bool:
    """An analyst's question (or a request to confirm): the quote is one question, or ends with one that opens with a
    question word ("Is that correct, Mr. Gupta?"). A statement ending with a tag ("..., right?") is not a question."""
    s = _SENT.split(_TAG.sub(".", quote.strip()))  # "..., right?" is how many managements end a statement
    return s[-1].endswith("?") and (len(s) == 1 or bool(_QWORD.match(s[-1])) or "can you" in s[-1].lower())


def boilerplate(row: dict) -> str | None:
    """Why a langextract row is not a company-specific forward statement, or None to keep it."""
    q = str(row.get("quote") or "").strip()
    if question(q):
        return "analyst question"
    if len(q.split()) < 5 and not re.search(r"\d", q):
        return "fragment"
    if not specific(q):
        if row.get("kind") == "risk":
            return "risk without a company-specific item"
        if _MACRO.search(q):
            return "generic macro language"
    return None


# ---------------------------------------------------------------- the reader's checks on one langextract row
def _value(v) -> float | None:
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def accept(raw: list[dict], text: str, said_on: str | None, model: str) -> tuple[list[dict], dict]:
    """langextract rows (lxtrial_compare.to_row) -> rows kept (reader shape, tagged source/model) and counts dropped by
    reason. Keys starting with "flagged" are kept rows with a note, as in reader.clean."""
    kept: list[dict] = []
    drop: dict[str, int] = {}

    def no(reason: str) -> None:
        drop[reason] = drop.get(reason, 0) + 1
    for x in raw:
        vs = str(x.get("value") or "")
        r = {k: x.get(k) for k in ("kind", "text", "unit", "due", "speaker", "conditions", "quote")}
        r["value"] = _value(vs)
        rows, d = R.clean([r], text)
        for k, n in d.items():
            drop[k] = drop.get(k, 0) + n
        if not rows:
            continue
        r = rows[0]
        if vs and not nums(vs) <= nums(r["quote"]):
            no("value not in quote")
            continue
        bad = value_check(r["value"], r["unit"], r["quote"], text)
        if bad:
            no("unit: value not stated with this unit")
            continue
        if r.get("due") and due_support(r["due"], r["quote"], said_on) is None:
            inf = infer_due(r["quote"], said_on)
            r["due_unsupported"] = r["due"]
            r["due"] = inf[0] if inf else None
            no("flagged: due not stated in quote")
        why = boilerplate(r)
        if why:
            no(why)
            continue
        if any(R.matches(r, k) for k in kept):
            no("same statement twice")
            continue
        r["source"], r["model"] = "langextract", model
        kept.append(r)
    return kept, drop


# ---------------------------------------------------------------- Gemini calls
class Stop(Exception):
    """The lane's call budget, the day's allowance or the run's time is used, or Gemini said 429: no more calls."""


def _code(e: BaseException) -> int | None:
    c = getattr(e, "code", None) or getattr(e, "status_code", None)
    if isinstance(c, int):
        return c
    m = re.search(r"\b([45]\d\d)\b", str(e))
    return int(m.group(1)) if m else None


def is_429(e: BaseException) -> bool:
    return _code(e) == 429 or "RESOURCE_EXHAUSTED" in str(e)


def is_5xx(e: BaseException) -> bool:
    c = _code(e)
    return (c is not None and 500 <= c < 600) or any(s in str(e) for s in ("UNAVAILABLE", "INTERNAL", "DEADLINE_EXCEEDED"))


class Meter:
    """Stands in for google-genai's client.models: every generate_content call (one chunk) is capped, paced and counted
    (quota.Quota, also under `lx`); a 5xx is retried once after `wait` seconds; the first 429 sets `stopped`."""

    def __init__(self, inner, model: str, quota: Quota, budget: int, cap: int, stop_at: float | None, wait: float):
        self.inner, self.model, self.quota, self.budget, self.cap, self.stop_at, self.wait = \
            inner, model, quota, budget, cap, stop_at, wait
        self.lock = threading.Lock()
        self.calls = self.ok = self.refused = self.errors = self.retried = 0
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

    def _take(self, contents) -> None:
        with self.lock:
            if self.stopped:
                raise Stop(self.stopped)
            if self.calls >= self.budget:
                self.stopped = f"lane budget ({self.budget} calls)"
                raise Stop(self.stopped)
        if not self.quota.take(self.model, tokens(len(str(contents)), 2000), self.stop_at, self.cap):
            with self.lock:
                self.stopped = "day's allowance minus the reader's reserve used, or out of time"
            raise Stop(self.stopped)
        self.quota.note(self.model, "lx")
        with self.lock:
            self.calls += 1

    def generate_content(self, *, model, contents, config=None, **kw):
        for attempt in (0, 1):
            self._take(contents)
            try:
                r = self.inner.generate_content(model=model, contents=contents, config=config, **kw)
            except Exception as e:
                if is_429(e):
                    self.quota.refused(self.model)
                    with self.lock:
                        self.refused += 1
                        self.stopped = "HTTP 429"
                    raise
                if attempt == 0 and is_5xx(e):  # the trial lost NOCIL to one 503: one more try for this chunk
                    with self.lock:
                        self.retried += 1
                    time.sleep(self.wait)
                    continue
                with self.lock:
                    self.errors += 1
                raise
            self.quota.ok(self.model)
            with self.lock:
                self.ok += 1
            return r
        raise AssertionError("unreachable")  # pragma: no cover


def available() -> bool:
    try:
        importlib.import_module("langextract")
    except Exception:  # noqa: BLE001  not installed, or broken: the lane is optional
        return False
    return True


def make_model(model: str, key: str):
    import langextract as lx
    cfg = lx.factory.ModelConfig(model_id=model, provider_kwargs={
        "api_key": key, "max_workers": 1, "temperature": 0.0, "max_retries": 0})
    return lx.factory.create_model(config=cfg, examples=examples(), use_schema_constraints=True)


def n_chunks(text: str) -> int:
    """Gemini calls langextract makes on a text at one pass (its own chunker), or an estimate by length."""
    try:
        from langextract import chunking
        from langextract.core import tokenizer
        return sum(1 for _ in chunking.ChunkIterator(text=text, max_char_buffer=R.LX_BUFFER,
                                                     tokenizer_impl=tokenizer.RegexTokenizer()))
    except Exception:  # noqa: BLE001
        return math.ceil(len(text) / R.LX_BUFFER)


def extract(text: str, lm) -> list[dict]:
    """One document through langextract (the trial's settings): rows in the reader's shape, before any check."""
    import langextract as lx
    res = lx.extract(text_or_documents=text, prompt_description=PROMPT, examples=examples(), model=lm,
                     extraction_passes=R.LX_PASSES, max_workers=1, batch_length=10, max_char_buffer=R.LX_BUFFER,
                     use_schema_constraints=False, show_progress=False)
    return [to_row(x) for doc in (res if isinstance(res, list) else [res]) for x in doc.extractions or []]


# ---------------------------------------------------------------- the lane
def budget(quota: Quota, model: str) -> tuple[int, int]:
    """(calls the lane may make now, the day count the model may reach): LX_CALLS_PER_DAY minus the lane's calls today, and
    never past the model's allowance (minus the story reserve) minus LX_RESERVE."""
    rc = reader_cap(model)
    cap = max(0, (rc if rc is not None else limits(model)[2]) - R.LX_RESERVE)
    return max(0, min(R.LX_CALLS_PER_DAY - quota.used(model, "lx"), cap - quota.used(model))), cap


def todo(docs: list[dict], store: dict) -> list[dict]:
    """Transcripts the reader's lanes have read and langextract has not (fewer than LX_TRIES failures), in the reader's order."""
    def want(d):
        e = store.get(d["url"]) or {}
        x = e.get("lx") or {}
        return (d.get("kind") == "transcript" and any("rows" in (e.get(m) or {}) for m in ("lite", "flash"))
                and "rows" not in x and (x.get("fails") or 0) < R.LX_TRIES)
    return sorted([d for d in docs if want(d)], key=R._order)


def run(lane: list[str], docs: list[dict], key: str, store: dict, lock, stop_at: float, ns_box: list, log, quota: Quota) -> None:
    if not available():
        print("[reader] lx lane skipped: langextract is not installed")
        log["lx_skipped"] += 1
        return
    if not lane:
        print("[reader] lx lane skipped: no langextract model available to this key")
        log["lx_skipped"] += 1
        return
    model = lane[0]
    n, cap = budget(quota, model)
    work = todo(docs, store)
    print(f"[reader] lx lane: {len(work)} transcripts to read; {model}: {quota.used(model)} calls today "
          f"({quota.used(model, 'lx')} by this lane), budget {n} calls")
    if not n or not work:
        return
    lm = make_model(model, key)
    meter = Meter(lm._client.models, model, quota, n, cap, stop_at, R.LX_RETRY_WAIT)
    meter.attach(lm)
    for d in work:
        if meter.stopped or time.time() > stop_at:
            break
        with lock:
            if ns_box[0] is None:
                from narrativ.filings import NSESession
                ns_box[0] = NSESession()
            text = packs.doc_text(d["url"], ns_box[0], d.get("kind"))[0]
        if not text or len(text.strip()) < 500:
            continue
        text = text[:R.MAX_DOC_CHARS]
        e = store[d["url"]]
        est = n_chunks(text) * R.LX_PASSES
        if est > R.LX_MAX_DOC_CALLS:  # too long for the lane at all: not tried again
            with lock:
                e["lx"] = {"model": model, "at": str(datetime.now(R.IST).date()), "fails": R.LX_TRIES,
                           "error": f"too long ({est} calls)"}
            log["lx_too_long"] += 1
            continue
        if est > meter.left():
            continue  # a shorter transcript may still fit
        t0, c0 = time.time(), meter.calls
        try:
            raw = extract(text, lm)
        except Exception as ex:  # noqa: BLE001  a 429, the budget, or the model's error: recorded, never the reader's failure
            log["lx_calls"] += meter.calls - c0
            if meter.stopped:  # not this document's fault: it is tried again on a later run
                print(f"[reader] lx lane stopped at {d['s']}: {meter.stopped}")
                break
            with lock:
                prev = e.get("lx") or {}
                e["lx"] = {"model": model, "at": str(datetime.now(R.IST).date()), "fails": (prev.get("fails") or 0) + 1,
                           "error": f"{type(ex).__name__}: {str(ex)[:160]}"}
            log["lx_errors"] += 1
            print(f"[reader] lx {d['s']}: {type(ex).__name__}: {str(ex)[:160]}")
            continue
        rows, drop = accept(raw, text, d.get("date") or e.get("date"), model)
        with lock:
            new = R.lx_extra(rows, (R.best(e) or {}).get("rows") or [])
            e["lx"] = {"model": model, "at": str(datetime.now(R.IST).date()), "secs": round(time.time() - t0, 1),
                       "calls": meter.calls - c0, "extracted": len(raw), "rows": rows, "dropped": drop}
            R.STORE.write_text(json.dumps(store, ensure_ascii=False, indent=0))
        log["lx_read"] += 1
        log["lx_calls"] += meter.calls - c0
        log["lx_rows"] += len(rows)
        log["lx_new"] += len(new)
        log["lx_dropped"] += sum(v for k, v in drop.items() if not k.startswith("flagged"))
        print(f"[reader] lx {d['s']} transcript ({model}): {len(raw)} extracted, {len(rows)} kept, {len(new)} not in the "
              f"reader's rows, {drop or 'none dropped'}, {meter.calls - c0} calls, {time.time() - t0:.0f}s")
    log["lx_retried_5xx"] += meter.retried
    if meter.stopped:
        log["lx_stopped"] += 1
