"""Property tests (Hypothesis): fiscal-year boundaries, unit conversion, due-date parsing, text normalisation and quote matching.

Each property states what the code promises in its docstring; a failure is a real finding (fix the code, or the statement)."""
import calendar
import math
import re
from datetime import date, timedelta

from hypothesis import assume, given, settings, strategies as st

from narrativ import funnel as FN
from narrativ import ledger as L
from narrativ import metrics as MX
from narrativ import requeue as RQ
from narrativ import verify as V
from narrativ.corrections import to_cr

FAST = settings(max_examples=200, deadline=None)

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
dates = st.dates(min_value=date(2000, 1, 1), max_value=date(2040, 12, 31))
# text that looks like the documents: digits, rupee words, FY tags, punctuation, curly quotes and dashes
money_text = st.lists(st.sampled_from(list("0123456789 ,.-/%'’–\u2014₹()") + ["Rs", "INR", "Cr", "crore", "lakh", "lac",
                                                                                  "mn", "bn", "FY", "fy", "H1", "Q3", "FY27",
                                                                                  "2026-27", "March", "to", "\n"]),
                      max_size=40).map("".join)


def _fy_window(fy: int) -> tuple[date, date]:
    """Indian fiscal year fy: 1 April of fy-1 to 31 March of fy (FY27 = April 2026 to March 2027)."""
    return date(fy - 1, 4, 1), date(fy, 3, 31)


def _last_day(y: int, m: int) -> date:
    return date(y, m, calendar.monthrange(y, m)[1])


# ---------------------------------------------------------------- fiscal years

@FAST
@given(dates)
def test_fy_of_follows_april_boundary(d):
    fy = V._fy_of(d)
    lo, hi = _fy_window(fy)
    assert lo <= d <= hi


@FAST
@given(money_text)
def test_number_and_fy_readers_never_crash(s):
    assert isinstance(V.num_units(s), dict)
    assert isinstance(V.nums(s), set)
    # ints only; a 3-digit tag ('FY270') comes back as 270, which never equals an fy_year (2001-2099), its only use
    assert all(isinstance(y, int) for y in L.fiscal_years(s))
    y = L.fy_year(s)
    assert y is None or 2000 < y < 2100


@FAST
@given(st.text(max_size=80), st.one_of(st.none(), st.text(max_size=12), dates.map(str)), st.one_of(st.none(), dates))
def test_fiscal_end_never_crashes_and_is_a_march_31(text, due, made):
    end = L.fiscal_end(text, due, made)
    assert end is None or (end.month, end.day) == (3, 31)


@FAST
@given(st.integers(min_value=1, max_value=99), st.sampled_from(["FY{}", "FY {}", "FY'{}", "fy{}", "FY20{:02d}"]))
def test_fy_year_reads_two_and_four_digit_years(yy, fmt):
    tag = fmt.format(yy) if "{:02d}" in fmt else fmt.format(f"{yy:02d}")
    assert L.fy_year(tag) == 2000 + yy
    assert L.fy_year(tag) in L.fiscal_years(f"revenue of Rs 500 crore in {tag}")  # what verify.target_check relies on


# ---------------------------------------------------------------- unit conversion

finite = st.floats(min_value=-1e12, max_value=1e12, allow_nan=False, allow_infinity=False)


@FAST
@given(finite, st.sampled_from(["Rs", "INR", "₹", "Rs.", ""]), st.sampled_from(["in", ""]))
def test_to_cr_round_trips_between_scales(x, cur, filler):
    pre = f"{cur} {filler}".strip()

    def cr(unit):
        return to_cr(x, f"{pre} {unit}".strip())

    crore = cr("crore")
    assert crore == x
    for unit, per_crore in (("lakh", 100), ("lakhs", 100), ("lac", 100), ("mn", 10), ("million", 10),
                            ("thousand", 1e4), ("'000", 1e4)):
        assert math.isclose(cr(unit) * per_crore, crore, rel_tol=1e-9, abs_tol=1e-9), unit
    assert math.isclose(cr("bn"), crore * 100, rel_tol=1e-9, abs_tol=1e-9)
    if cur:  # a currency with no scale word is plain rupees, as metrics._cr reads rupees
        assert math.isclose(to_cr(x, cur), MX._cr(x), rel_tol=1e-12, abs_tol=1e-18)
        assert math.isclose(to_cr(x, cur) * 1e7, crore, rel_tol=1e-9, abs_tol=1e-9)


@FAST
@given(finite, st.sampled_from(["", " ", "in", "crore lakh", "mn bn", "kg", "USD mn", "crore mn", "Rs lakh crore"]))
def test_to_cr_refuses_units_it_cannot_read(x, unit):
    # blank (a forgotten unit), two scale words or a foreign word ('USD mn' is another currency): None, never a guess
    assert to_cr(x, unit) is None


@FAST
@given(st.integers(min_value=1, max_value=10**6))
def test_scaled_in_matches_within_one_counting_system_only(n):
    assert V.scaled_in(n * 100_000, "crore", f"INR {n} lakh crore") == f"{n} lakh crore"
    assert V.scaled_in(n * 100, "lakh", f"Rs {n} crore") == f"{n} crore"
    assert V.scaled_in(n * 1000, "million", f"${n} billion") == f"{n} billion"
    # Indian and international words are never converted into each other (n crore = 10n million, but another currency may be meant)
    assert V.scaled_in(n * 10, "million", f"Rs {n} crore") is None
    assert V.scaled_in(n * 100, "crore", f"${n} billion") is None


@FAST
@given(st.integers(min_value=1, max_value=10**6))
def test_rupees_cr_scales_agree(n):
    crore = L.rupees_cr(f"Rs {n} crore")
    assert crore == n
    assert math.isclose(L.rupees_cr(f"Rs {n} lakh") * 100, crore)
    assert math.isclose(L.rupees_cr(f"Rs {n} mn") * 10, crore)
    assert math.isclose(L.rupees_cr(f"₹{n} bn"), crore * 100)


# ---------------------------------------------------------------- due dates (RULES.md R4)

fy2 = st.integers(min_value=10, max_value=60)


@FAST
@given(fy2, st.integers(min_value=1, max_value=4), st.sampled_from(["Q{q} FY{y}", "Q{q}FY{y}", "{q}QFY{y}", "Q{q} of FY'{y}",
                                                                     "FY{y} Q{q}", "Q{q} FY20{y}"]))
def test_due_quarter_ends_inside_its_fiscal_quarter(y, q, fmt):
    fy = 2000 + y
    found = V.due_periods(f"revenue growth by {fmt.format(q=q, y=y)} as guided", None)
    em = 3 + 3 * q  # last month of the quarter, counted from January of fy-1 (Q1 ends June, Q4 ends March of fy)
    qhi = _last_day(fy - 1 + (em > 12), (em - 1) % 12 + 1)
    qlo = date(qhi.year, qhi.month - 2, 1)
    lo, hi = _fy_window(fy)
    assert found, fmt
    assert {e for _, e in found} == {qhi}
    assert lo <= qlo <= qhi <= hi


@FAST
@given(fy2, st.integers(min_value=1, max_value=2), st.sampled_from(["H{h} FY{y}", "{h}HFY{y}", "H{h}FY20{y}"]))
def test_due_half_ends_inside_its_fiscal_half(y, h, fmt):
    fy = 2000 + y
    found = V.due_periods(f"commissioning in {fmt.format(h=h, y=y)}", None)
    want = date(fy - 1, 9, 30) if h == 1 else date(fy, 3, 31)
    assert {e for _, e in found} == {want}


@FAST
@given(fy2, st.sampled_from(["FY{y}", "FY'{y}", "FY 20{y}", "fiscal 20{y}", "FY20{p}-{y}", "financial year 20{p}-{y}"]))
def test_due_fiscal_year_ends_31_march(y, fmt):
    fy = 2000 + y
    found = V.due_periods(f"we expect to reach this by {fmt.format(y=y, p=f'{y - 1:02d}')}", None)
    assert {e for _, e in found} == {date(fy, 3, 31)}


@FAST
@given(st.integers(min_value=2020, max_value=2049), st.integers(min_value=1, max_value=12),
       st.sampled_from(["{M} {Y}", "{m}'{y}", "{m}-{y}", "{M}, {Y}"]))
def test_due_month_and_year_is_that_month_end(Y, mo, fmt):
    M = MONTHS[mo - 1]
    found = V.due_periods(f"plant to start by {fmt.format(M=M, m=M[:3], Y=Y, y=f'{Y % 100:02d}')}", None)
    end = _last_day(Y, mo)
    assert end in {e for _, e in found}
    assert all(e in (end, date(Y, 12, 31), date(Y, 3, 31)) for _, e in found)  # nothing but the month (a bare year is not read here)
    assert {e for _, e in found} == {end}


@FAST
@given(dates, st.integers(min_value=1, max_value=12), st.sampled_from(["next", "by", "from", "in", "till", "end of"]))
def test_due_month_without_year_is_its_next_occurrence(said, mo, word):
    M = MONTHS[mo - 1]
    # 'may' counts only as 'month of May' (otherwise it is the verb)
    found = V.due_periods(f"approval expected {word} {'the month of ' if M == 'May' else ''}{M}", said)
    assert len(found) == 1, found
    end = found[0][1]
    assert end.month == mo and end == _last_day(end.year, mo)
    # the next one that has not ended on the day it was said (the current month counts), so within a year
    assert said <= end < said + timedelta(days=366)


@FAST
@given(dates, st.integers(min_value=1, max_value=4))
def test_due_bare_quarter_is_the_current_fiscal_year_and_not_past(said, q):
    found = V.due_periods(f"order execution in Q{q}", said)
    fy = V._fy_of(said)
    if not found:  # a quarter of this fiscal year that has already ended is history, not a due date
        assert V._fq_end(fy, q) < said
        return
    (_, end), = found
    assert end == V._fq_end(fy, q) and said <= end <= _fy_window(fy)[1]


# ---------------------------------------------------------------- text normalisation

doc_alphabet = st.sampled_from(list("abcdeABCDE019 ,.:;-%'\"\t\n") + ["‐", "–", "\u2014", "−", "‘", "’", "“", "”", "₹"])
doc_text = st.text(alphabet=doc_alphabet, max_size=60)


@FAST
@given(doc_text)
def test_norm_is_idempotent(s):
    assert V.norm(V.norm(s)) == V.norm(s)


@FAST
@given(doc_text, doc_text)
def test_norm_prefix_survives_any_continuation(p, rest):
    # a prefix check on normalised text: norm(p + rest) starts with norm(p) (case folding and whitespace runs never
    # reach back across the join). The alphabet stays ASCII + the punctuation norm maps: Python's lower() is
    # context-sensitive only for the Greek final sigma, which no filing prefix check relies on.
    assert V.norm(p + rest).startswith(V.norm(p))


# the decision's reasons as funnel.decision() writes them (static ones from funnel.py R7 / R8 checks)
DRIVER_GAP = "R8 no dated driver with a verified due date"
OTHER_GAPS = ("R7 total debt including lease liabilities not checked (audit check with rule 'debt_leases')",
              "R7 related-party purchases and sales as % of turnover not recorded (audit.related_party: quoted, or 'not "
              "disclosed' with its source)",
              "R8 no outlook scan (guidance, order book, must-go-right items, kill switches, bull / base / bear)",
              "R8 scan has no must-go-right item", "R8 scan has no kill switch", "R8 scan has no bull / base / bear case",
              "R8 no story check", "R8 story stale: a review must re-check it (intact, quoted) or drop the Buy", "R8 no synthesis",
              "R8 audit has 2 matching check(s) of its own (needs 3, all matching the filing)",
              "No verified forward driver yet (guidance, order book or dated promise): queued for research",
              "Management conviction not verified yet")
wording = st.sampled_from(["raw", "plain"])


def _word(g: str, how: str) -> str:
    return FN.plain(g) if how == "plain" else g


@FAST
@given(st.lists(wording, min_size=1, max_size=4))
def test_driver_gap_only_accepts_raw_and_plain_wording(hows):
    gaps = [_word(DRIVER_GAP, h) for h in hows]
    assert RQ.driver_gap_only(gaps)
    assert RQ.driver_gap_only([FN.plain(g) for g in gaps])  # plain() of plain text changes nothing the check reads


@FAST
@given(st.lists(st.tuples(st.sampled_from((DRIVER_GAP,) + OTHER_GAPS), wording), min_size=0, max_size=5))
def test_driver_gap_only_rejects_any_other_gap(items):
    gaps = [_word(g, h) for g, h in items]
    assert RQ.driver_gap_only(gaps) == (bool(gaps) and all(g == DRIVER_GAP for g, _ in items))


reasons = st.sampled_from((DRIVER_GAP,) + OTHER_GAPS + (
    "R1 and R2 not applied (bank)", "Flag: A5 (rating downgrade) open", "Removed at L3 for low liquidity",
    "Price below 200-day average (RULES.md T7)", "T12 Promoter pledge above 25%", "Crisil A2 rating reaffirmed",
    "Valuation: R4 needs a dated trigger; see RULES.md R4"))


@FAST
@given(st.lists(reasons, min_size=1, max_size=3), st.sampled_from(["", "Verification pending: ", "Why: "]))
def test_plain_is_idempotent_on_reasons(parts, lead):
    s = lead + "; ".join(parts)
    once = FN.plain(s)
    assert FN.plain(once) == once
    assert not re.search(r"(^|: |; )R[1-8] [a-z]", once) and "RULES.md" not in once


# ---------------------------------------------------------------- quote matching

word = st.text(alphabet=st.sampled_from(list("abcdefghijklmnopqrstuvwxyz")), min_size=1, max_size=8)
num = st.integers(min_value=0, max_value=99999).map(str) | st.decimals(min_value=0, max_value=9999, places=2).map(str)
token = word | num | st.sampled_from(["%", "rs", "crore", "fy27", "-", "(", ")", "&"])
quotes = st.lists(token, min_size=3, max_size=10).map(" ".join).filter(V.long_enough)
context = st.lists(word, max_size=6).map(" ".join)


def _recase(s: str, flips: list[bool]) -> str:
    return "".join(c.swapcase() if f else c for c, f in zip(s, flips + [False] * len(s)))


@FAST
@given(quotes, context, context, st.lists(st.booleans(), max_size=80), st.sampled_from([" ", "  ", "\n", "\t", " \n "]))
def test_quoted_in_tolerates_case_and_whitespace_runs(q, left, right, flips, ws):
    q2 = _recase(q, flips).replace(" ", ws)
    src = f"{left} {q2} {right}"
    assert V.quoted_in(q, src)


@FAST
@given(quotes, context, context, st.lists(st.sampled_from(["", " ", "  ", "\n"]), max_size=80))
def test_quoted_in_tolerates_added_or_dropped_spaces(q, left, right, gaps):
    # PDF extraction adds or drops spaces anywhere ('high -value', 'a40% yoygrowth'): the squeezed comparison still finds it
    chars = [c for c in q if c != " "]
    q2 = "".join(c + (gaps[i] if i < len(gaps) else "") for i, c in enumerate(chars))
    src = f"{left} {q2} {right}"
    assert V.quoted_in(q, src)


@FAST
@given(word, quotes, word, word, word)
def test_quoted_in_never_matches_inside_a_word(w1, mid, w2, a, b):
    q = f"{w1} {mid} {w2}"
    src = f"{a}{q}{b}"
    # the match may not start or end inside a word: glue a letter to both edges and it is gone, unless the quote also
    # occurs elsewhere with its spaces moved ('a aaaa a' is 'aa aaaa' squeezed: the spacing tolerance accepts that by
    # design), so only sources where the squeezed quote occurs once are judged
    a2, (b2, _) = V.norm(q).replace(" ", ""), V._squeezed(V.norm(src))
    assume(len(list(V._finds(a2, b2))) == 1)
    assert not V.quoted_in(q, src)
