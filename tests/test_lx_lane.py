"""Lane E of the reader (narrativ/lxlane.py): langextract on call transcripts. Fake extractions and a fake Gemini client;
no network and no langextract calls."""
import copy
import json
import sys
import threading
from collections import Counter

import pytest

from narrativ import lxlane as L
from narrativ import packs
from narrativ import reader as R
from narrativ.quota import Quota

MODEL = "gemini-3.5-flash-lite"

# The trial's 40 langextract-only rows with a verified quote (data/reader/lx_trial.json, 29 Nov 2026), hand-labelled:
# True = a company-specific forward statement worth keeping, False = boilerplate, an analyst's question or a fragment.
TRIAL = [
    ('AVG', 'guidance', "Almost 2 we have signed and 2 are under pipeline. Another 2 will come up after April '27, we will go, because we want to serve 4 customers in the first year, which will give us revenue of around INR25 crores.", True),
    ('AVG', 'guidance', 'After that, gradually, we will increase their business. And our target is to keep this segment at the rate of INR100 crores per year.', True),
    ('AVG', 'guidance', 'Yes, we are a 20% year-on-year organic plan. So next 4 years, we will reach INR1,250 crores.', True),
    ('AVG', 'guidance', 'And today, we are at margins of around 4% to 5%. But we get the leverage when we have increased the business, so our expenses will not increase in the same ratio. So that is why we have mentioned about the 10% margin.', True),
    ('BCSSL', 'guidance', "Our vision for FY2030-'31 is to reach, 0.5 to 0.6 million tons, that is 5 to 6 lakh tons.", True),
    ('BCSSL', 'guidance', "We have been growing at roughly on the volume front, if you say, it's a mix thing of 15% to 20% on the volume front. And, in line with the history, we hope to achieve even the similar growth in the current year.", True),
    ('BCSSL', 'guidance', 'So as per our understanding, we see the Indian AC market, which is currently at 3 crores, to roughly go to double up or maybe triple up in the next 2-3 years.', True),
    ('DEEPINDS', 'order', '₹3,089 crore closing order book at Sep 2026, with FY26 ROE of 21.86%, ROCE of 19.27% and Debt/Equity of 0.13x.', True),
    ('DEEPINDS', 'order', "Deep has secured a ₹1,402 crore, 15-year contract from ONGC offering comprehensive services to boost production from one of ONGC's matured fields.", True),
    ('ZFCVINDIA', 'risk', 'Ongoing geopolitical tensions, shift in global trade policy and tariffs, and disruptions to supply chains continued to create uncertainty.', False),
    ('ZFCVINDIA', 'risk', 'These developments increased volatility in energy and commodity prices and in currency markets, adding cost pressure for manufacturers globally, including in India.', False),
    ('ZFCVINDIA', 'guidance', 'Inflation, energy prices, and evolving interest rate environment remain key near-term watch points.', False),
    ('ZFCVINDIA', 'capacity', 'Our primary focus in short term is increasing capacity for key products such as compressors and actuators.', True),
    ('ZFCVINDIA', 'risk', 'Demand fundamentals remain resilient, while geopolitical developments, inflationary pressure, and commodity price volatility remain factors to watch.', False),
    ('ZFCVINDIA', 'guidance', 'Start of production, (SOP) is planned for earlier Q4 FY 2026-27, providing an incremental driver of export business generation.', True),
    ('ZFCVINDIA', 'guidance', 'Looking ahead, we expect demand to remain healthy, with continued growth anticipated in the U.S. market and sustained demand across Europe.', False),
    ('ZFCVINDIA', 'capacity', 'Our dedicated Electronic Stability Control (ESC), test track is booked in advance until Q2 FY 2027-28, with close to 200 vehicles from OEMs queued for testing ahead of upcoming ESC regulations.', True),
    ('ZFCVINDIA', 'guidance', 'OEMs during our face-to-face meetings with the top management also, that this is further going to grow between 5%-10% from the current level.', True),
    ('ASIANPAINT', 'capacity', '150,000 MT VAE emulsion capacity p.a. Phase 1 commissioned in Q2FY27', True),
    ('ASIANPAINT', 'capacity', 'Phase 1 of VAE plant commissioned in Q2FY27; in-house formulations to drive product differentiation', True),
    ('CUBEXTUB', 'capex', '75 crore warrant issue, approved by shareholders at the EGM on 6 Nov 2026, to support the vacuum furnace project.', True),
    ('CUBEXTUB', 'capex', 'A proposed 87 crore Vacuum Induction Melting facility takes Cubex beyond copper and cupronickel into nickel-based superalloys and titanium.', True),
    ('CUBEXTUB', 'order', 'An order book of 90.5 crore as on 31st Oct 2026, led by heat exchangers (42 crore) and electrical (29 crore), supports near-term visibility, while the VIM project sets up the next phase of growth in advanced materials.', True),
    ('DEEDEV', 'guidance', 'With strong visibility across our order book, we remain firmly on course to deliver our FY27 revenue guidance of Rs. 1,500 crores.', True),
    ('DEEDEV', 'order', 'In that, we are already every time telling that it includes that 40 million order also, that we are telling every time. It includes that, but at the same time, we have not included the frame agreement orders which will come from Nooter at our Thailand plant for which our 60% capacity is already reserved.', True),
    ('DEEDEV', 'capacity', 'Whatever we have for 7,000, we should be almost doing it.', True),
    ('DEEDEV', 'margin', 'Maybe even more.', False),
    ('DEEDEV', 'order', 'In our existing order book of around Rs. 2,500 crores, can you give us a broad split between job work and with material orders currently?', False),
    ('DEEDEV', 'order', 'Above ₹400 crores, it should be there still.', True),
    ('DEEDEV', 'guidance', 'Practically speaking, the tonnage which we have to execute may be around 20% more than what we have been doing right now.', True),
    ('DEEDEV', 'guidance', 'But, the revenue side, it will be almost 40-45% or 50% more.', True),
    ('DEEDEV', 'guidance', 'So as I just said, we may earn a very small revenue to the tune of Rs. 50-60 crores, maybe in the coming year, but maybe around ₹200 crores plus a year after that.', True),
    ('AKUMS', 'capacity', 'Upcoming (H2 FY27) Capacity* 41', True),
    ('AKUMS', 'order', 'Akums to also receive USD 25 million order for 2 years each to be supplied from India', True),
    ('OMINFRAL', 'guidance', "So, but I think even at 400 crores, we've been quite conservative, I would say. So, conservatively speaking, I think it will happen.", True),
    ('OMINFRAL', 'guidance', 'Jitesh ji, for sure, I think next FY28 will be a four-digit revenue for us.', True),
    ('OMINFRAL', 'order', 'If you are announcing, declaring, how much amount will be added to your order book? Vikas Kothari: Around 1,100 crores, 1,000 crores.', True),
    ('OMINFRAL', 'margin', 'Double digit, upper teens.', False),
    ('AARON', 'guidance', 'The capacity enhancement which we have done is up to ₹180 to 200 crores, so maybe by 2028, we will be able to count more than ₹150 crore.', True),
    ('AARON', 'guidance', 'But till 2028, with this production capacity, we are focusing on crossing ₹150 to 160 crore.', True),
]


def test_trial_rows_filter_matches_hand_labels():
    keep = [L.boilerplate({"kind": k, "quote": q}) is None for _, k, q, _ in TRIAL]
    wrong = [(s, q[:60]) for (s, _, q, label), got in zip(TRIAL, keep) if got != label]
    assert len(TRIAL) == 40 and not wrong
    assert keep.count(False) == 8  # all 8 dropped rows are labelled not useful (precision 100%); no useful row is dropped


@pytest.mark.parametrize("row,why", [
    ({"kind": "risk", "quote": "Ongoing geopolitical tensions, shift in global trade policy and tariffs continue."}, "risk without a company-specific item"),
    ({"kind": "risk", "quote": "Higher freight costs on the Red Sea route could weigh on our export margins."}, None),  # names an item
    ({"kind": "risk", "quote": "We expect competitive intensity in Tolvaptan to increase further."}, None),             # names a product
    ({"kind": "demand", "quote": "Looking ahead, the year-end holiday season in the U.S. is expected to remain healthy."}, "generic macro language"),
    ({"kind": "guidance", "quote": "Our outlook for the year still is in mid-teens for exports, right?"}, None),        # a tag, not a question
    ({"kind": "guidance", "quote": "I think we will end the year around 24% EBITDA margin. Is that correct, Mr. Gupta?"}, "analyst question"),
    ({"kind": "margin", "quote": "That's the intention."}, "fragment"),
    ({"kind": "demand", "quote": "We plan to enter two new export markets with our lab-grown range."}, None),
])
def test_boilerplate_cases(row, why):
    assert L.boilerplate(row) == why


# ---------------------------------------------------------------- the reader's checks (accept)
S1 = "Our new 50 MW unit in Nashik will be commissioned by Q4 FY27."
S2 = "Our order book stands at Rs 1,800 crore."
S3 = "We are guiding for revenue growth of 18% to 20% in this financial year."
S4 = "Inflation, energy prices, and evolving interest rate environment remain key near-term watch points."
TEXT = (f"Moderator: Thank you. Rajesh Menon: {S1} Some other remarks follow here about the quarter gone by. {S2} {S3} {S4} "
        + "We thank all participants for joining the call today. " * 12)


def raw(kind, quote, value=None, unit=None, due=None, text=None):
    return {"kind": kind, "quote": quote, "text": text or quote, "value": value, "unit": unit, "due": due, "speaker": None,
            "conditions": None}


def test_accept_applies_the_reader_checks_and_tags_rows():
    rows, drop = L.accept([
        raw("capacity", S1, "50", "MW", "2027-03-31"),                    # kept: due stated (Q4 FY27)
        raw("order", "Our order book stands at Rs. 1800 crore today."),   # not verbatim
        raw("order", S2, "1800", "Rs lakh"),                              # unit: the quote says crore
        raw("guidance", S3, "18 to 25", "%"),                             # 25 is not in the quote
        raw("guidance", S3, "18 to 20", "%", "2026-12-31"),               # due not stated: replaced by the quote's period
        raw("risk", S4),                                                  # boilerplate
        raw("capacity", S1, "50", "MW"),                                  # the same statement twice
    ], TEXT, "2026-11-20", MODEL)
    assert [r["kind"] for r in rows] == ["capacity", "guidance"]
    assert all(r["source"] == "langextract" and r["model"] == MODEL for r in rows)
    assert rows[0]["due"] == "2027-03-31" and rows[0]["value"] == 50.0 and "due_unsupported" not in rows[0]
    assert rows[1]["due_unsupported"] == "2026-12-31" and rows[1]["due"] == "2027-03-31" and rows[1]["value"] is None
    assert drop["quote not verbatim"] == 1 and drop["unit: value not stated with this unit"] == 1
    assert drop["value not in quote"] == 1 and drop["risk without a company-specific item"] == 1
    assert drop["same statement twice"] == 1 and drop["flagged: due not stated in quote"] == 1


def test_accept_removes_a_due_the_quote_does_not_state():
    rows, _ = L.accept([raw("order", S2, "1800", "Rs crore", "2027-03-31")], TEXT, "2026-11-20", MODEL)
    assert rows[0]["due"] is None and rows[0]["due_unsupported"] == "2027-03-31"


# ---------------------------------------------------------------- merge: never in place of the reader's rows
READER_ROW = {"kind": "capacity", "text": "50 MW unit by Q4 FY27", "quote": S1, "due": "2027-03-31", "value": 50, "unit": "MW"}
LX_SAME = dict(READER_ROW, text="Unit commissioning", source="langextract", model=MODEL)
LX_NEW = {"kind": "order", "text": "Order book Rs 1,800 crore", "quote": S2, "due": None, "value": 1800.0, "unit": "Rs crore",
          "source": "langextract", "model": MODEL}


def _store():
    return {"u": {"s": "X.NS", "kind": "transcript", "date": "2026-11-20",
                  "lite": {"model": "l", "at": "2026-11-21", "rows": [dict(READER_ROW)]},
                  "lx": {"model": MODEL, "at": "2026-11-21", "rows": [dict(LX_SAME), dict(LX_NEW)]}}}


def test_forward_adds_new_langextract_rows_after_the_readers(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "FORWARD", tmp_path / "f.json")
    store = _store()
    before = copy.deepcopy(store["u"]["lite"])
    x = R.forward(store)["stocks"]["X.NS"]
    assert x["rows"] == 2 and x["lx_rows"] == 1 and x["model"] == "l"
    assert x["items"][0]["quote"] == S1 and "source" not in x["items"][0]        # the reader's row, as it was
    assert x["items"][1]["source"] == "langextract" and x["items"][1]["quote"] == S2
    assert store["u"]["lite"] == before                                          # never changed
    # a later Flash read that finds the same statement hides the langextract row (dedupe is at read time)
    store["u"]["flash"] = {"model": "f", "at": "2026-11-22", "rows": [dict(READER_ROW), dict(LX_NEW, source=None)]}
    x = R.forward(store)["stocks"]["X.NS"]
    assert x["rows"] == 2 and "lx_rows" not in x and x["model"] == "f"


def test_lx_extra_dedupes_against_reader_and_itself():
    assert R.lx_extra([LX_SAME, LX_NEW, dict(LX_NEW)], [READER_ROW]) == [LX_NEW]
    assert R.lx_extra(None, [READER_ROW]) == []


def test_attach_reader_tags_langextract_rows():
    d = {"url": "u"}
    assert packs.attach_reader(d, _store())
    assert [r.get("source") for r in d["reader"]["rows"]] == [None, "langextract"]
    assert d["reader"]["langextract"] == {"model": MODEL, "read": "2026-11-21", "rows": 1}
    assert "langextract" in d["reader"]["note"] and chr(0x2014) not in d["reader"]["note"]
    d2 = {"url": "u"}
    st = _store()
    st["u"].pop("lx")
    assert packs.attach_reader(d2, st) and "langextract" not in d2["reader"]


# ---------------------------------------------------------------- Gemini calls: 5xx retried once, 429 stops
class Err(Exception):
    def __init__(self, code, msg):
        super().__init__(f"{code} {msg}")
        self.code = code


class FakeModels:
    """Answers generate_content from a script: an int raises that HTTP error, anything else is returned."""

    def __init__(self, script=()):
        self.script, self.n = list(script), 0

    def generate_content(self, *, model, contents, config=None):
        self.n += 1
        a = self.script.pop(0) if self.script else "ok"
        if isinstance(a, int):
            raise Err(a, {503: "UNAVAILABLE", 429: "RESOURCE_EXHAUSTED", 500: "INTERNAL", 400: "INVALID_ARGUMENT"}[a])
        return a


def meter(tmp_path, script, budget=10):
    q = Quota(tmp_path / "u.json")
    return L.Meter(FakeModels(script), MODEL, q, budget, 330, None, 0), q


def call(m):
    return m.generate_content(model=MODEL, contents="chunk text")


def test_503_is_retried_once_for_that_chunk(tmp_path, monkeypatch):
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    m, q = meter(tmp_path, [503])
    assert call(m) == "ok"
    assert m.inner.n == 2 and m.calls == 2 and m.retried == 1 and m.stopped is None
    assert q.used(MODEL) == 2 and q.used(MODEL, "lx") == 2
    m2, _ = meter(tmp_path, [500, 503])
    with pytest.raises(Err):
        call(m2)                                                    # a second 5xx: the chunk (and document) fails
    assert m2.inner.n == 2 and m2.errors == 1 and m2.stopped is None
    m3, _ = meter(tmp_path, [400])
    with pytest.raises(Err):
        call(m3)                                                    # a 4xx is not retried
    assert m3.inner.n == 1


def test_429_stops_all_calls(tmp_path):
    m, q = meter(tmp_path, ["ok", 429])
    call(m)
    with pytest.raises(Err):
        call(m)
    with pytest.raises(L.Stop):
        call(m)
    assert m.stopped == "HTTP 429" and m.inner.n == 2 and q.day()[MODEL]["refused"] == 1


def test_meter_budget(tmp_path):
    m, _ = meter(tmp_path, [], budget=1)
    call(m)
    with pytest.raises(L.Stop):
        call(m)
    assert m.inner.n == 1 and str(m.stopped).startswith("lane budget")


def test_budget_keeps_the_reserve_and_the_daily_lane_cap(tmp_path, monkeypatch):
    q = Quota(tmp_path / "u.json")
    assert L.budget(q, MODEL) == (60, 330)                          # 480 allowed a day, 150 kept for the reader
    q.day()[MODEL] = {"calls": 300, "refused": 0, "tokens": 0, "lx": 0}
    assert L.budget(q, MODEL)[0] == 30
    q.day()[MODEL] = {"calls": 100, "refused": 0, "tokens": 0, "lx": 55}
    assert L.budget(q, MODEL)[0] == 5                               # the lane already made 55 of its 60 today
    monkeypatch.setattr(R, "LX_CALLS_PER_DAY", 0)
    assert L.budget(q, MODEL)[0] == 0


# ---------------------------------------------------------------- the lane end to end
def _doc(s, kind="transcript"):
    return {"s": s, "kind": kind, "date": "2026-11-20", "url": f"u-{s}", "rk": 1, "task": None}


def _lane_store(*docs):
    return {d["url"]: {"s": d["s"], "kind": d["kind"], "date": d["date"], "lite": {"model": "l", "rows": [dict(READER_ROW)]}}
            for d in docs}


def _setup(monkeypatch, tmp_path, script, rows=None):
    """Fake langextract: make_model gives a model whose client answers from `script`; extract makes one call (one chunk)
    and returns `rows`. Returns the fake client."""
    fake = FakeModels(script)

    class LM:
        _client = type("C", (), {"models": fake})()
    monkeypatch.setattr(L, "available", lambda: True)
    monkeypatch.setattr(L, "make_model", lambda model, key: LM())
    monkeypatch.setattr(L, "n_chunks", lambda text: 1)

    def extract(text, lm):
        lm._client.models.generate_content(model=MODEL, contents=text[:100])
        return [dict(r) for r in (rows if rows is not None else [raw("capacity", S1, "50", "MW", "2027-03-31"),
                                                                  raw("order", S2, "1800", "Rs crore")])]
    monkeypatch.setattr(L, "extract", extract)
    monkeypatch.setattr(L.packs, "doc_text", lambda url, ns, kind=None: (TEXT, 1, "x"))
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    monkeypatch.setattr(R, "STORE", tmp_path / "store.json")
    return fake


def _run(store, docs, tmp_path, lane=(MODEL,)):
    log, q = Counter(), Quota(tmp_path / "u.json")
    L.run(list(lane), docs, "k", store, threading.Lock(), 10 ** 12, [object()], log, q)
    return log, q


def test_lane_reads_transcripts_and_merges(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, [])
    docs = [_doc("A"), _doc("B", "presentation"), _doc("C")]
    store = _lane_store(*docs)
    store["u-C"].pop("lite")                                        # not read by the reader's lanes: not read here
    reader_before = copy.deepcopy(store["u-A"]["lite"])
    log, q = _run(store, docs, tmp_path)
    lx = store["u-A"]["lx"]
    assert [r["quote"] for r in lx["rows"]] == [S1, S2] and lx["calls"] == 1 and lx["model"] == MODEL
    assert "lx" not in store["u-B"] and "lx" not in store["u-C"]
    assert store["u-A"]["lite"] == reader_before
    assert log["lx_read"] == 1 and log["lx_new"] == 1 and q.used(MODEL, "lx") == 1
    assert json.loads((tmp_path / "store.json").read_text())["u-A"]["lx"]["rows"][1]["source"] == "langextract"
    log2, _ = _run(store, docs, tmp_path)                           # read once: not again
    assert log2["lx_read"] == 0


def test_lane_retries_a_503_and_keeps_the_document(monkeypatch, tmp_path):
    fake = _setup(monkeypatch, tmp_path, [503])
    docs = [_doc("NOCIL")]
    store = _lane_store(*docs)
    log, _ = _run(store, docs, tmp_path)
    assert fake.n == 2 and len(store["u-NOCIL"]["lx"]["rows"]) == 2 and log["lx_retried_5xx"] == 1


def test_lane_stops_on_429_and_records_nothing_against_the_document(monkeypatch, tmp_path):
    fake = _setup(monkeypatch, tmp_path, [429])
    docs = [_doc("A"), _doc("B")]
    store = _lane_store(*docs)
    log, q = _run(store, docs, tmp_path)
    assert fake.n == 1 and "lx" not in store["u-A"] and "lx" not in store["u-B"]
    assert log["lx_stopped"] == 1 and q.day()[MODEL]["refused"] == 1


def test_lane_records_a_document_error_and_goes_on(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, [500, 500])
    docs = [_doc("A"), _doc("B")]
    store = _lane_store(*docs)
    log, _ = _run(store, docs, tmp_path)
    assert store["u-A"]["lx"]["fails"] == 1 and "rows" not in store["u-A"]["lx"] and len(store["u-B"]["lx"]["rows"]) == 2
    assert log["lx_errors"] == 1 and log["lx_read"] == 1


def test_lane_skips_long_transcripts_for_good(monkeypatch, tmp_path):
    fake = _setup(monkeypatch, tmp_path, [])
    monkeypatch.setattr(L, "n_chunks", lambda text: R.LX_MAX_DOC_CALLS + 1)
    docs = [_doc("A")]
    store = _lane_store(*docs)
    log, _ = _run(store, docs, tmp_path)
    assert fake.n == 0 and store["u-A"]["lx"]["fails"] == R.LX_TRIES and log["lx_too_long"] == 1
    assert L.todo(docs, store) == []


def test_lane_skips_without_langextract(monkeypatch, tmp_path, capsys):
    monkeypatch.setitem(sys.modules, "langextract", None)          # import langextract raises ImportError
    assert L.available() is False
    docs = [_doc("A")]
    store = _lane_store(*docs)
    log, _ = _run(store, docs, tmp_path)
    out = capsys.readouterr().out.strip().splitlines()
    assert out == ["[reader] lx lane skipped: langextract is not installed"] and "lx" not in store["u-A"]
    assert log["lx_skipped"] == 1


def test_a_lane_crash_never_fails_the_reader(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, [])

    def boom(model, key):
        raise RuntimeError("bad install")
    monkeypatch.setattr(L, "make_model", boom)
    docs = [_doc("A")]
    store = _lane_store(*docs)
    log: Counter = Counter()
    R._stage(L.run, "lx", log, [MODEL], docs, "k", store, threading.Lock(), 10 ** 12, [object()], log, Quota(tmp_path / "u.json"))
    assert log["lx_crash"] == 1 and "lx" not in store["u-A"]


def test_todo_order_and_tries():
    docs = [_doc("B"), dict(_doc("A"), task="review"), _doc("C")]
    store = _lane_store(*docs)
    store["u-C"]["lx"] = {"fails": R.LX_TRIES}
    assert [d["s"] for d in L.todo(docs, store)] == ["A", "B"]


def test_real_langextract_through_the_meter(tmp_path, monkeypatch):
    """langextract itself (when installed) with a fake Gemini client: one chunk, a 503 retried by the meter, then the answer;
    a 429 stops the meter and surfaces as langextract's error."""
    pytest.importorskip("langextract")
    from types import SimpleNamespace as NS
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    out = {"extractions": [{"capacity": S1, "capacity_attributes": {"summary": "50 MW by Q4 FY27", "value": "50", "unit": "MW",
                                                                    "due": "2027-03-31", "speaker": "none", "conditions": "none"}}]}
    ans = NS(text=json.dumps(out), candidates=[NS(finish_reason="STOP", content=None)], prompt_feedback=None, usage_metadata=None)
    lm = L.make_model(MODEL, "not-a-key")
    m = L.Meter(FakeModels([503, ans]), MODEL, Quota(tmp_path / "u.json"), 5, 330, None, 0)
    m.attach(lm)
    rows = L.extract(TEXT, lm)
    assert m.inner.n == 2 and m.retried == 1 and [r["quote"] for r in rows] == [S1] and rows[0]["due"] == "2027-03-31"
    lm2 = L.make_model(MODEL, "not-a-key")
    m2 = L.Meter(FakeModels([429]), MODEL, Quota(tmp_path / "u2.json"), 5, 330, None, 0)
    m2.attach(lm2)
    with pytest.raises(Exception, match="429"):
        L.extract(TEXT, lm2)
    assert m2.stopped == "HTTP 429" and m2.inner.n == 1
