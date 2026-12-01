"""Source verification for Claude research.

Rule: a figure is shown in the app only if
  1. its `quote` is found word-for-word (whitespace-insensitive, starting and ending on a word or number boundary,
     at least `long_enough`) in the document at `source`, and
  2. every number in the display text (`promise`, `actual`, `text`) also appears in that quote, with the same unit
     (crore / lakh / million / % / bps) when the text gives one.
A driver's `due` date counts as a dated trigger (RULES.md R4) only if the quote states it (`due_support`).
Anything that fails is withheld from the app and listed in docs/data/verification.json with the reason.
"""
import hashlib
from functools import lru_cache
from datetime import date, timedelta
import io
import json
import re
from pathlib import Path

import requests

from . import netlog, sameday

CACHE = Path("data/source_cache")
UA = {"User-Agent": "Mozilla/5.0 (research verifier)"}
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
# triage.basis: what a first study's quick check read (the pack's docs_basis, narrativ/packs.py doc_basis)
TRIAGE_BASIS = ("call", "results+annual_report", "results", "annual_report")


def norm(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[‐-―−]", "-", s)
    s = re.sub(r"[‘’‚‛]", "'", s)
    s = re.sub(r"[“”„]", '"', s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


MIN_QUOTE_ALNUM, MIN_QUOTE_DIGITS = 12, 5  # shorter quotes ('Rs 50', '15% growth') turn up in almost any document


def long_enough(q: str) -> bool:
    """A quote must carry at least 12 letters/digits, or (a statement figure such as '2,187.19') at least 5 digits."""
    return sum(c.isalnum() for c in q) >= MIN_QUOTE_ALNUM or sum(c.isdigit() for c in q) >= MIN_QUOTE_DIGITS


def _in_number(b: str, i: int, step: int) -> bool:
    """b[i] is a '.' or ',' next to a digit: True if a digit also sits on its other side (inside '1,500' or '2.5')."""
    k = i + step
    return b[i] in ".," and 0 <= k < len(b) and b[k].isdigit()


def _same_class(x: str, y: str) -> bool:
    return (x.isalpha() and y.isalpha()) or (x.isdigit() and y.isdigit())


def _edges_ok(b: str, i: int, j: int, squeezed: bool, table: bool) -> bool:
    """The match b[i:j] neither starts nor ends inside a word or a number ('rs 50' in 'rs 500', '20%' in '120%').
    A letter next to a digit is a boundary (PDF text runs cells together: 'total equity71355', 'rs500'), except
    a number running into letters at the end of a prose quote ('rs 50' in 'rs 50mn', '15' in '15x').
    squeezed (whitespace-free match, which already reads '50 0' as '500'): a prose quote's edge number also may not
    continue, past spaces, into another digit. Table rows (`table`: 2+ numbers) are exempt from both: their edge cell
    sits next to the next cell or the next row's label."""
    first, last = b[i], b[j - 1]
    before = b[i - 1] if i > 0 else " "
    after = b[j] if j < len(b) else " "
    if _same_class(first, before) or _same_class(last, after) or (last.isdigit() and after.isalpha() and not table):
        return False
    if first.isdigit() and i >= 1 and _in_number(b, i - 1, -1):  # '500' inside '1,500'
        return False
    if last.isdigit() and j < len(b) and _in_number(b, j, +1):  # '1' inside '1.5'
        return False
    if first in ".," and before.isdigit() and j - i > 1 and b[i + 1].isdigit():  # '.5' inside '2.5'
        return False
    if last in ".," and after.isdigit() and j - i > 1 and b[j - 2].isdigit():  # '2.' inside '2.5'
        return False
    if squeezed and not table:
        k = i - 1
        while k >= 0 and b[k] == " ":
            k -= 1
        if first.isdigit() and k >= 0 and (b[k].isdigit() or _in_number(b, k, -1)):
            return False
        k = j
        while k < len(b) and b[k] == " ":
            k += 1
        if last.isdigit() and k < len(b) and (b[k].isdigit() or _in_number(b, k, +1)):
            return False
    return True


def _finds(a: str, b: str):
    i = b.find(a)
    while i >= 0:
        yield i
        i = b.find(a, i + 1)


@lru_cache(maxsize=8)
def _squeezed(b: str) -> tuple[str, tuple[int, ...]]:
    """b without spaces, and for each kept character its index in b."""
    idx = tuple(i for i, c in enumerate(b) if c != " ")
    return "".join(b[i] for i in idx), idx


def quoted_in(q: str, text: str) -> bool:
    """Verbatim match, ignoring spacing: PDF text extraction adds or drops spaces ('high -value', 'a40% yoygrowth'),
    so if the quote is not found as spaced, both sides are compared with all whitespace removed. Words, digits and
    punctuation must still match exactly, and the match may not start or end inside a word or a number:
    'Rs 50' is not found in 'Rs 500', '20% growth' not in '120% growth'. Quotes shorter than `long_enough` never match."""
    a, b = norm(q), norm(text)
    if not a or not long_enough(a):
        return False
    table = len(NUM.findall(a)) >= 2
    if any(_edges_ok(b, i, i + len(a), False, table) for i in _finds(a, b)):
        return True
    a2 = a.replace(" ", "")
    b2, idx = _squeezed(b)
    return any(_edges_ok(b, idx[i], idx[i + len(a2) - 1] + 1, True, table) for i in _finds(a2, b2))


def nums(s: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(s or "")}


def _numkey(n: str) -> str:
    n = n.replace(",", "").rstrip(".")
    return n.rstrip("0").rstrip(".") if "." in n else n


# unit words that change a number's size or meaning: 50 lakh is not 50 crore, 20% is not 20 bps
UNITS = (("lakh crore", r"la(?:kh|c)s?\s*crores?"), ("crore", r"crores?|crs?"), ("lakh", r"lakhs?|lacs?"),
         ("million", r"millions?|mn|mio"), ("billion", r"billions?|bn"), ("trillion", r"trillions?|tn"),
         ("thousand", r"thousands?"), ("pct", "%"), ("pct", r"per\s*cent|percent"), ("bps", r"bps|basis\s*points?"))
_UNIT_ALT = "|".join(f"(?P<u{i}>{p}{'' if p == '%' else '(?![a-z])'})" for i, (_, p) in enumerate(UNITS))
_NUM_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)(?:\s*-?\s*(?:" + _UNIT_ALT + "))?")
UNIT_TEXT = {"lakh crore": "lakh crore", "crore": "crore", "lakh": "lakh", "million": "million", "billion": "billion",
             "trillion": "trillion", "thousand": "thousand", "pct": "%", "bps": "bps"}
_UNIT_WORD = re.compile(r"(?<![a-z])(?:" + _UNIT_ALT + ")")


def _unit_name(m: re.Match) -> str | None:
    return next((UNITS[i][0] for i in range(len(UNITS)) if m.group(f"u{i}")), None)


def num_units(s: str) -> dict[str, set]:
    """Each number in s with the unit word right after it (None when there is none)."""
    out: dict[str, set] = {}
    for m in _NUM_UNIT.finditer(norm(s or "")):
        out.setdefault(_numkey(m.group(1)), set()).add(_unit_name(m))
    return out


def unit_of(u: str | None) -> str | None:
    """Unit class of a field's `unit` ('cr', '₹ cr', 'USD mn', '%'); None for units outside UNITS ('MW', 'tonnes')."""
    m = _UNIT_WORD.search(norm(str(u or "")))
    return _unit_name(m) if m else None


@lru_cache(maxsize=8)
def units_in(s: str) -> frozenset:
    """Unit classes whose words appear anywhere in s."""
    return frozenset(_unit_name(m) for m in _UNIT_WORD.finditer(norm(s or "")))


def unit_mismatch(text: str, quote: str, doc: str = "") -> list[str]:
    """Numbers that carry a unit in `text` but not in the quote: there the number has a different unit, or none and
    the unit word is neither elsewhere in the quote nor in the source document (a statement row such as
    'Revenues 574.34 420.51' takes its unit from the table header '(Rs in crore)'). Returns them as '50 lakh'."""
    qu = num_units(quote)
    bad = []
    for n, us in num_units(text).items():
        for u in us - {None}:
            got = qu.get(n, set())
            if u in got or (None in got and (u in units_in(quote) or u in units_in(doc))):
                continue
            bad.append(f"{n} {u}")
    return sorted(bad)


DEAD: set[str] = set()  # failed this run: logged once, not fetched again


def fetch_text(url: str) -> str | None:
    """Source text for quote checks: pypdf text, plus docling's layout-aware or OCR text when it exists
    (narrativ/docread.py), so a quote copied from a pack's `tables` or a scanned document is found. Docling text
    (committed in git) counts even when the link is dead, but only from a file that records this same URL."""
    from .docread import source_text
    t, extra = _fetch_text(url), source_text(url)
    return t + "\n" + extra if t and extra else t or extra


def linked_text(text: str | None) -> tuple[str | None, str | None, list[str]]:
    """A filing that is only a cover letter (issue log e0edc13baa / cb2dbd83a6, 29 Nov 2026: the transcript filing names a
    company web address): the text of the first link that is the document itself (a PDF, or a web page that reads like a call
    transcript, narrativ/packs.page_text). -> (text, url it came from, links tried). Quote the document with its own url."""
    from .packs import clean_links, page_text, text_links, thin_text
    if not text or not thin_text(text):
        return None, None, []
    links = clean_links(text_links(text))[:3]
    for u in links:
        t = _fetch_text(u) if u.lower().split("?")[0].endswith(".pdf") else page_text(u)
        if t and not thin_text(t):
            return t, u, links
    return None, None, links


_NSE_HOSTS = ("nsearchives.nseindia.com", "nsearchives.nseindia.in")


def _get(url: str):
    """GET with one retry on the other NSE archive host (issue log ba6f426bfb, 28 Nov 2026: one host failed through a run's
    proxy while the other served; both serve the same files)."""
    try:
        r = requests.get(url, headers=UA, timeout=60)
        if r.status_code < 500:
            return r
        err = None
    except requests.RequestException as e:
        r, err = None, e
    alt = next((url.replace(h, o) for h in _NSE_HOSTS for o in _NSE_HOSTS if o != h and f"//{h}/" in url), None)
    if alt:
        return requests.get(alt, headers=UA, timeout=60)
    if err:
        raise err
    return r


def _fetch_text(url: str) -> str | None:
    if url.startswith("https://api.alphastreet.co.in/"):  # AlphaStreet transcript: the same text the pack showed
        from .alphastreet import text as as_text
        return as_text(url)
    CACHE.mkdir(parents=True, exist_ok=True)
    # zip filings were cached as tag-stripped bytes before 28 Nov 2026: a new key reads them again
    key = CACHE / (hashlib.sha1(url.encode()).hexdigest() + (".z.txt" if url.lower().endswith(".zip") else ".txt"))
    from .packs import quality
    pdf = url.lower().split("?")[0].endswith(".pdf")
    cached = key.read_text() if key.exists() else None
    # a PDF's poor text cached before pdfplumber was tried (no .via file): read it once more, as the packs do, so a quote
    # copied from the pack's text is found (issue log 35ff3a4710: KSCL's transcript)
    if cached is not None and not (pdf and not key.with_suffix(".via").exists() and len(cached.strip()) >= 200
                                   and quality(cached, None)["grade"] == "poor"):
        netlog.cache(url, reused=1)  # document text cached by an earlier run (narrativ/netlog.py)
        return cached
    if url in DEAD:
        return cached
    # failed in this job earlier today, less than sameday.FAILED_MINUTES ago (narrativ/sameday.py): not asked again
    if sameday.failed(url):
        DEAD.add(url)
        return cached
    netlog.cache(url, fetched=1)
    try:
        r = _get(url)
        if r.status_code in (403, 404, 406) and "/AttachLive/" in url:  # BSE moves older attachments to its archive folder (406 seen 28 Nov)
            r = requests.get(url.replace("/AttachLive/", "/AttachHis/"), headers=UA, timeout=60)
        r.raise_for_status()
    except Exception as e:  # noqa: BLE001
        print(f"[verify] fetch failed {url}: {e}")
        DEAD.add(url)
        sameday.mark_failed(url)
        return cached
    text = _doc_text(r.content, url, r.text if r.content[:4] != b"%PDF" and r.content[:2] != b"PK" else "")
    if text is None:
        return cached
    key.write_text(text)
    if pdf:
        key.with_suffix(".via").write_text("pdfplumber tried")
    return text


def _pdf_text(b: bytes, url: str) -> str | None:
    from pypdf import PdfReader
    parts = []
    try:  # damaged PDFs: keep the pages that read; a file with none is treated as unreachable
        for p in PdfReader(io.BytesIO(b), strict=False).pages:
            try:
                parts.append(p.extract_text() or "")
            except Exception:  # noqa: BLE001
                continue
    except Exception as e:  # noqa: BLE001
        print(f"[verify] unreadable PDF {url}: {e}")
    if not any(x.strip() for x in parts):
        return None
    from .packs import better_text
    return better_text(b, "\n".join(parts), len(parts))[0]  # garbled or poor: pdfplumber's text when it grades better


def _doc_text(b: bytes, url: str, html: str = "") -> str | None:
    """PDF, a zip of filed documents (NSE attaches resignation letters and SEBI's KMP XBRL as <SYM>_..._Doc.zip: the PDFs,
    XML, HTML and text inside, owner run of 28 Nov 2026), or HTML."""
    if b[:4] == b"%PDF" or url.lower().endswith(".pdf"):
        return _pdf_text(b, url)
    if b[:2] == b"PK":
        import zipfile
        parts = []
        try:
            z = zipfile.ZipFile(io.BytesIO(b))
            for n in z.namelist()[:20]:
                ext = n.lower().rsplit(".", 1)[-1]
                raw = z.read(n)
                if ext == "pdf" or raw[:4] == b"%PDF":
                    parts.append(_pdf_text(raw, f"{url}#{n}") or "")
                elif ext in ("xml", "xbrl", "htm", "html", "txt"):
                    parts.append(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw.decode("utf-8", "ignore"))))
        except Exception as e:  # noqa: BLE001
            print(f"[verify] unreadable zip {url}: {e}")
        return "\n".join(parts) if any(x.strip() for x in parts) else None
    return re.sub(r"<[^>]+>", " ", html) or None


_DOS: dict = {}


def _dossier(sym: str) -> dict:
    if sym not in _DOS:
        p = Path(f"docs/data/fin/{sym}.json")
        _DOS[sym] = json.loads(p.read_text()) if p.exists() else {}
    return _DOS[sym]


def machine_count(sym: str) -> int:
    """How many of the code-checked numbers (packs.MACHINE) the dossier has from the NSE XBRL filing."""
    from .packs import MACHINE
    mt = (_dossier(sym) or {}).get("metrics") or {}
    return sum(1 for k in MACHINE if isinstance(mt.get(k), dict) and mt[k].get("v") is not None and "NSE filing" in str(mt[k].get("src") or ""))


def resolve(d, path: str):
    """Dot path into the dossier; inside a list, a part selects the item whose `id` (or `k`) equals it."""
    cur = d
    for part in str(path).split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list):
            lst = cur
            cur = next((x for x in lst if isinstance(x, dict) and str(x.get("id", x.get("k"))) == part), None)
            if cur is None and part.isdigit() and int(part) < len(lst):
                cur = lst[int(part)]
        else:
            return None
        if cur is None:
            return None
    return cur


def _same(a, b) -> bool:
    """A stated fact value matches the dossier value: numbers within 0.5%, else the same text. A blank value never matches."""
    if a is None or not str(a).strip() or b is None or not str(b).strip():
        return False
    try:
        x, y = float(str(a).replace(",", "")), float(str(b).replace(",", ""))
        return abs(x - y) <= 0.005 * max(abs(y), 1e-9)
    except (TypeError, ValueError):
        pass
    na, nb = nums(str(a)), nums(str(b))
    ta, tb = norm(str(a)), norm(str(b))  # text inside text only as whole words / numbers: '5 cr' is not in '15 cr'
    return bool(na and na <= nb) or ta == tb or re.search(r"(?<![\w.,])" + re.escape(ta) + r"(?![\w])", tb) is not None


# metrics that move with the share price every day (issue log 0cf62f842f, 28 Nov 2026: a review's "P/E 42.1" was rejected a
# day later at 42.5, seven times in one day): a cited value counts within PRICE_BAND of today's
PRICE_METRICS = {"pe", "pb", "peg", "mcap_cr", "free_float_mcap_cr", "ev_ebitda", "ev_sales", "ev_midcycle_ebitda",
                 "fcf_yield_pct", "net_cash_pct_mcap"}
PRICE_BAND = 0.15


def _price_metric(path) -> bool:
    parts = str(path or "").split(".")
    return len(parts) >= 2 and parts[0] == "metrics" and parts[1] in PRICE_METRICS


def _price_item_near(path, a, b, dos: dict) -> bool:
    """A level item built on a price metric (V1/V2 "EV / mid-cycle EBITDA 26.9 vs own 13.1-26.1 ...", k = ev_midcycle_ebitda)
    carries today's value in its text, so a synthesis citing it was rejected the next day (issue log 2993ae2be4, SAKAR 26.9
    -> 27.2). Same words, same numbers, except the dossier's copy of today's price metric, which may move within PRICE_BAND."""
    parts = str(path or "").split(".")
    if len(parts) < 5 or parts[0] != "levels" or parts[2] != "items" or parts[-1] != "v":
        return False
    k = (resolve(dos, ".".join(parts[:-1])) or {}).get("k")
    cur = ((dos.get("metrics") or {}).get(k) or {}).get("v") if k in PRICE_METRICS else None
    if cur is None or NUM.sub("#", str(a)) != NUM.sub("#", str(b)):
        return False
    pairs = list(zip(NUM.findall(str(a)), NUM.findall(str(b))))
    return all(x == y or (_near(y, cur, 0.005) and _near(x, y, PRICE_BAND)) for x, y in pairs)


def _near(a, b, band: float) -> bool:
    try:
        x, y = float(str(a).replace(",", "")), float(str(b).replace(",", ""))
    except (TypeError, ValueError):
        return False
    return abs(x - y) <= band * max(abs(y), 1e-9)


def _check_point(pt: dict, dos: dict, moved: list | None = None) -> str | None:
    """None when the point holds against the dossier, else the reason. `moved` (a list): a fact whose dossier value differs
    is noted there instead of failing the point (an old synthesis point whose figure moved after it was written: the caller
    decides, see verify_all); every other check still fails it."""
    facts = pt.get("facts") or []
    if not dos:
        return "dossier not found (run after the daily Action)"
    for f in facts:
        got = resolve(dos, f.get("path"))
        if got is None:
            return f"path not in dossier: {f.get('path')}"
        if isinstance(got, (dict, list)):
            return f"path points to a group, not a value: {f.get('path')}"
        if _price_metric(f.get("path")) and _near(f.get("value"), got, PRICE_BAND):
            continue
        if _price_item_near(f.get("path"), f.get("value"), got, dos):  # 2993ae2be4
            continue
        if not _same(f.get("value"), got):
            if moved is None:
                return f"{f.get('path')} is {got} in the dossier, not {f.get('value')}"
            moved.append(f"{f.get('path')} is {got} in the dossier, not {f.get('value')}")
    if len(facts) < 2 and not (pt.get("quote") and facts):
        return "needs two dossier facts, or one fact and a quote"
    cited = set().union(*[nums(str(f.get("value"))) for f in facts]) if facts else set()
    if pt.get("quote"):
        w = check(pt, ())
        if w:
            return w
        cited |= nums(pt["quote"])
    extra = nums(pt.get("text") or "") - cited
    return f"numbers {sorted(extra)} in text are not cited" if extra else None


# Synthesis points whose figures moved after they were written (issue log 45864bfc2f, 30 Nov 2026: verify --only on stocks a
# research run touched failed on older reviews' points, e.g. REPCOHOME pb 0.5 -> 0.6, EVEREADY rev_cagr_3y 23.6 -> 3.1).
# A point is checked in full when written. Later, a fact that no longer matches the dossier is drift, not a failure, when
#  - the same point (kind, text, facts) was published as verified before (docs/data/research.json): it stays published,
#    marked "stale_since" with the synthesis date, and the report lists it under "stale"; or
#  - the synthesis predates the dossier's data date (docs/data/picks.json "date"): listed under "stale" only, not published.
# A new or changed point, or a synthesis dated on or after the dossier's data date, keeps the exact check (a wrong figure
# is rejected when written). Every other check on a point (paths, quote, numbers in its text) stays a failure.
RESEARCH_FILE = Path("docs/data/research.json")
PICKS_FILE = Path("docs/data/picks.json")


def _point_key(pt: dict) -> str:
    return json.dumps([pt.get("kind"), pt.get("text"), [[f.get("path"), str(f.get("value"))] for f in pt.get("facts") or []]])


def _published_points() -> dict[str, set[str]]:
    """Synthesis points already published as verified, per stock."""
    try:
        pub = json.loads(RESEARCH_FILE.read_text())
    except (OSError, ValueError):
        return {}
    return {s: {_point_key(p) for p in ((x or {}).get("synthesis") or {}).get("points") or []} for s, x in pub.items() if isinstance(x, dict)}


def _dossier_date() -> str | None:
    try:
        d = json.loads(PICKS_FILE.read_text()).get("date")
        return str(date.fromisoformat(str(d)[:10])) if d else None
    except (OSError, ValueError, TypeError):
        return None


def check(item: dict, display_keys: tuple[str, ...]) -> str | None:
    """Return None if verified, else the reason."""
    q, src = item.get("quote"), item.get("source")
    if not q or not src:
        return "missing quote or source"
    text = fetch_text(src)
    if text is None:
        return f"source not reachable: {src}"
    if not quoted_in(q, text):
        return "quote not found in source"
    qn = nums(q)
    for k in display_keys:
        extra = nums(item.get(k, "")) - qn
        if extra:
            return f"numbers {sorted(extra)} in '{k}' not in quote"
        bad = unit_mismatch(item.get(k, ""), q, text)  # 50 lakh in the quote is not 50 crore in the text
        if bad:
            return f"units {bad} in '{k}' not in quote"
    return None


# the same number written in another word of the same counting system (issue log 9e29b9c983, 28 Nov 2026: HUDCO's
# "INR3 lakh crores" is 300000 crore). Indian and international words are never converted into each other: the quote
# may be in another currency ("$120 million" is not 12 crore)
SCALE = {"lakh crore": ("in", 1e12), "crore": ("in", 1e7), "lakh": ("in", 1e5),
         "trillion": ("intl", 1e12), "billion": ("intl", 1e9), "million": ("intl", 1e6), "thousand": ("intl", 1e3)}


def scaled_in(f: float, u: str, quote: str) -> str | None:
    """The quote's number and unit (e.g. '3 lakh crore') that equal f in unit u, or None."""
    if u not in SCALE:
        return None
    sys_, mul = SCALE[u]
    for qn, qus in num_units(quote).items():
        for qu in qus - {None, u}:
            if qu in SCALE and SCALE[qu][0] == sys_ and abs(float(qn) * SCALE[qu][1] / mul - f) <= 1e-6 * max(abs(f), 1):
                return f"{qn} {UNIT_TEXT[qu]}"
    return None


def value_check(value, unit, quote: str, doc: str = "") -> str | None:
    """A field's number (`value`, `found_value`, `value_cr`) must sit in the quote, with its unit when the unit changes
    the number's size or meaning (crore, lakh, million, %, bps): None if it does, else the reason."""
    if value is None or str(value).strip() == "":
        return None
    try:
        f = float(str(value).replace(",", ""))
    except ValueError:
        return f"value {value} is not a number"
    n = str(int(f)) if f == int(f) else repr(f)
    u = unit_of(unit)
    if n not in {_numkey(x) for x in nums(quote)}:
        return None if u and scaled_in(f, u, quote) else f"value {value} not in quote"
    bad = unit_mismatch(f"{n} {UNIT_TEXT[u]}", quote, doc) if u else []
    return f"value {value} {unit}: the quote has {n} with another unit or none" if bad else None


# fields filed as a non-current and a current line (Ind AS balance sheet): the app value is their sum, which the filing
# does not print (issue log 14c2e02d1e, cecdd38ebf; RESEARCH.md's own example logs 707.25 + 43.63 = 750.88)
_SUM_FIELDS = ("borrowings_cr", "lease_liabilities_cr")


def sum_parts(field, value, quote: str) -> tuple[str, str] | None:
    """Two numbers in the quote that add up to a sum field's found_value (non-current + current), or None."""
    if str(field or "").split(".")[-1] not in _SUM_FIELDS:
        return None
    try:
        f = float(str(value).replace(",", ""))
    except ValueError:
        return None
    ns = sorted({_numkey(n) for n in nums(quote)}, key=float)
    for i, a in enumerate(ns):
        for b in ns[i + 1:]:
            if abs(float(a) + float(b) - f) <= 0.005:
                return a, b
    return None


# ---------- forward ledger target (RESEARCH.md drivers.target, 27 Nov 2026): what the number is, checked against the quote ----------
TARGET_MEASURES = ("revenue", "ebitda", "pat", "margin", "growth", "capex", "order", "order_book", "capacity", "aum", "other")
TARGET_GROWTH_OF = ("revenue", "ebitda", "pat", "aum", "volume")


def target_check(t, quote: str, source: str | None, doc: str = "") -> tuple[dict | None, str | None]:
    """(clean target, None) when every number Narrativ.ai typed sits in the quote (`now` in `now_quote`, itself verbatim in the
    source), the fiscal year is named there and the measure is one of TARGET_MEASURES; else (None, reason)."""
    from .ledger import fiscal_years, fy_year
    if not isinstance(t, dict):
        return None, "target is not an object"
    m = t.get("measure")
    if m not in TARGET_MEASURES:
        return None, f"target measure {m!r} is not one of {', '.join(TARGET_MEASURES)}"
    of = str(t.get("of") or "company").strip()
    if not (of == "company" or of.startswith("part")):
        return None, f"target 'of' {of!r} is not 'company' or 'part: <name>'"
    if m == "growth" and t.get("growth_of") not in TARGET_GROWTH_OF:
        return None, f"growth target needs growth_of in {', '.join(TARGET_GROWTH_OF)}"
    if t.get("low") is None and t.get("high") is None:
        return None, "target has no figure (low / high)"
    for k in ("low", "high"):
        w = value_check(t.get(k), t.get("unit"), quote, doc)
        if w:
            return None, f"target {k}: {w}"
    fy = t.get("fy")
    if fy:
        y = fy_year(fy)
        if y is None or y not in fiscal_years(quote):
            return None, f"target fy {fy} not named in the quote"
    now_q = t.get("now_quote")
    if t.get("now") is not None:
        if now_q and not quoted_in(now_q, doc or (fetch_text(source) or "")):
            return None, "target now_quote not found in source"
        w = value_check(t["now"], t.get("unit"), now_q or quote, doc)
        if w:
            return None, f"target now: {w}"
    keep = ("measure", "of", "growth_of", "low", "high", "unit", "fy", "now", "adds", "now_quote")
    return {k: t.get(k) for k in keep if t.get(k) is not None} | {"of": of}, None


# ---------- driver due dates (RULES.md R4): a due date counts only if the quote states it ----------
_MON = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(?:[a-z]*)\.?"
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4,
        "one": 1, "two": 2, "three": 3, "four": 4}
_WORDN = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "fifteen": 15, "eighteen": 18, "twenty-four": 24, "twenty four": 24, "thirty-six": 36}
BARE_QUARTERS = True  # 'Q4' / 'fourth quarter' with no year = that quarter of the Indian fiscal year it was said in
_FYW = r"(?:fy|f\.y\.|fiscal(?:\s+year)?|financial\s+year)"
# a quarter or half: Q3, 3Q, H1, 1H, third quarter, first half, quarter 4, quarter three
_QH = (r"(?<![a-z0-9])(?:(?P<k1>q|h)(?P<n1>[1-4])|(?P<n2>[1-4])(?P<k2>q|h)|(?P<n3>first|second|third|fourth|1st|2nd|3rd|4th)\s+"
       r"(?P<k3>quarter|half)|(?P<k4>quarter)\s*(?P<n4>[1-4]|one|two|three|four)(?![a-z0-9]))")
# a year, or a fiscal range: 27, '27, 2027, 2026-27, 29/30 (the range ends in its second year)
_YR = r"'?\s*(?P<y1>\d{4}|\d{2})(?:\s*[-/]\s*'?(?P<y2>\d{4}|\d{2}))?(?!\d)"


def _month_end(y: int, m: int) -> date:
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)


def _yr(s: str) -> int:
    return int(s) if len(s) == 4 else 2000 + int(s)


def _fy_of(d: date) -> int:
    return d.year + 1 if d.month > 3 else d.year


def _fq_end(fy: int, q: int) -> date:
    """Last day of fiscal quarter q (1-4) of Indian fiscal year fy (FY27 = April 2026 to March 2027)."""
    return _month_end(fy - 1, 3 + 3 * q)


def _qh_end(m: re.Match, fy: int) -> date | None:
    """Last day of the quarter / half matched by _QH in fiscal year fy."""
    kind = m.group("k1") or m.group("k2") or ("q" if (m.group("k3") or m.group("k4")) == "quarter" else "h")
    n = next(m.group(g) for g in ("n1", "n2", "n3", "n4") if m.group(g))
    n = int(n) if n.isdigit() else _ORD[n]
    return _fq_end(fy, n) if kind[0] == "q" else _fq_end(fy, 2 * n) if n <= 2 else None


def due_periods(quote: str, said_on: date | None) -> list[tuple[str, date]]:
    """Periods the quote names, as (phrase, last day). Phrases with a year ('FY27', 'Q3 FY27', 'FY29/30',
    'March 2027', 'CY2027', '2027-28', '2027') stand alone; relative ones ('next quarter', 'Q4', 'next two quarters',
    'from November', 'in the coming 12 months', 'next calendar year') are read against the date the source was said
    on, and skipped without it. A quarter or half without a year is the Indian fiscal one of the year it was said in,
    and only if it has not ended by then (a past quarter is history, not a due date); BARE_QUARTERS = False requires a
    stated year. 'This year', 'next year' and 'year-end' are left out: fiscal or calendar cannot be told apart."""
    q = norm(quote)
    out: list[tuple[str, date]] = []
    taken: list[tuple[int, int]] = []

    def free(m: re.Match) -> bool:
        return not any(a < m.end() and m.start() < b for a, b in taken)

    def add(m: re.Match, end: date | None) -> None:
        taken.append(m.span())
        if end:
            out.append((m.group(0).strip(), end))

    def fy_year(m: re.Match) -> int:
        return _yr(m.group("y2") or m.group("y1"))

    # quarter / half of a fiscal year: Q3 FY27, Q3FY27, 3QFY27, Q4 of FY'27, H1 FY2027, fourth quarter of FY27
    for m in re.finditer(_QH + r"\s*(?:of\s+)?(?:the\s+)?" + _FYW + r"\s*" + _YR, q):
        add(m, _qh_end(m, fy_year(m)))
    # fiscal year first, then the quarter / half (catalyst run of 28 Nov 2026): FY29 Q1, financial year '29, Q1, FY'29 first half
    for m in re.finditer(r"(?<![a-z0-9])" + _FYW + r"\s*" + _YR + r"\s*,?\s*(?:the\s+)?" + _QH, q):
        if free(m):
            add(m, _qh_end(m, fy_year(m)))
    # quarter of a calendar year: Q2 2027, Q2 CY27, second quarter of 2027, second quarter of next calendar year
    for m in re.finditer(r"(?<![a-z0-9])(?:q([1-4])|(first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter)\s*(?:of\s+)?(?:the\s+)?"
                         r"(?:(?:cy|calendar(?:\s+year)?)\s*'?\s*(\d{4}|\d{2})|(\d{4})|(next|this|current)\s+calendar\s+year)(?![\d-])", q):
        if not free(m) or (m.group(5) and not said_on):
            continue
        y = said_on.year + (m.group(5) == "next") if m.group(5) else _yr(m.group(3) or m.group(4))
        add(m, _month_end(y, 3 * int(m.group(1) or _ORD[m.group(2)])))
    # fiscal year: FY27, FY'27, FY 2027, FY2026-27, FY29/30, fiscal 2027, financial year 2026-27
    for m in re.finditer(r"(?<![a-z0-9])" + _FYW + r"\s*" + _YR, q):
        if free(m):
            add(m, date(fy_year(m), 3, 31))
            # a second fiscal year joined to it: "FY '27 and '28", "FY27 & FY28" (issue log e43ada663b, BANSALWIRE 28 Nov 2026)
            m2 = re.match(r"\s*(?:and|&|,)\s*(?:" + _FYW + r"\s*)?'?\s*(\d{4}|\d{2})(?![\d%])", q[m.end():])
            if m2:
                taken.append((m.end(), m.end() + m2.end()))
                out.append((m.group(0).strip() + m2.group(0).rstrip(), date(_yr(m2.group(1)), 3, 31)))
    # calendar year: CY27, calendar year 2027
    for m in re.finditer(r"(?<![a-z0-9])(?:cy|calendar\s+year|calendar)\s*'?\s*(\d{4}|\d{2})(?!\d)", q):
        if free(m):
            add(m, date(_yr(m.group(1)), 12, 31))
    # month and year: March 2027, Mar'27, May'2027, Mar-27, March 31, 2027, 31st March 2027
    for m in re.finditer(r"(?<![a-z])" + _MONTH + r"\s*(?:(\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(\d{4})|,?\s*(\d{4})|['-]\s*(\d{4}|\d{2}))(?!\d)", q):
        if free(m):
            add(m, _month_end(_yr(m.group(3) or m.group(4) or m.group(5)), _MON[m.group(1)]))
    # a fiscal year written as a range: 2027-28 (ends March 2028)
    for m in re.finditer(r"(?<![\d.,])(20\d{2})\s*[-/]\s*(\d{2})(?!\d|[.,]\d)", q):
        if free(m) and int(m.group(2)) == (int(m.group(1)) + 1) % 100:
            add(m, date(int(m.group(1)) + 1, 3, 31))
    # a bare year: 2027 (calendar 2027, or FY2027 as Indian companies also say it)
    for m in re.finditer(r"(?<![\d.,])(?<!\d[.,])(20[2-4]\d)(?!\d|[.,]\d|%)", q):
        if free(m):
            add(m, date(int(m.group(1)), 12, 31))
            out.append((m.group(0), date(int(m.group(1)), 3, 31)))
    if not said_on:
        return out
    fy = _fy_of(said_on)
    cur_q = (said_on.month - 4) % 12 // 3 + 1  # fiscal quarter it was said in
    for m in re.finditer(r"(?<![a-z])(?:next|coming)\s+(\d|" + "|".join(_WORDN) + r")\s+quarters(?![a-z])", q):
        if free(m):  # next N quarters: to the end of the Nth quarter after the current one
            n = int(m.group(1)) if m.group(1).isdigit() else _WORDN[m.group(1)]
            add(m, _month_end(_fq_end(fy, cur_q).year, _fq_end(fy, cur_q).month + 3 * n))
    for m in re.finditer(_QH + r"(?![a-z0-9])", q):  # a quarter or half with no year
        end = _qh_end(m, fy) if free(m) and BARE_QUARTERS else None
        if end and end >= said_on:
            add(m, end)
        elif free(m):
            taken.append(m.span())
    rel = (
        (r"(?:next|coming|following)\s+quarter", _fq_end(fy + (cur_q == 4), cur_q % 4 + 1)),
        (r"(?:this|current|ongoing)\s+quarter", _fq_end(fy, cur_q)),
        (r"(?:this|current|ongoing)\s+(?:fiscal|financial\s+year)(?:\s+year)?", date(fy, 3, 31)),
        (r"(?:next|coming|following)\s+(?:fiscal|financial\s+year)(?:\s+year)?", date(fy + 1, 3, 31)),
        (r"(?:this|current)\s+calendar\s+year|end\s+of\s+(?:this|the)\s+calendar\s+year", date(said_on.year, 12, 31)),
        (r"next\s+calendar\s+year", date(said_on.year + 1, 12, 31)),
    )
    for pat, end in rel:
        for m in re.finditer(r"(?<![a-z])(?:" + pat + r")(?![a-z])", q):
            if free(m):
                add(m, end)
    # within / in / over the next (or coming) N months (or years)
    for m in re.finditer(r"(?<![a-z])(?:within|in|over|next)\s+(?:the\s+)?(?:next\s+|coming\s+)?(\d{1,2}|" + "|".join(_WORDN)
                         + r")\s*-?\s*(months?|years?)(?![a-z])", q):
        if free(m):
            n = int(m.group(1)) if m.group(1).isdigit() else _WORDN[m.group(1)]
            add(m, _month_end(said_on.year, said_on.month + n * (12 if m.group(2).startswith("year") else 1)))
    # a month range with no year ('October to December', 'Oct-Dec'): to the end of its last month, next occurrence from the date
    # said on, counted from the first month (catalyst run of 28 Nov 2026)
    for m in re.finditer(r"(?<![a-z])" + _MONTH + r"\s*(?:to|till|until|through|-|–)\s*" + _MONTH.replace("(jan", "(?P<m2>jan", 1)
                         + r"(?![a-z\d'-])", q):
        if free(m) and m.group(1) != "may":
            a, b = _MON[m.group(1)], _MON[m.group("m2")]
            end = _month_end(said_on.year + (b < a), b)  # this year's range unless it has already ended
            add(m, end if end >= said_on else _month_end(said_on.year + 1 + (b < a), b))
    # a month with no year after a time word ('from November', 'by March'): its next occurrence from the date said on.
    # 'may' only as 'month of May' (otherwise it is the verb)
    # 'next September' (issue log e43ada663b, SUYOG 28 Nov 2026) reads like 'by September': the next one after the date said on
    for m in re.finditer(r"(?<![a-z])(?:next|from|by|in|till|until|before|since|starting|during|end\s+of|mid(?:-|\s+of)?|middle\s+of|"
                         r"early|late|beginning\s+of)\s*(?:the\s+)?(month\s+of\s+)?"
                         + _MONTH + r"(?![a-z\d'-])", q):
        if free(m) and (m.group(2) != "may" or m.group(1)):
            mo = _MON[m.group(2)]
            add(m, _month_end(said_on.year + (mo < said_on.month), mo))
    return out


def infer_due(quote: str, said_on) -> tuple[str, str] | None:
    """(due, phrase) when an item has no due date but its quote names exactly one period ("mid of December", "FY27",
    "this financial year"), read with due_periods against the date it was said; None when the quote names none or
    several. The date then comes from the quote itself, so it counts as verified (feedback #191, 27 Nov 2026: AJMERA's
    "launch by mid of December" had no due date and did not count for conviction)."""
    try:
        s = date.fromisoformat(str(said_on)[:10]) if said_on else None
    except ValueError:
        s = None
    if s and s > date.today():
        s = None
    found = due_periods(quote or "", s)
    ends = {e for _, e in found}
    if len(ends) != 1:
        return None
    end = ends.pop()
    return str(end), next(ph for ph, e in found if e == end)


PROMISE_SETTLE_DAYS = 61  # a promise's due may be the results date that settles the period (SEBI LODR: year 60 days, quarter 45)


def due_support(due, quote: str, said_on, settle_days: int = 0) -> str | None:
    """The phrase in the quote that states the due date (same month as the end of a period the quote names), or None.
    `settle_days` (promises only): the due may also fall up to that many days after the period ends, the results date
    that settles it ("FY27 revenue" due 2027-05-30)."""
    try:
        d = date.fromisoformat(str(due)[:10])
    except ValueError:
        return None
    try:
        s = date.fromisoformat(str(said_on)[:10]) if said_on else None
    except ValueError:
        s = None
    if s and s > date.today():
        s = None
    return next((ph for ph, end in due_periods(quote or "", s)
                 if (end.year, end.month) == (d.year, d.month) or (settle_days and end <= d <= end + timedelta(days=settle_days))), None)


_PACK_DATES: dict = {}


def doc_date(sym: str, url: str) -> str | None:
    """Date of a source document as the stock's research pack lists it (docs/data/packs/<sym>.json)."""
    if sym not in _PACK_DATES:
        p = Path(f"docs/data/packs/{sym}.json")
        docs = (json.loads(p.read_text()).get("documents") or []) if p.exists() else []
        _PACK_DATES[sym] = {d.get("url"): d.get("date") for d in docs if d.get("url") and d.get("date")}
    return _PACK_DATES[sym].get(url)


def outlook_score(promises, catalysts, red_flags, cred) -> int | None:
    """Rule-based, computed only from verified items (no model judgment)."""
    if not promises and not catalysts:
        return None
    s = 40
    types = [u["type"] for p in promises for u in p["updates"]]
    s += 20 if "raised" in types else 0
    s += min(30, 15 * sum(p["status"] in ("delivered", "beat") for p in promises))
    s -= 15 * sum(p["status"] == "missed" for p in promises)
    s -= 8 * sum(p["status"] == "delayed" for p in promises)
    s += 10 if any(p["status"] in ("pending", "raised") for p in promises) else 0
    s += 5 * min(2, len(catalysts))
    s -= 5 * min(3, len(red_flags))
    s += 10 if cred and cred["pct"] >= 75 else 0
    return max(0, min(100, s))


LENS_ORDER = ("fundamentals", "valuation", "management", "outlook", "flow")


def _num_ok(text: str, quote: str) -> bool:
    return not (nums(text) - nums(quote))


def verify_scan(sc: dict, other_quotes: str) -> tuple[dict, list]:
    """multibagger-scan output. Every mark other than 'u' needs a verified quote, else it becomes 'u' (unproven).
    Guidance / order-book numbers must sit in their quote. Label, legs, arc and scenario prices are computed later
    (run.py) from these verified inputs plus filed numbers."""
    rej, out = [], {"date": sc.get("date"), "type": sc.get("type")}
    quotes = other_quotes
    cl = {}
    for lens in LENS_ORDER:
        marks = []
        for m in (sc.get("checklist") or {}).get(lens, []):
            m = {k: m.get(k, "") for k in ("id", "name", "mark", "note", "quote", "source")}  # noqa: PLW2901 known keys only
            if m["mark"] not in ("y", "p", "n", "u"):
                m["mark"] = "u"
            if m["mark"] != "u":
                why = check(m, ("note",)) if (m["quote"] and m["source"]) else "no quote"
                if why == "no quote" and m.get("note", "").startswith("pipeline:"):
                    why = None  # marks backed by a computed pipeline field, e.g. "pipeline: cfo_to_ebitda_pct"
                if why:
                    rej.append({"id": f"checklist {m['id']}", "field": m["name"], "reason": why + " -> shown as unproven"})
                    m["mark"] = "u"
                elif m["quote"]:
                    quotes += " " + m["quote"]
            marks.append(m)
        if marks:
            cl[lens] = marks
    out["checklist"] = cl
    for key in ("guidance", "order_book"):
        g = sc.get(key)
        if not g:
            continue
        why = check(g, ())
        vals = [str(g.get(k)) for k in ("low", "high", "value_cr") if g.get(k) is not None]
        if not why and any(_numkey(v) not in {_numkey(n) for n in nums(g["quote"])} for v in vals):
            why = f"numbers {vals} not in quote"
        if not why and g.get("value_cr") is not None:  # the field name carries the unit: crore
            why = value_check(g["value_cr"], "crore", g["quote"], fetch_text(g["source"]) or "")
        if why:
            rej.append({"id": key, "field": key, "reason": why})
        else:
            out[key] = g
            quotes += " " + g["quote"]
    for key in ("levers", "must_go_right", "kill_switches"):
        ok = []
        for it in sc.get(key) or []:
            if it.get("quote"):
                why = check(it, ("text",))
            else:
                why = None if not nums(it.get("text", "")) else "numbers without a quote"
            if why:
                rej.append({"id": key, "field": it.get("text", "")[:60], "reason": why})
            else:
                ok.append(it)
        out[key] = ok
    th = {}
    for k, t in (sc.get("theories") or {}).items():
        if _num_ok(t, quotes):
            th[k] = t
        else:
            rej.append({"id": "theory", "field": k, "reason": f"numbers {sorted(nums(t) - nums(quotes))} not in a verified quote"})
    out["theories"] = th
    return out, rej


OUTCOMES = ("delivered", "beat", "partly", "missed", "delayed", "unverified")  # a graded driver target (RESEARCH.md Status rules)
HISTORY_UPDATES = ("actual", "delayed")  # a past promise's updates: what happened, not a later restatement (a promise of its own)


def _iso(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10]) if x else None
    except ValueError:
        return None


def outcome_check(oc) -> tuple[dict | None, str | None]:
    """A driver's graded `outcome` (owner, 30 Nov 2026: past-due targets are graded like promises): `status` (OUTCOMES),
    `date` (the filing that settles it), one-line `text`, and the verbatim `quote` + `source` from that filing. `unverified`
    (nothing filed either way) needs only `date` and `text` saying what was read; a number in its text still needs a quote."""
    if not isinstance(oc, dict) or oc.get("status") not in OUTCOMES:
        return None, f"outcome status must be one of {', '.join(OUTCOMES)}"
    if not _iso(oc.get("date")) or not str(oc.get("text") or "").strip():
        return None, "outcome needs date (YYYY-MM-DD, the filing that settles it) and text"
    if oc["status"] != "unverified" or oc.get("quote") or nums(oc.get("text", "")):
        w = check(oc, ("text",))
        if w:
            return None, f"outcome: {w}"
    return {k: oc.get(k) for k in ("status", "date", "text", "quote", "source") if oc.get(k)}, None


def history_check(p: dict) -> str | None:
    """A promise found by a promise-history read (`from_history: true`): said on a past call (`made_on`, not after today);
    its status is an outcome or pending, never `raised`, and its updates record only what happened (`actual`, `delayed`):
    a restatement in a later call is that call's own promise (the ledger links the two and reads raised / lowered), so an
    old raise never counts as a new one (T8, guidance moves)."""
    m = _iso(p.get("made_on"))
    if not m or m > date.today():
        return "from_history needs made_on (YYYY-MM-DD, the call it was said on, not after today)"
    if p.get("status") == "raised":
        return "a past promise is not 'raised': record the later call's figure as that call's own promise"
    bad = sorted({str(u.get("type")) for u in p.get("updates") or [] if u.get("type") not in HISTORY_UPDATES})
    if bad:
        return f"a past promise's updates are {' / '.join(HISTORY_UPDATES)} only (got {', '.join(bad)}): a restatement is the later call's own promise"
    return None


def history_progress(ph, rej: list) -> dict | None:
    """The stock's `promise_history` progress (narrativ/promisehist.py): every call read with its date and transcript url,
    `done` (no older call exists) with a `note` saying what was checked. Calls without a date or url are dropped."""
    if not isinstance(ph, dict):
        rej.append({"id": "promise_history", "field": "promise_history", "reason": "must be an object"})
        return None
    calls = []
    for c in ph.get("calls") or []:
        if not isinstance(c, dict) or not _iso(c.get("date")) or not str(c.get("url") or "").startswith("http"):
            rej.append({"id": "promise_history", "field": "calls", "reason": "each call needs date (YYYY-MM-DD) and url (the transcript)"})
            continue
        calls.append({k: c.get(k) for k in ("call", "date", "url", "promises") if c.get(k) is not None})
    done = bool(ph.get("done"))
    if done and not str(ph.get("note") or "").strip():
        rej.append({"id": "promise_history", "field": "done", "reason": "done needs a note: what was checked (no older call)"})
        done = False
    out = {"calls": sorted(calls, key=lambda c: c["date"], reverse=True), "done": done}
    out |= {k: ph.get(k) for k in ("note", "updated") if ph.get(k)}
    if calls:
        out["oldest"] = out["calls"][-1]["date"]
    return out


def verify_all(theses: dict) -> tuple[dict, dict]:
    """Returns (verified theses for the app, report)."""
    out, report = {}, {}
    published, dos_date = _published_points(), _dossier_date()  # synthesis drift (45864bfc2f)
    for sym, th in theses.items():
        rej, stale = [], []
        v = {k: th.get(k) for k in ("updated", "quarter", "source_type", "outlook_score", "sentiment_score",
                                    "sentiment", "tone", "no_concall", "sources", "checkpoints", "resolved", "news_read")}
        all_quotes = ""
        # promises and their updates
        promises = []
        for raw in th.get("promises", []):
            why = check(raw, ("promise",))
            if why:
                rej.append({"id": raw.get("id"), "field": "promise", "reason": why})
                continue
            if raw.get("from_history") and (why := history_check(raw)):  # promise history (owner, 30 Nov 2026)
                rej.append({"id": raw.get("id"), "field": "from_history", "reason": why})
                continue
            all_quotes += " " + raw["quote"]
            p = raw  # the verified promise: due basis and checked target added below
            # a due date counts (`due_verified`: shown, promise checkpoint, conviction C1) only when the quote states that
            # period, the same rule as drivers (due_support; relative phrases read against `made_on`), or the due is the
            # results date settling it (within PROMISE_SETTLE_DAYS after the period). Until 25 Nov 2026 any number in the
            # quote equal to the year's digits counted ("27%" verified a 2027 due date)
            if p.get("due"):
                basis = due_support(p["due"], p["quote"], p.get("made_on") or doc_date(sym, p.get("source")), PROMISE_SETTLE_DAYS)
                p = {**p, "due_verified": basis is not None, "due_basis": basis}
            elif (inf := infer_due(p["quote"], p.get("made_on") or doc_date(sym, p.get("source")))):
                p = {**p, "due": inf[0], "due_verified": True, "due_basis": inf[1], "due_inferred": True}
            if p.get("target") is not None:  # forward ledger: a numeric promise carries its target too (owner, 27 Nov 2026);
                tg, tw = target_check(p["target"], p["quote"], p.get("source"), fetch_text(p.get("source")) or "")  # a failing one is dropped
                p = {k: x for k, x in p.items() if k != "target"} | ({"target": tg} if tg else {})
                if not tg:
                    rej.append({"id": p.get("id"), "field": "promise target", "reason": tw})
            ups = []
            for u in p.get("updates", []):
                w = check(u, ("text",))
                if w:
                    rej.append({"id": p.get("id"), "field": f"update {u.get('date')}", "reason": w})
                    continue
                all_quotes += " " + u["quote"]
                ups.append(u)
            promises.append({**p, "updates": ups})
        v["promises"] = promises
        # catalysts / unlock triggers / red flags / guidance: same rule
        for key in ("catalysts", "unlock_triggers", "red_flags", "guidance_items"):
            ok = []
            for it in th.get(key, []):
                w = check(it, ("text",))
                if w:
                    rej.append({"id": key, "field": it.get("text", "")[:60], "reason": w})
                else:
                    all_quotes += " " + it["quote"]
                    ok.append(it)
            v[key] = ok
        # forward drivers (capacity, capex, orders, margin, demand, product): display numbers must sit in the quote,
        # `value` too, with its `unit` when that is a size (crore, lakh, million) or a rate (%, bps)
        drivers = []
        for it in th.get("drivers", []):
            w = check(it, ("text",)) or value_check(it.get("value"), it.get("unit"), it["quote"], fetch_text(it["source"]) or "")
            if w:
                rej.append({"id": "driver", "field": it.get("text", "")[:60], "reason": w})
                continue
            all_quotes += " " + it["quote"]
            d = {k: it.get(k) for k in ("kind", "text", "value", "unit", "due", "quote", "source", "date")}
            if it.get("target") is not None:  # forward ledger: a target that fails is dropped, the driver stays
                tg, tw = target_check(it["target"], it["quote"], it.get("source"), fetch_text(it["source"]) or "")
                if tg:
                    d["target"] = tg
                else:
                    rej.append({"id": "driver target", "field": it.get("text", "")[:60], "reason": tw})
            if not it.get("due") and (inf := infer_due(it["quote"], it.get("date") or doc_date(sym, it["source"]))):
                d |= {"due": inf[0], "due_verified": True, "due_basis": inf[1], "due_inferred": True}
            elif it.get("due"):  # R4 counts a due date only if the quote states it (with the date it was said on for 'Q4', 'next quarter')
                basis = due_support(it["due"], it["quote"], it.get("date") or doc_date(sym, it["source"]))
                d |= {"due_verified": basis is not None, "due_basis": basis}
                if basis is None:
                    rej.append({"id": "driver due", "field": it.get("text", "")[:60],
                                "reason": f"due {it['due']} not stated in the quote -> not a dated trigger (R4)"})
            if it.get("outcome") is not None:  # a past-due target graded (owner, 30 Nov 2026): a failing grade is dropped, the driver stays
                oc, ow = outcome_check(it["outcome"])
                if oc:
                    d["outcome"] = oc
                else:
                    rej.append({"id": "driver outcome", "field": it.get("text", "")[:60], "reason": ow})
            drivers.append(d)
        v["drivers"] = drivers
        # red-flag reviews: Claude opened the flagged filing; verdict needs a verbatim quote from it
        fr = {}
        for fid, it in (th.get("flag_reviews") or {}).items():
            if (it or {}).get("verdict") not in ("confirmed", "dismissed"):
                rej.append({"id": f"flag {fid}", "field": "verdict", "reason": "verdict must be confirmed or dismissed"})
                continue
            w = check(it, ("note",))
            if w:
                rej.append({"id": f"flag {fid}", "field": "note", "reason": w})
                continue
            fr[fid] = {k: it.get(k) for k in ("verdict", "note", "quote", "source", "date")}
        v["flag_reviews"] = fr
        # bad-news reviews (owner, 28 Nov 2026: false positives feed the weekly rule review, narrativ/falsealarms.py): each red or
        # watch filing read in a recheck is real or a false alarm, with the quote from the filing that shows which
        nrv = []
        for it in th.get("news_reviews") or []:
            it = it or {}  # noqa: PLW2901 a null entry reads as empty
            if it.get("verdict") not in ("real", "false_alarm"):
                w = "verdict must be real or false_alarm"
            elif not str(it.get("url") or "").startswith("http") or not str(it.get("why") or "").strip():
                w = "url (the filing) and why are needed"
            else:
                w = check(it, ("why",))
            if w:
                rej.append({"id": f"news {it.get('url')}", "field": "news_reviews", "reason": w})
                continue
            nrv.append({k: it.get(k) for k in ("date", "filed", "url", "verdict", "why", "quote", "source") if it.get(k)})
        v["news_reviews"] = nrv
        # story check and integrity items: same rule (verbatim quote; numbers in the text must sit in the quote)
        sto = th.get("story")
        if sto:
            if sto.get("status") not in ("intact", "weakening", "broken"):
                rej.append({"id": "story", "field": "status", "reason": "status must be intact, weakening or broken"})
            else:
                w = check(sto, ("text",))
                if w:
                    rej.append({"id": "story", "field": "text", "reason": w})
                else:
                    v["story"] = {k: sto.get(k) for k in ("status", "text", "date", "quote", "source")}
        ig = {}
        for iid, it in (th.get("integrity") or {}).items():
            if (it or {}).get("status") not in ("open", "resolved", "confirmed"):
                rej.append({"id": f"integrity {iid}", "field": "status", "reason": "status must be open, resolved or confirmed"})
                continue
            w = check(it, ("note",))
            if w:
                rej.append({"id": f"integrity {iid}", "field": "note", "reason": w})
                continue
            ig[iid] = {k: it.get(k) for k in ("status", "type", "note", "date", "quote", "source")}
        v["integrity"] = ig
        bt = []  # named broker targets (research, decision-relevant stocks): the target number must sit in the verbatim quote
        for i, x in enumerate(th.get("broker_targets") or []):
            try:
                tgt = float(str(x.get("target")).replace(",", ""))
                dt = date.fromisoformat(str(x.get("date"))[:10])
            except (TypeError, ValueError):
                rej.append({"id": f"broker_targets {i}", "field": "target/date", "reason": "target must be a number and date YYYY-MM-DD"})
                continue
            if not x.get("broker") or (date.today() - dt).days > 180 or dt > date.today():
                rej.append({"id": f"broker_targets {i}", "field": "broker/date", "reason": "needs the broker's name and a date within 180 days"})
                continue
            tnum = f"{tgt:,.0f}" if tgt == int(tgt) else f"{tgt:,.2f}"
            w = check({**x, "text": f"target {tnum}"}, ("text",))
            if w:
                rej.append({"id": f"broker_targets {i}", "field": "quote", "reason": w})
                continue
            bt.append({k: x.get(k) for k in ("broker", "rating", "date", "quote", "source")} | {"target": tgt})
        if bt:
            v["broker_targets"] = sorted(bt, key=lambda x: x["date"], reverse=True)
        sy = th.get("synthesis")  # review: connect the dots; facts must match the dossier, numbers in text must be cited
        if sy:
            pts, dos = [], _dossier(sym)
            sy_date = str(sy.get("date") or "")[:10]
            older = bool(_iso(sy_date) and dos_date and sy_date < dos_date)  # written before the dossier it is checked against
            for i, pt in enumerate(sy.get("points") or []):
                was = _point_key(pt) in published.get(sym, set())
                moved: list[str] = []
                w = _check_point(pt, dos, moved if (was or older) else None)
                if w:
                    rej.append({"id": f"synthesis {i}", "field": "facts/text", "reason": w})
                    continue
                if moved:
                    stale.append({"id": f"synthesis {i}", "since": sy_date or None, "published": was,
                                  "reason": f"stale since {sy_date or 'an earlier review'}: " + "; ".join(moved)})
                    if not was:  # never published as verified: no proof it held when written, so it stays withheld
                        continue
                pts.append({k: pt.get(k) for k in ("kind", "text", "facts", "quote", "source")} | ({"stale_since": sy_date or None} if moved else {}))
            one = sy.get("one_line") or ""
            cited = set().union(*[nums(str(f.get("value"))) | nums(p_.get("quote") or "") for p_ in pts for f in (p_.get("facts") or [])]) if pts else set()
            if nums(one) - cited:
                rej.append({"id": "synthesis", "field": "one_line", "reason": f"numbers {sorted(nums(one) - cited)} not cited in any point"})
                one = ""
            if pts:
                v["synthesis"] = {"date": sy.get("date"), "conviction": sy.get("conviction") if sy.get("conviction") in ("high", "medium", "low") else None,
                                  "one_line": one, "points": pts}
        fu = th.get("fund_use")  # G7: statement of deviation / monitoring agency report, quoted
        if fu:
            if fu.get("status") not in ("no deviation", "deviation"):
                rej.append({"id": "fund_use", "field": "status", "reason": "status must be 'no deviation' or 'deviation'"})
            else:
                w = check(fu, ("note",))
                if w:
                    rej.append({"id": "fund_use", "field": "note", "reason": w})
                else:
                    v["fund_use"] = {k: fu.get(k) for k in ("status", "note", "period", "date", "quote", "source")}
        au = th.get("audit")
        if au:
            chk, iss = [], []
            for c in au.get("checks") or []:
                w = check(c, ("found",))
                if w:
                    rej.append({"id": "audit", "field": c.get("item", "")[:60], "reason": w})
                else:
                    chk.append({k: c.get(k) for k in ("item", "app", "found", "ok", "quote", "source", "rule") if k != "rule" or c.get("rule")})
            for it in au.get("issues") or []:
                w = check(it, ("text",))
                if w:
                    rej.append({"id": "audit issue", "field": it.get("text", "")[:60], "reason": w})
                else:
                    iss.append({k: it.get(k) for k in ("text", "kind", "quote", "source")})
            verdict = au.get("verdict")
            if verdict not in ("pass", "caution", "fail"):
                rej.append({"id": "audit", "field": "verdict", "reason": "verdict must be pass, caution or fail"})
                verdict = None
            # numbers code reads from the XBRL filing count as checks (packs.MACHINE): Claude's own checks cover the rest
            mfields = machine_count(sym)
            if verdict == "pass" and (len(chk) + mfields < 3 or len(chk) < 1 or any(c.get("ok") is False for c in chk) or iss):
                rej.append({"id": "audit", "field": "verdict", "reason": "pass needs >= 1 own verified check (>= 3 with the code-read filing numbers), none failed, no verified issue -> caution"})
                verdict = "caution" if len(chk) + mfields >= 3 and len(chk) >= 1 else None
            dis = []
            for di in au.get("data_issues") or []:
                w = check(di, ("found",))
                fv = di.get("found_value")
                parts = None
                if not w and fv is not None and _numkey(str(fv)) not in {_numkey(n) for n in nums(di.get("quote", ""))}:
                    parts = sum_parts(di.get("field"), fv, di.get("quote", ""))  # non-current + current (14c2e02d1e, cecdd38ebf)
                    w = None if parts else f"found_value {fv} not in quote"
                if not w and fv is not None and unit_of(di.get("unit")):
                    doc = fetch_text(di.get("source")) or ""
                    w = next(filter(None, (value_check(x, di.get("unit"), di.get("quote", ""), doc) for x in parts or [fv])), None)
                if not w and di.get("scope") not in ("stock", "systemic"):
                    w = "scope must be stock or systemic"
                if w:
                    rej.append({"id": "data issue", "field": str(di.get("field", ""))[:60], "reason": w})
                else:
                    dis.append({k: di.get(k) for k in ("field", "app", "found", "found_value", "unit", "cause", "scope", "quote", "source")})
            v["data_issues"] = dis
            v["audit"] = {"date": au.get("date"), "verdict": verdict, "summary": au.get("summary") if _num_ok(au.get("summary") or "", " ".join(c["quote"] for c in chk + iss)) else None,
                          "checks": chk, "issues": iss} if verdict else None
            if v["audit"]:
                v["audit"].update(audit_r7(au, rej))  # RULES.md R7 and BSE-only items, quote-checked
        oir = th.get("other_income_recurring")  # RULES.md R2: other income shown to be recurring (e.g. JV profit), quoted
        if oir:
            w = check(oir, ("text",))
            if w:
                rej.append({"id": "other_income_recurring", "field": "text", "reason": w})
            v["other_income_recurring"] = None if w else {k: oir.get(k) for k in ("text", "quote", "source")}
        # thesis sentence: any number must appear in some verified quote of this stock
        t = th.get("thesis") or ""
        extra = nums(t) - nums(all_quotes)
        if extra:
            rej.append({"id": "thesis", "field": "thesis", "reason": f"numbers {sorted(extra)} not backed by a verified quote"})
            v["thesis"] = None
        else:
            v["thesis"] = t or None
        # credibility from verified promises only
        due = [p for p in promises if p.get("status") in ("delivered", "beat", "partly", "missed", "delayed")]
        if len(due) >= 2:
            pts = sum(1 if p["status"] in ("delivered", "beat") else 0.5 if p["status"] in ("partly", "delayed") else 0 for p in due)
            v["credibility"] = {"pct": round(pts / len(due) * 100), "due": len(due),
                                "delivered": sum(p["status"] in ("delivered", "beat") for p in due),
                                "partly": sum(p["status"] == "partly" for p in due),
                                "missed": sum(p["status"] == "missed" for p in due),
                                "delayed": sum(p["status"] == "delayed" for p in due)}
        else:
            v["credibility"] = None
        v["outlook_score"] = outlook_score(promises, v["catalysts"], v["red_flags"], v["credibility"])
        if th.get("scan"):
            v["scan_raw"], rj = verify_scan(th["scan"], all_quotes)
            rej += rj
        nd = th.get("no_dated_driver")  # searched, none filed (owner run of 28 Nov 2026): holds the R8 driver gap off the queue
        if nd:
            if not str(nd.get("date") or "")[:10] or not [u for u in nd.get("read") or [] if str(u).startswith("http")]:
                rej.append({"id": "no_dated_driver", "field": "no_dated_driver", "reason": "date and read (the documents read, urls) are needed"})
            elif nums(nd.get("note", "")) and (w := check(nd, ("note",))):
                rej.append({"id": "no_dated_driver", "field": "note", "reason": w})
            else:
                v["no_dated_driver"] = {k: nd.get(k) for k in ("date", "read", "note", "quote", "source") if nd.get(k)}
        tr = th.get("triage")  # first-study quick check (live feed phase 2, owner 28 Nov 2026; RESEARCH.md "Quick check")
        if tr:
            why = None
            if tr.get("outcome") not in ("story", "no_story"):
                why = "outcome must be story or no_story"
            elif tr.get("outcome") == "no_story" and tr.get("fails_on") not in ("driver", "capture", "priced"):
                why = "fails_on must be driver, capture or priced"
            elif not str(tr.get("date") or "")[:10] or not str(tr.get("story") or "").strip():
                why = "date and story (one sentence) are needed"
            elif not [u for u in tr.get("read") or [] if str(u).startswith("http")]:
                why = "read must list the documents read (urls)"
            elif tr.get("basis") and tr["basis"] not in TRIAGE_BASIS:  # the pack's docs_basis (owner, 29 Nov 2026)
                why = f"basis must be one of {', '.join(TRIAGE_BASIS)}"
            elif tr.get("quote") or nums(tr.get("story", "")) or nums(tr.get("note", "")):
                why = check(tr, ("story", "note"))  # a quote, or a number in the sentence, must be verbatim in its source
            if why:
                rej.append({"id": "triage", "field": "triage", "reason": why})
            else:
                v["triage"] = {k: tr.get(k) for k in ("date", "outcome", "type", "story", "fails_on", "basis", "note", "read", "quote", "source")
                               if tr.get(k)}
        if th.get("promise_history") is not None:  # promise-history progress (narrativ/promisehist.py; owner, 30 Nov 2026)
            ph = history_progress(th["promise_history"], rej)
            if ph:
                v["promise_history"] = ph
        if th.get("price_break"):  # why the price is down (owner, 30 Nov 2026; RESEARCH.md "Why the price is down")
            from .pricebreak import verify as pb_verify
            pbv, w = pb_verify(th["price_break"], check)
            if w:
                rej.append({"id": "price_break", "field": "price_break", "reason": w})
            else:
                v["price_break"] = pbv
        v["sentiment_score"] = None  # not shown until a sourced news-sentiment method exists
        out[sym] = v
        report[sym] = {"rejected": rej, "promises_verified": len(promises)} | ({"stale": stale} if stale else {})
    return out, report


def audit_r7(au: dict, rej: list) -> dict:
    """The audit items RULES.md R7 needs (funnel.r7_missing), verified like every other quoted item:
    - related_party: {"status": "quoted", "text", "quote", "source"} (numbers in text sit in the quote), or
      {"status": "not disclosed", "checked": "what was read", "source"} (+ optional quote of the related-party note);
    - flag_notes: [{"flag": consistency-flag id from the pack, "note", "quote", "source"}];
    - bse_only_note (BSE-only stocks): {"text", "source"} (+ optional quote; numbers in text need the quote).
    Rejected items are left out (the stock then stays at verification pending), never failed."""
    out = {}
    rp = au.get("related_party")
    if rp:
        st = rp.get("status")
        if st == "quoted":
            w = check(rp, ("text",))
        elif st == "not disclosed":
            w = None if rp.get("checked") and rp.get("source") else "'not disclosed' needs `checked` (what was read) and `source`"
            if not w and rp.get("quote"):
                w = check(rp, ("checked",))
        else:
            w = "status must be 'quoted' or 'not disclosed'"
        if w:
            rej.append({"id": "audit", "field": "related_party", "reason": w})
        else:
            out["related_party"] = {k: rp.get(k) for k in ("status", "text", "checked", "quote", "source") if rp.get(k) is not None}
    notes = []
    for fn in au.get("flag_notes") or []:
        w = None if fn.get("flag") else "flag id missing"
        w = w or check(fn, ("note",))
        if w:
            rej.append({"id": "audit", "field": f"flag_notes {fn.get('flag')}"[:60], "reason": w})
        else:
            notes.append({k: fn.get(k) for k in ("flag", "note", "quote", "source")})
    if notes:
        out["flag_notes"] = notes
    bn = au.get("bse_only_note")
    if bn:
        w = None if bn.get("text") and bn.get("source") else "bse_only_note needs text and source"
        if not w and bn.get("quote"):
            w = check(bn, ("text",))
        elif not w and nums(bn.get("text", "")):
            w = "numbers in bse_only_note text need a quote"
        if w:
            rej.append({"id": "audit", "field": "bse_only_note", "reason": w})
        else:
            out["bse_only_note"] = {k: bn.get(k) for k in ("text", "quote", "source") if bn.get(k) is not None}
    return out


if __name__ == "__main__":
    import sys
    if sys.argv[1:2] == ["--text"]:  # research runs: a document's text the way the verifier reads it (cache, docling, other NSE host)
        for u in sys.argv[2:]:
            t = fetch_text(u)
            lt, lu, tried = linked_text(t)
            if lu:  # issue log e0edc13baa: the filing is a cover letter, print the document it links to
                print(f"[verify] {u} is a cover letter; the text below is from the document it links to: {lu} (quote with that url)")
                t = lt
            elif tried:
                print(f"[verify] {u} is a cover letter linking {', '.join(tried)}; none gave document text (a page whose document "
                      "links a script fills in needs a browser: open it yourself)")
            from .docread import source_text
            from .packs import garbled
            why = garbled(_fetch_text(u)) if t and not lu else None
            if why and not source_text(u):  # issue log 35ff3a4710: say so instead of leaving the run to guess
                print(f"[verify] {u}: pypdf text looks garbled ({why}); no docling text yet (the docling job reads poor documents "
                      "of queued stocks after the daily run)")
            print(t if t else f"[verify] no text for {u}")
        sys.exit(0)
    th = json.loads(Path("docs/data/theses.json").read_text())
    only = {a if a.endswith((".NS", ".BO")) else a + ".NS" for a in sys.argv[1:] if a != "--only"}
    if only:  # research runs: check just the stocks edited this run; files are not written (the daily run writes them)
        th = {k: x for k, x in th.items() if k in only}
    v, rep = verify_all(th)
    if not only:
        Path("docs/data/research.json").write_text(json.dumps(v, ensure_ascii=False, separators=(",", ":")))
        Path("docs/data/verification.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False))
    for s, r in rep.items():
        print(s, "verified promises:", r["promises_verified"], "rejected:", len(r["rejected"]))
        for x in r["rejected"]:
            print("   -", x)
        for x in r.get("stale") or []:  # 45864bfc2f: figures that moved after an older synthesis was written, not a failure
            print(f"   ~ {x['id']} {x['reason']} ({'still published, marked stale' if x['published'] else 'withheld'};"
                  " not a failure: re-check it when the synthesis is next rewritten)")
