"""langextract trial (scripts/lx_trial.py, narrativ/lxtrial_compare.py): comparison and call metering with fake extractions and a
fake Gemini client. No network, no langextract."""
from types import SimpleNamespace as NS

import pytest

from narrativ import lxtrial_compare as cmp
from narrativ.quota import Quota
from scripts.lx_trial import Meter, Stop, is_429

S1 = "We expect the new 50 MW unit to be commissioned by Q4 FY27."
S2 = "Our order book stands at Rs 1,800 crore as of September."
S3 = "We plan to launch two new products in the export market next year."
TEXT = f"Moderator: Thank you. Management: {S1} Some other remarks follow here. {S2} And finally, {S3}"


def ext(kind, quote, status="match_exact", span=None, **attrs):
    """A fake langextract Extraction: the fields lxtrial_compare reads."""
    i = TEXT.find(quote)
    if span is None and i >= 0:
        span = (i, i + len(quote))
    ci = NS(start_pos=span[0], end_pos=span[1]) if span else None
    return NS(extraction_class=kind, extraction_text=quote, char_interval=ci,
              alignment_status=NS(value=status) if status else None, attributes=attrs)


def test_to_row_maps_fields_and_none():
    r = cmp.to_row(ext("capacity", S1, summary="50 MW by Q4 FY27", value="50", unit="MW", due="2027-03-31",
                       speaker="none", conditions="None"))
    assert r["kind"] == "capacity" and r["quote"] == S1 and r["text"] == "50 MW by Q4 FY27"
    assert r["value"] == "50" and r["due"] == "2027-03-31" and r["speaker"] is None and r["conditions"] is None
    assert r["alignment"] == "match_exact" and TEXT[r["span"][0]:r["span"][1]] == S1
    odd = cmp.to_row(ext("Outlook", "not in the text at all", status=None))
    assert odd["kind"] == "other" and odd["span"] is None and odd["alignment"] is None


def test_score_doc_both_only_exact_and_quoted():
    lx = [cmp.to_row(e) for e in (
        ext("capacity", S1, due="2027-03-31"),                       # exact, verbatim, also in the reader's rows
        ext("product", S3),                                          # exact, verbatim, langextract only
        ext("order", "Our order book stands at Rs. 1800 crore.", status="match_lesser", span=(TEXT.find(S2), TEXT.find(S2) + 24)),
        ext("risk", "Freight costs may rise sharply.", status=None),  # not located, not verbatim
    )]
    reader_rows = [{"kind": "capacity", "quote": S1, "due": "2027-03-31"}, {"kind": "order", "quote": S2, "due": None},
                   {"kind": "guidance", "quote": "Revenue will grow 15% in FY27.", "due": "2027-03-31"}]
    c = cmp.score_doc(lx, reader_rows, TEXT, "2026-11-20")
    assert c["lx_rows"] == 4 and c["lx_located"] == 3 and c["lx_exact"] == 2 and c["lx_span_verbatim"] == 2
    assert c["lx_quoted"] == 2                                      # the paraphrased order quote fails verify.quoted_in
    assert c["both_reader"] == 1 and c["reader_only"] == 2          # S1 found; S2 (paraphrased by lx) and the guidance not
    assert c["both_lx"] == 1 and c["lx_only"] == 1                  # S3 is langextract only
    assert [r["found_by_lx"] for r in reader_rows] == [True, False, False]
    assert c["lx_dated"] == 1 and c["lx_due_ok"] == 1               # Q4 FY27 -> 2027-03-31 is stated in the quote
    assert c["reader_dated"] == 2 and c["reader_due_ok"] == 2


def test_due_not_stated_or_malformed():
    lx = [cmp.to_row(ext("capacity", S1, due="2027-12-31")), cmp.to_row(ext("product", S3, due="FY28"))]
    c = cmp.score_doc(lx, [], TEXT, "2026-11-20")
    assert c["lx_dated"] == 2 and c["lx_due_ok"] == 0


def test_summarize_and_markdown():
    lx = [cmp.to_row(ext("capacity", S1)), cmp.to_row(ext("product", S3))]
    docs = {"u1": {"s": "AAA.NS", "kind": "transcript", "calls": 2, "secs": 3.0,
                   "counts": cmp.score_doc(lx, [{"kind": "capacity", "quote": S1}], TEXT)},
            "u2": {"s": "BBB.NS", "kind": "presentation", "skip": "no text"}}
    s = cmp.summarize(docs)
    assert s["docs_read"] == 1 and s["docs_skipped"] == 1 and s["lx_rows"] == 2
    assert s["lx_exact_pct"] == 100.0 and s["lx_quoted_pct"] == 100.0
    assert s["reader_found_by_lx_pct"] == 100.0 and s["lx_in_reader_pct"] == 50.0 and s["lx_only"] == 1
    assert cmp.summarize({})["docs_read"] == 0 and cmp.summarize({})["lx_exact_pct"] is None
    res = {"date": "2026-11-29", "wall_secs": 9.5, "summary": s, "docs": docs,
           "gemini": {"calls": 2, "refused": 0, "errors": 0, "prompt_tokens": 10, "output_tokens": 5, "total_tokens": 15},
           "settings": {"model": "m", "langextract": "1.7.2", "passes": 1, "max_char_buffer": 20000, "max_workers": 1}}
    md = cmp.markdown(res)
    assert "langextract 0 of 0 (n/a)" in md
    assert "exact char_interval 100.0%" in md and"| AAA.NS | transcript | 2 |" in md and "no text" in md
    assert chr(0x2014) not in md


def test_pick_forward_first_newest_one_per_stock():
    row = [{"quote": S1}]
    store = {"a1": {"s": "A", "kind": "transcript", "date": "2026-11-01", "lite": {"rows": row}},
             "a2": {"s": "A", "kind": "presentation", "date": "2026-11-20", "lite": {"rows": row}},
             "b": {"s": "B", "kind": "transcript", "date": "2026-11-25", "lite": {"rows": row}},
             "c": {"s": "C", "kind": "transcript", "date": "2026-11-28", "lite": {"rows": []}},        # no rows
             "d": {"s": "D", "kind": "results", "date": "2026-11-28", "lite": {"rows": row}},          # not a call document
             "e": {"s": "E", "kind": "presentation", "date": "2026-11-27", "flash": {"rows": row}}}    # Flash only
    fw = {"stocks": {"A": {"url": "a1"}}}
    assert [u for u, _ in cmp.pick(store, fw, 10)] == ["a1", "b"]
    assert [u for u, _ in cmp.pick(store, {}, 10)] == ["b", "a2"]
    assert [u for u, _ in cmp.pick(store, fw, 1)] == ["a1"]
    assert [u for u, _ in cmp.pick(store, {}, 10, "presentation")] == ["a2"]


class FakeModels:
    def __init__(self, fail_at=None):
        self.n, self.fail_at = 0, fail_at

    def generate_content(self, *, model, contents, config=None):
        self.n += 1
        if self.fail_at and self.n >= self.fail_at:
            e = Exception("429 RESOURCE_EXHAUSTED: quota")
            e.code = 429
            raise e
        return NS(text="{}", usage_metadata=NS(prompt_token_count=100, candidates_token_count=10, total_token_count=110))


def call(m):
    return m.generate_content(model="gemini-3.5-flash-lite", contents="chunk text")


def test_meter_counts_tokens_and_caps_calls(tmp_path):
    m = Meter(FakeModels(), "gemini-3.5-flash-lite", Quota(tmp_path / "u.json"), budget=2, cap=None)
    call(m)
    call(m)
    with pytest.raises(Stop):
        call(m)
    r = m.report()
    assert r["calls"] == 2 and r["ok"] == 2 and r["total_tokens"] == 220 and r["prompt_tokens"] == 200
    assert r["stopped"].startswith("call cap") and m.inner.n == 2 and m.left() == 0


def test_meter_stops_on_first_429(tmp_path):
    qt = Quota(tmp_path / "u.json")
    m = Meter(FakeModels(fail_at=2), "gemini-3.5-flash-lite", qt, budget=10, cap=None)
    call(m)
    with pytest.raises(Exception, match="429"):
        call(m)
    with pytest.raises(Stop):                                       # no further call reaches Gemini
        call(m)
    assert m.report()["refused"] == 1 and m.stopped == "HTTP 429" and m.inner.n == 2
    assert qt.day()["gemini-3.5-flash-lite"]["refused"] == 1


def test_meter_respects_daily_allowance(tmp_path):
    qt = Quota(tmp_path / "u.json")
    qt.day()["gemini-3.5-flash-lite"] = {"calls": 330, "refused": 0, "tokens": 0}  # the reader used up to the trial's cap
    m = Meter(FakeModels(), "gemini-3.5-flash-lite", qt, budget=10, cap=330)
    with pytest.raises(Stop):
        call(m)
    assert m.inner.n == 0 and "allowance" in m.stopped


def test_is_429():
    e = Exception("x")
    e.code = 429
    assert is_429(e) and is_429(Exception("RESOURCE_EXHAUSTED")) and not is_429(Exception("HTTP 500"))
