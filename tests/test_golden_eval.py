"""Golden-set accuracy test for forward-statement extraction (scripts/eval_extraction.py, tests/golden/). Offline: the set's
texts are committed in tests/golden/texts; rows are the stored ones (data/reader/store.json, langextract runs). No network."""
import gzip
import hashlib
import json

import jsonschema
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from narrativ.verify import quoted_in
from scripts import eval_extraction as E

# --- the committed set ------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def golden():
    return E.load_set()


def test_set_meets_schema(golden):
    schema = json.loads((E.GOLDEN.parent / "forward_set.schema.json").read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(golden, schema)
    assert len({d["symbol"] for d in golden["documents"]}) == len(golden["documents"])  # one document per stock
    assert len({E.fname(d["url"]) for d in golden["documents"]}) == len(golden["documents"])


def test_every_expected_quote_is_in_its_committed_text(golden):
    """The texts are unchanged (sha256) and every expected item's quote is verbatim in its document, as verify.py found it."""
    for d in golden["documents"]:
        t = E.doc_text(d)
        missing = [it["quote"][:60] for it in d["items"] if not quoted_in(it["quote"], t)]
        assert not missing, f"{d['symbol']}: {missing}"
    files = {d["text"]["file"] for d in golden["documents"]}
    assert files == {f.name for f in E.TEXTS.glob("*.txt.gz")}, "texts dir holds files outside the set"


# --- scorer mechanics on a tiny fixture --------------------------------------------------------------------------------

S1 = "We expect the new 50 MW unit to be commissioned by Q4 FY27."
S2 = "We plan to launch two new products in the export market by December 2026."
S3 = "We will take a price hike in Q1 FY28 subject to approval."
S4 = "Our order book of Rs 1,800 crore will be executed by March 2028."
Q = "Will margins improve next year?"
PAST = "Revenue for the quarter grew 12% to Rs 450 crore."
EXTRA = "We are also evaluating a new plant in Odisha."
TEXT = f"Moderator: Thank you. Analyst: {Q} Management: {S1} {PAST} {S2} {EXTRA} {S4} Finally, {S3}"
URL = "https://nsearchives.nseindia.in/corporate/TEST_10112026_Transcript.pdf"
ITEMS = [{"type": "driver", "kind": "capacity", "quote": S1, "due": "2027-03-31"},
         {"type": "driver", "kind": "product", "quote": S2, "due": "2026-12-31"},
         {"type": "promise", "kind": "results", "quote": S3, "due": "2027-08-14"},  # the results date that settles Q1 FY28
         {"type": "driver", "kind": "order", "quote": S4, "due": "2028-03-31"}]


def _fixture(tmp_path, text=TEXT, items=None):
    f = "a" * 40 + ".txt.gz"
    (tmp_path / f).write_bytes(gzip.compress(text.encode()))
    doc = {"url": URL, "symbol": "TEST.NS", "kind": "transcript", "date": "2026-11-10",
           "text": {"file": f, "sha256": hashlib.sha256(text.encode()).hexdigest(), "chars": len(text), "via": "pypdf"},
           "items": items or ITEMS}
    unread = dict(doc, url="https://nsearchives.nseindia.in/corporate/OTHER_Transcript.pdf", symbol="OTHER.NS")
    return {"documents": [doc, unread]}


ROWS = [
    {"kind": "capacity", "quote": S1, "due": "2027-03-31"},                       # found, due agrees
    {"kind": "product", "quote": S2[:55], "due": "2027-03-31"},                  # part of S2: found, due disagrees
    {"kind": "guidance", "quote": S3, "due": "2027-06-30"},                      # found: Q1 FY28 end, 45 days before the promise's due
    {"kind": "order", "quote": S4.replace("will be", "is to be"), "due": "2028-03-31"},  # same statement, not verbatim
    {"kind": "margin", "quote": Q, "due": None},                                 # an analyst's question
    {"kind": "other", "quote": PAST, "due": "2026-09-30"},                       # a past result
    {"kind": "capex", "quote": EXTRA, "due": None},                              # not in Claude's list: unscored
]


def test_score_mechanics(tmp_path):
    g = _fixture(tmp_path)
    # the same file on the other NSE host is the same document
    s = E.score(g, {E.fname(URL.replace(".in/", ".com/")): ROWS}, "fixture", texts=tmp_path)
    assert s["docs_scored"] == 1 and s["docs_not_read"] == ["OTHER.NS"]
    assert s["items"] == 4 and s["found"] == 3 and s["recall_pct"] == 75.0
    assert s["recall_any_pct"] == 100.0                     # the reworded S4 matches by words, but its quote is not verbatim
    assert s["rows"] == 7 and s["rows_verified"] == 6 and s["quote_verified_pct"] == 85.7
    assert s["found_with_due"] == 3 and s["due_agree"] == 2  # S2's due is a quarter off
    assert s["extras"] == {"unscored": 1, "quote_not_in_document": 1, "question_mark": 1, "due_before_document_date": 1}
    assert s["by_kind"]["driver:order"] == {"items": 1, "found": 0, "recall_pct": 0.0}
    assert s["by_kind"]["promise:results"]["found"] == 1
    assert [d["symbol"] for d in s["docs"]] == ["TEST.NS"]


def test_no_rows_and_changed_text(tmp_path):
    g = _fixture(tmp_path)
    s = E.score(g, {E.fname(URL): []}, texts=tmp_path)
    assert s["found"] == 0 and s["recall_pct"] == 0.0 and s["quote_verified_pct"] is None and s["due_agree_pct"] is None
    g["documents"][0]["text"]["sha256"] = "0" * 64
    with pytest.raises(ValueError, match="changed"):
        E.score(g, {E.fname(URL): ROWS}, texts=tmp_path)


def test_due_agrees():
    d = {"type": "driver", "due": "2027-03-31"}
    assert E.due_agrees(d, "2027-03-01") and not E.due_agrees(d, "2027-04-30") and not E.due_agrees(d, "FY27")
    p = {"type": "promise", "due": "2027-05-30"}             # FY27 results date
    assert E.due_agrees(p, "2027-03-31") and not E.due_agrees(p, "2026-12-31")
    assert not E.due_agrees({"type": "driver", "due": "2027-05-30"}, "2027-03-31")


def test_row_sources_and_regressions():
    store = {"https://x/a.pdf": {"lite": {"rows": [{"quote": "a"}]}, "flash": {"rows": []}},
             "https://x/b.pdf": {"lite": {"rows": [{"quote": "b"}]}, "flash": {"rows": [{"quote": "B"}]}},
             "https://x/c.pdf": {"lite": {"error": "HTTP 400"}}}
    assert E.reader_rows(store, "lite") == {"a.pdf": [{"quote": "a"}], "b.pdf": [{"quote": "b"}]}
    assert E.reader_rows(store, "best") == {"a.pdf": [{"quote": "a"}], "b.pdf": [{"quote": "B"}]}  # an empty Flash read does not hide Flash-Lite
    assert E.generic_rows({"https://x/A.pdf": {"rows": [1]}, "https://x/b.pdf": [2]}) == {"a.pdf": [1], "b.pdf": [2]}
    base = {"sources": {"reader:lite": {"recall_pct": 80.0}}}
    assert E.regressions({"reader:lite": {"recall_pct": 75.0}}, base) == []
    assert E.regressions({"reader:lite": {"recall_pct": 74.9}}, base)
    assert E.regressions({}, base) == []


@settings(max_examples=25, deadline=None)
@given(st.lists(st.sampled_from(range(len(ITEMS))), unique=True), st.booleans())
def test_recall_counts_exact_quotes(tmp_path_factory, picked, noise):
    """Rows carrying exactly the quotes of some expected items find those and no others; unrelated rows change nothing."""
    tmp = tmp_path_factory.mktemp("g")
    g = _fixture(tmp)
    rows = [{"quote": ITEMS[i]["quote"], "due": ITEMS[i]["due"]} for i in picked] + ([{"quote": EXTRA}] if noise else [])
    s = E.score(g, {E.fname(URL): rows}, texts=tmp)
    assert s["found"] == len(picked) and s["due_agree"] == len(picked) and s["extras"]["unscored"] == int(noise)


# --- stored rows against the baseline ----------------------------------------------------------------------------------


@pytest.mark.skipif(__import__("os").environ.get("CONTRACT_REPORT_ONLY") == "1",
                    reason="daily run: stored reader data changes with every reader run, it must not stop the build")
def test_reader_recall_not_below_baseline(golden):
    """Today's stored reader rows (data/reader/store.json) on the golden documents: recall may not fall more than
    TOLERANCE points below tests/golden/baseline.json. After a deliberate change, re-record with --write-baseline."""
    if not E.STORE.exists():
        pytest.skip("data/reader/store.json not in this checkout (data branch): python -m narrativ.databranch checkout")
    base = json.loads(E.BASELINE.read_text())
    res = {k: E.score(golden, v, k) for k, v in E.sources(list(E.BASELINE_SOURCES)).items()}
    for k, r in res.items():
        print(E.line(r))
        assert r["docs_scored"] >= base["sources"][k]["docs_scored"], f"{k}: fewer golden documents read than at the baseline"
    assert not E.regressions(res, base, base["tolerance_points"])


def test_langextract_rows_score_offline(golden):
    """The stored langextract runs score without network; only documents they read count."""
    res = {k: E.score(golden, v, k) for k, v in E.sources(["lx_trial", "lx_test"]).items()}
    for r in res.values():
        print(E.line(r))
        assert r["docs_scored"] + len(r["docs_not_read"]) == len(golden["documents"])
        assert r["rows_verified"] <= r["rows"] and r["found"] <= r["items"]
