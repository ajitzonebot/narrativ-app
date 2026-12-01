"""Research packs: what Claude needs per queued stock, prepared by GitHub so Claude judges instead of searching.

docs/data/packs/<symbol>.json (only today's queue; old packs are deleted):
  task, reason, decision so far, gaps to fill, key computed numbers, the latest transcript / presentation
  (exchange links) with forward-looking excerpts (verbatim sentences: a number + a guidance/capacity/order word,
  with one sentence either side), flagged filings to review, open promises and checkpoints. A first study with no readable
  transcript or presentation gets its latest results filing and annual report instead (fallback_docs, docs_basis).
Excerpts are verbatim text from the PDF, so quotes copied from them pass narrativ.verify (which re-reads the source).
"""
import hashlib
import io
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import netlog
from .util import write_if_changed

OUT = Path("docs/data/packs")
TXT = Path("data/source_cache/doctext")
KEY = re.compile(r"guidance|guide|expect|target|outlook|going forward|next (year|quarter|fy)|by (fy|20\d\d)|fy ?2?\d|"
                 r"order (book|inflow|pipeline)|orders? (worth|of|from)|capacity|commission|capex|expansion|new (plant|line|facility|product)|"
                 r"margin|growth|grow|revenue (visibility|potential)|pipeline|launch|ramp|utili[sz]ation|demand|backlog|peak revenue", re.I)
NUM = re.compile(r"\d")
ABBR = re.compile(r"\b(Rs|INR|Mr|Mrs|Ms|Dr|No|Nos|approx|Ltd|Pvt|Co|vs|i\.e|e\.g|viz|Sr|Jr|St|Mn|Bn|Cr|Q[1-4]|FY|H[12])\.$", re.I)
SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"(])")
MAX_EXCERPTS, MAX_CHARS = 45, 18_000
SHORT_CHARS = 9_000  # enrich / recheck packs: forward excerpts only, about half the reading
DOC_RULES = ("Transcript", "Investor presentation")
RESULTS_RULE = "Results filed (XBRL covers numbers)"
# notes to results and the auditor's review report: the parts XBRL does not carry (one-offs, emphasis of matter, leases, disputes)
NOTE = re.compile(r"exceptional|one[- ]?time|emphasis of matter|qualified (opinion|conclusion)|basis for qualif|material uncertainty|"
                  r"going concern|attach|enforcement directorate|contingent|subsequent event|impairment|write[- ]?off|written off|"
                  r"lease liabilit|right[- ]of[- ]use|provision|litigation|dispute|show cause|penalty|search|survey|fraud|"
                  r"discontinued|restat|reclassif|regroup|deferred tax|tax demand|warrants?|preferential|scheme of|amalgamat|demerg|"
                  r"segment|related part|guarantee|default|moratorium|pledge", re.I)
NOTES_CHARS = 9_000


# ---------- Is it a document? Cover letters, audio links and call intimations are not new information ----------
# (research runs wasted slots on "transcript is a cover letter only", "only an audio link", "only a call intimation")
JUNK_SUBJECT = re.compile(r"about\s+(link of recording|audio|schedule of meet|intimation|record(ing)? of)|link of recording|audio recording|"
                          r"schedule of (analyst|investor|meet)|intimation of (the )?(earnings|conference|analyst|investor|call|meet)", re.I)
JUNK_FILE = re.compile(r"audio|recording|covering[_ -]?letter|cover[_ -]?letter", re.I)
INTIMATION_FILE = re.compile(r"intimation|invitation|schedule", re.I)
REAL_SUBJECT = re.compile(r"transcript|presentation|results|outcome|annual report|press release|earnings (release|update)", re.I)
THIN_CHARS = 1_500        # a transcript or presentation shorter than this is a cover letter or a link
THIN_CHARS_WORDED = 4_000  # shorter than this and worded like an intimation / audio link / cover letter
THIN_WORDS = re.compile(r"audio (recording|link)|link (of|to|for) (the )?(audio|recording|call)|intimation|cover(ing)? letter|"
                        r"kindly (take|find)|hereby (inform|intimate|submit|enclose)|pursuant to regulation", re.I)


def thin_text(text: str | None) -> bool:
    """True for a 'transcript' that is only a cover letter, an audio-recording link or a call intimation: very short, or short
    and worded like one (and no Q&A). None / empty text is thin too."""
    t = " ".join((text or "").split())
    if len(t) < THIN_CHARS:
        return True
    return len(t) < THIN_CHARS_WORDED and bool(THIN_WORDS.search(t)) and not QA.search(t)


def junk_filing(f: dict) -> bool:
    """Exchange filing (dict with text, category, url) that cannot hold new information: audio link, call intimation, cover letter."""
    subj = str(f.get("text") or "")
    name = str(f.get("url") or "").rsplit("/", 1)[-1]
    if JUNK_SUBJECT.search(subj) and not REAL_SUBJECT.search(subj.split("about", 1)[-1]):
        return True
    if JUNK_FILE.search(name):
        return True
    return bool(INTIMATION_FILE.search(name) and not REAL_SUBJECT.search(subj.split("about", 1)[-1]))


def cached_text(url: str) -> str | None:
    """Text of a document already read by an earlier run (no download); None if it has not been read."""
    f = TXT / (hashlib.sha1(str(url).encode()).hexdigest() + ".txt")
    try:
        return f.read_text() if f.exists() else None
    except OSError:
        return None


def new_documents(filings: list[dict] | None, since: str | None, text_of=cached_text) -> list[dict]:
    """Filings dated after `since` (the thesis's `updated` date) that are real documents. A document whose text is already cached
    and thin (cover letter, audio link) does not count. Without `since` every real document counts."""
    out = []
    for f in filings or []:
        d = str(f.get("date") or "")[:10]
        if not d or (since and d <= str(since)[:10]) or junk_filing(f):
            continue
        t = text_of(f["url"]) if f.get("url") and text_of else None
        if t is not None and thin_text(t):
            continue
        out.append(f)
    return out


def _text(url: str, ns) -> tuple[str | None, int | None]:
    if url.startswith("https://api.alphastreet.co.in/"):  # AlphaStreet transcript (JSON -> text, cached by narrativ.alphastreet)
        from .alphastreet import text as as_text
        t = as_text(url)
        return (t, None) if t else (None, None)
    TXT.mkdir(parents=True, exist_ok=True)
    f = TXT / (hashlib.sha1(url.encode()).hexdigest() + ".txt")
    netlog.cache(url, reused=int(f.exists()), fetched=int(not f.exists()))  # document text cache (narrativ/netlog.py)
    if f.exists():
        t = f.read_text()
        pg = f.with_suffix(".pages")
        pages = int(pg.read_text()) if pg.exists() else None
        if not f.with_suffix(".via").exists() and len(t.strip()) >= 200 and quality(t, pages)["grade"] == "poor":
            t = _reread(url, ns, f, t, pages)  # cached before pdfplumber was tried: one more read of the PDF
        return _prefer_docling(url, t, pages)
    try:
        from pypdf import PdfReader
        pdf = _pdf_bytes(url, ns)
        if not pdf:
            return _docling_only(url)
        rd = PdfReader(io.BytesIO(pdf))
        t = "\n".join((p.extract_text() or "") for p in rd.pages)
        if len(t.strip()) < 200:  # scanned: no text layer; the OCR text if the docling job has read it (narrativ/docread.py)
            return _docling_only(url, len(rd.pages))
        t, via = better_text(pdf, t, len(rd.pages))
        f.write_text(t)
        f.with_suffix(".pages").write_text(str(len(rd.pages)))
        f.with_suffix(".via").write_text(via)
        return _prefer_docling(url, t, len(rd.pages))
    except Exception as e:  # noqa: BLE001
        print(f"[packs] {url[-60:]}: {str(e)[:80]}")
        return _docling_only(url)


_FETCHES = [0]  # PDF downloads this process: the polite pause follows a download, not a text-cache hit (cost audit 26 Nov 2026)
# Company websites (health problems of 29 Nov 2026: ongcindia.com timed out 6 times in one run, cgglobal.com twice): a host
# that could not be reached (connection error or timeout) is not tried again this run, and its failure is printed once.
WEB_TIMEOUT = 20
_DEAD_HOSTS: dict[str, str] = {}
# What a company website answered this run, per URL: the HTTP status, or "unreachable" (connection error, reset, timeout).
# narrativ/histdocs.py reads it to say why a cover letter's link gave no text (403 = "site blocks automated reads").
WEB_STATUS: dict[str, int | str] = {}


def _host(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).netloc.lower().removeprefix("www.")


def _web_get(url: str, headers: dict):
    """GET on a company website; None when its host failed earlier this run or fails now (printed once per host)."""
    rq = __import__("requests")
    h = _host(url)
    if h in _DEAD_HOSTS:
        WEB_STATUS[url] = "unreachable"
        return None
    try:
        r = rq.get(url, headers=headers, timeout=WEB_TIMEOUT)
        WEB_STATUS[url] = r.status_code
        return r
    except (rq.ConnectionError, rq.Timeout) as e:
        _DEAD_HOSTS[h] = str(e)[:80]
        WEB_STATUS[url] = "unreachable"
        print(f"[packs] website {url[:60]}: {str(e)[:80]} (host {h} not tried again this run)")
        return None


def _pdf_bytes(url: str, ns) -> bytes | None:
    _FETCHES[0] += 1
    rq = __import__("requests")
    bh = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.bseindia.com/"}
    if not EXCHANGE.search(_host(url)):  # a company website (cover-letter link or investor page)
        r = _web_get(url, bh)
        if r is not None and r.ok and r.content.startswith(b"%PDF"):
            return r.content
        if r is None or r.status_code in BLOCKED_STATUS:  # refused or unreachable: once in a browser (packs job only)
            from . import browser
            return browser.pdf(url)
        return None
    r = ns.s.get(url, timeout=60) if "nseindia" in url else rq.get(url, headers=bh, timeout=60)
    if r.status_code in (403, 404, 406) and "/AttachLive/" in url:  # BSE moves older attachments to its archive folder (406 seen 28 Nov)
        r = rq.get(url.replace("/AttachLive/", "/AttachHis/"), headers=bh, timeout=60)
    return r.content if r.ok and r.content.startswith(b"%PDF") else None


# ---------- Cover letters that point to the real document on the company's website (owner, 24 Nov 2026) ----------
# Some companies file only a one-page letter ("the transcript is available at <link>"): follow the link to the PDF.
LINK = re.compile(r"(?:https?://|www\.)[^\s<>()\"']+", re.I)
EXCHANGE = re.compile(r"nseindia\.|bseindia\.", re.I)
DOC_WORDS = re.compile(r"transcript|presentation|concall|con-call|earnings|investor", re.I)
# A web address that wraps across lines in a letter's text (issue log bb67be18da, CAPLIPOINT 19 Aug 2026: ".../Q1-FY-27-Earnings-"
# then "Call-Transcript.pdf" on the next line). Joined only when the first part is cut mid-path (a path after the host, no file
# ending) and the next line starts with path characters only that end in a document ending; a sentence on the next line is
# never joined.
_DOC_END = re.compile(r"\.(pdf|html?|aspx?|php|docx?|pptx?|xlsx?)$", re.I)
_PATH_PART = re.compile(r"[A-Za-z0-9._~%/+=&?#-]+")
_URL_TAIL = re.compile(r"[\s.,;:]+$")


def text_links(txt: str | None) -> list[str]:
    """Web addresses in a letter's text, an address wrapped onto the next line joined back, markdown escapes ("\\_" in docling
    text) removed."""
    out: list[str] = []
    for m in LINK.finditer(txt or ""):
        u = m.group(0)
        rest = (txt or "")[m.end():]
        if "/" in re.sub(r"^(https?://)?[^/]*", "", u, flags=re.I) and not _DOC_END.search(u.rstrip(".,;:")) \
                and not u.endswith((".", ",", ";", ":")) and re.match(r"[ \t]*\r?\n", rest):
            nxt = re.match(r"[ \t]*\r?\n[ \t]*(\S+)", rest)
            tok = _URL_TAIL.sub("", nxt.group(1)) if nxt else ""
            if tok and _PATH_PART.fullmatch(tok) and _DOC_END.search(tok) and "//" not in tok and not tok.lower().startswith("www."):
                u += tok
        out.append(u.replace("\\", ""))
    return out


def letter_links(url: str, ns, txt: str | None) -> list[str]:
    """Links in a cover letter (PDF link annotations, then web addresses in its text), PDFs and document-like names first."""
    f = TXT / (hashlib.sha1(url.encode()).hexdigest() + ".links")
    if f.exists():  # links cached before wrapped addresses were joined (bb67be18da): a cut address gives way to the whole one
        cached, joined = json.loads(f.read_text()), clean_links(text_links(txt))
        return clean_links(joined + [c for c in cached if not any(j != c and j.startswith(c) for j in joined)])[:5]
    found = []
    try:
        pdf = _pdf_bytes(url, ns)
        if pdf:
            from pypdf import PdfReader
            for pg in PdfReader(io.BytesIO(pdf)).pages:
                for a in pg.get("/Annots") or []:
                    act = a.get_object().get("/A")
                    u = act.get_object().get("/URI") if act is not None else None
                    if u:
                        found.append(str(u))
    except Exception as e:  # noqa: BLE001
        print(f"[packs] links {url[-50:]}: {str(e)[:80]}")
    out = clean_links(found + text_links(txt))
    TXT.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(out[:5]))
    return out[:5]


def clean_links(found: list[str]) -> list[str]:
    """Web addresses from a letter, exchange sites dropped, PDFs and document-like names first."""
    out = []
    for raw in found:
        u = raw.strip().rstrip(".,;:")
        u = "https://" + u if u.lower().startswith("www.") else u
        if u.lower().startswith("http") and not EXCHANGE.search(u) and u not in out:
            out.append(u)
    out.sort(key=lambda u: (not u.lower().split("?")[0].endswith(".pdf"), not DOC_WORDS.search(u)))
    return out


# A cover letter may link a web page that holds the transcript as HTML (issue log e0edc13baa / cb2dbd83a6, 29 Nov 2026).
# Only a page that reads like a call transcript counts: an investor page whose document list a script fills in (LICHSGFIN's
# concall-transcript page and KPIL's conference-call page, both checked 29 Nov 2026) has no transcript in its HTML and needs a
# browser, so it gives no text here.
_NOT_TEXT = re.compile(r"<(script|style|noscript|template)\b.*?</\1\s*>", re.I | re.S)
SPEAKER = re.compile(r"\b(moderator|operator)\s*:", re.I)


def page_text(url: str) -> str | None:
    """Text of a web page that is itself a call transcript (scripts, styles and tags removed); None otherwise."""
    import html as H
    f = TXT / (hashlib.sha1(url.encode()).hexdigest() + ".txt")
    if f.exists():
        return f.read_text()
    try:
        r = __import__("requests").get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    except Exception as e:  # noqa: BLE001
        print(f"[packs] page {url[:60]}: {str(e)[:80]}")
        return None
    if not r.ok or r.content[:4] == b"%PDF" or "html" not in r.headers.get("content-type", "html"):
        return None
    t = H.unescape(re.sub(r"<[^>]+>", " ", _NOT_TEXT.sub(" ", r.text)))
    t = re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\r\f\v]+", " ", t)).strip()
    if thin_text(t) or not (QA.search(t) or SPEAKER.search(t)):
        return None
    TXT.mkdir(parents=True, exist_ok=True)
    f.write_text(t)
    return t


# ---------- Company website: the investor page when the exchange has no readable call (owner, 28 Nov 2026) ----------
# Packs of 28 Nov: 26 of 60 had no exchange transcript in 400 days and 8 cover letters pointed to a web page, not a PDF;
# none of those documents reached a pack. One level deep: the page, then up to 3 investor-looking pages on the same site.
IR_PER_DAY = 30  # website lookups per daily run (blocked stocks always get one)
BLOCKED_STATUS = (401, 403, 406, 429)  # a site refusing automated requests (issue log d3c0d16b00 IHCL, 46e649b454 NORTHARC: 403)
SCRIPT_PAGES: set[str] = set()  # pages whose document links only a browser found this run (narrativ/histdocs.py reads it)
NO_PDF_PAGES: set[str] = set()  # pages that loaded with no PDF link in their HTML (a script may fill the list in)
_HREF = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
IR_PAGE = re.compile(r"investor|financial|shareholder|disclosure|earnings|result|concall|con-call|analyst|presentation", re.I)
DOC_LINK = re.compile(r"transcript|concall|con-call|conference.call|earnings.call|analyst.?(meet|call)|presentation", re.I)
_YEAR = re.compile(r"(?<!\d)(20[12]\d)(?!\d)|fy ?(\d{2})(?!\d)", re.I)


def _page_links(url: str) -> list[tuple[str, str]]:
    """Links of a company page. A page that is refused, unreachable or whose HTML links no document (its list is filled in by a
    script: issue log e0edc13baa LICHSGFIN, cb2dbd83a6 KPIL) is opened once in a browser when the packs job runs one."""
    from urllib.parse import urljoin
    out: list[tuple[str, str]] = []
    r_ok = [False]
    try:
        r = _web_get(url, {"User-Agent": "Mozilla/5.0"})
        if r is not None and r.ok and "html" in r.headers.get("content-type", "html"):
            r_ok[0] = True
            out = [(urljoin(r.url, h.strip()), re.sub(r"<[^>]+>|\s+", " ", t).strip()) for h, t in _HREF.findall(r.text)]
    except Exception as e:  # noqa: BLE001
        print(f"[packs] website {url[:60]}: {str(e)[:80]}")
    if not any(h.lower().split("?")[0].endswith(".pdf") for h, _ in out):
        if r_ok[0]:
            NO_PDF_PAGES.add(url)  # loaded, but its HTML links no PDF
        from . import browser
        more = browser.links(url)
        if more:
            SCRIPT_PAGES.add(url)
            return [(h, t) for h, t in more if h.lower().startswith("http")]
    return out


def _year_of(s: str) -> int:
    ys = [int(a) if a else 2000 + int(b) for a, b in _YEAR.findall(s)]
    return max(ys) if ys else 0


def website_docs(pages: list[str], cap: int = 2) -> list[dict]:
    """Transcript / presentation PDFs linked from a company's pages (newest year in the link first, transcripts first)."""
    from urllib.parse import urlparse
    seen, pdfs, todo = set(), {}, [p for p in dict.fromkeys(pages) if p]
    for depth in (0, 1):
        nxt = []
        for p in todo:
            if p in seen:
                continue
            seen.add(p)
            host = urlparse(p).netloc
            for h, t in _page_links(p):
                low = h.lower().split("?")[0]
                if low.endswith(".pdf") and DOC_LINK.search(f"{h} {t}"):
                    pdfs.setdefault(h, {"url": h, "page": p, "title": (t or h.rsplit("/", 1)[-1])[:140],
                                        "kind": "transcript" if re.search(r"transcript|concall|con-call|call", f"{h} {t}", re.I) else "presentation"})
                elif depth == 0 and urlparse(h).netloc == host and IR_PAGE.search(f"{h} {t}") and not low.endswith((".pdf", ".jpg", ".png", ".zip")):
                    nxt.append(h)
        todo = nxt[:3]
    ranked = sorted(pdfs.values(), key=lambda d: (d["kind"] != "transcript", -_year_of(f"{d['url']} {d['title']}")))
    return ranked[:cap]


def doc_text(url: str, ns, kind: str | None = None) -> tuple[str | None, int | None, str]:
    """Text of a filed transcript / presentation. When the filing is only a cover letter, follow its link (up to 3) to the
    real document; returns (text, pages, url the text came from)."""
    txt, pages = _text(url, ns)
    if kind not in ("transcript", "presentation") or not txt or not thin_text(txt):
        return txt, pages, url
    for u in letter_links(url, ns, txt)[:3]:
        t2, p2 = _text(u, ns)
        if not t2 and kind == "transcript":  # a web page holding the transcript (issue log e0edc13baa / cb2dbd83a6)
            t2, p2 = page_text(u), None
        if t2 and not thin_text(t2):
            return t2, p2, u
    return txt, pages, url


def _prefer_docling(url: str, t: str, pages: int | None) -> tuple[str, int | None]:
    """pypdf text that is garbled or too short for its pages (issue log 35ff3a4710 KSCL, 8bc10c30d1 AARON: 1.3k characters
    from 7 pages): docling's text instead once it has read the PDF (docread.plan queues pack documents graded poor)."""
    if quality(t, pages)["grade"] != "poor":
        return t, pages
    from .docread import text_for
    md = text_for(url)
    return (md, pages) if md and len(md.strip()) >= 200 else (t, pages)


def _reread(url: str, ns, f: Path, t: str, pages: int | None) -> str:
    """Poor text cached before pdfplumber was tried (no .via file next to it): read the PDF once more and keep pdfplumber's
    text if it grades better. A failed download leaves the cache as it was, to be tried again next run."""
    try:
        pdf = _pdf_bytes(url, ns)
    except Exception as e:  # noqa: BLE001
        print(f"[packs] {url[-60:]}: {str(e)[:80]}")
        return t
    if not pdf:
        return t
    t, via = better_text(pdf, t, pages)
    f.write_text(t)
    f.with_suffix(".via").write_text(via)
    return t


def _docling_only(url: str, pages: int | None = None) -> tuple[str | None, int | None]:
    from .docread import text_for
    t = text_for(url)
    return (t, pages) if t else (None, None)


def excerpts(text: str) -> list[str]:
    flat = re.sub(r"[ \t]+", " ", text.replace("\r", ""))
    flat = re.sub(r"\n(?!\n)", " ", flat)
    raw = [s.strip() for s in SENT.split(flat) if s.strip()]
    sents = []
    for x in raw:  # re-join splits after abbreviations (Rs. 120, Mr. X, No. 5, approx. 10)
        if sents and ABBR.search(sents[-1]):
            sents[-1] += " " + x
        else:
            sents.append(x)
    keep = set()
    for i, s in enumerate(sents):
        if NUM.search(s) and KEY.search(s) and len(s) < 600:
            keep.update({i - 1, i, i + 1})
    out, chars, run = [], 0, []
    for i in sorted(k for k in keep if 0 <= k < len(sents)):
        if run and i != run[-1] + 1:
            out.append(" ".join(sents[j] for j in run)); run = []
        run.append(i)
    if run:
        out.append(" ".join(sents[j] for j in run))
    res = []
    for x in out:
        if len(res) >= MAX_EXCERPTS or chars + len(x) > MAX_CHARS:
            break
        res.append(x); chars += len(x)
    return res


def notes(text: str) -> list[str]:
    """Verbatim sentences (with one either side) from a results filing that carry a note keyword: one-offs, auditor remarks,
    leases, disputes, fund raises. Code already reads the numbers from XBRL; these are what only the PDF says."""
    flat = re.sub(r"[ \t]+", " ", (text or "").replace("\r", ""))
    flat = re.sub(r"\n(?!\n)", " ", flat)
    sents = [s.strip() for s in SENT.split(flat) if s.strip()]
    keep = set()
    for i, s in enumerate(sents):
        if NOTE.search(s) and 30 < len(s) < 900:
            keep.update({i - 1, i, i + 1})
    out, run, chars = [], [], 0
    for i in sorted(k for k in keep if 0 <= k < len(sents)):
        if run and i != run[-1] + 1:
            out.append(" ".join(sents[j] for j in run)); run = []
        run.append(i)
    if run:
        out.append(" ".join(sents[j] for j in run))
    res = []
    for x in out:
        if chars + len(x) > NOTES_CHARS:
            break
        res.append(x); chars += len(x)
    return res


# an earnings-call outcome letter names "financial results" and so carries the results rule; it holds no statements
# (issue log 0e2a35f14c: GULFOILLUB "The Company has conducted its Earnings Conference Call today ... financial results")
CALL_HELD = re.compile(r"(?:has|have|had) (?:conducted|held|hosted)\b.{0,40}?(?:con\.? ?call|concall|conference call|earnings call|"
                       r"investor call|analyst call|analysts? meet)", re.I)


# A call scheduled "in connection with the financial results" carries the results rule too, and holds no statements
CALL_NOTICE = re.compile(r"(?:is|are|will be) (?:scheduled|to be held|being held|organi[sz]ed)\b.{0,80}?(?:con\.? ?call|concall|"
                         r"conference call|earnings call|investor call|analyst call|analysts? meet|investor meet)|"
                         r"(?:con\.? ?call|concall|conference call|earnings call|investor call|analyst call|analysts? meet|investor meet)"
                         r"\b.{0,40}?(?:is|are|will be) (?:scheduled|to be held|being held)|"
                         r"(?:audio|video) recording|webcast|"
                         # nor is the notice of the board meeting that will consider the results
                         r"\b(?:to|will|shall) consider\b|intimation of (?:the )?board meeting|board meeting intimation|"
                         r"prior intimation", re.I)
# Within one results day the full filing (the board meeting outcome with the statements) comes before the extracts filed
# with it: issue log 472c9f8342 (MANAKSTEEL 14 Nov 2026: "Key Financial Highlights" filed 40 minutes after the outcome, both
# naming the results; the highlights won the tie) and 0e2a35f14c (WAAREEENER 27 Oct 2026: the outcome's subject names only
# the board meeting, the press release filed with it names the results, so no row carried the results rule).
RESULTS_PART = re.compile(r"highlight|press release|media release|presentation|newspaper|publication|extract|summary|"
                          r"snapshot|fact ?sheet", re.I)
FULL_RESULTS = re.compile(r"outcome of (?:the )?board meeting|financial results? for the (?:quarter|period|half|year)|"
                          r"(?:submitted|approved|considered|enclos\w*)\b.{0,120}?financial results", re.I)
# a filing that reports the results approved or submitted is the results, whatever call or next meeting it also announces
BOARD_OUTCOME = re.compile(r"outcome of (?:the )?board meeting", re.I)
FILED = re.compile(r"outcome of (?:the )?board meeting|(?:submitted|approved|enclos\w*)\b.{0,120}?financial results", re.I)
RESULTS_NAMED = re.compile(r"financial results|un-?audited|audited results|limited review", re.I)
OUTCOME = re.compile(r"outcome", re.I)
RESULTS_BATCH_DAYS = 3  # filings this close to the newest results filing belong to the same results


def _results_doc(sym: str, ann_st: dict, today: date, days: int = 150) -> dict | None:
    """Latest results filing (PDF) announced on NSE: source of the notes and the auditor's review report. A letter that
    reports a call held (CALL_HELD) or scheduled (CALL_NOTICE) is not one, even when its text names the results. Among the
    filings of the latest results day(s) the full filing (the board meeting outcome) is chosen over highlights, press
    releases and presentations; a board meeting outcome filed the same day as a filing naming the results counts as the
    results filing even when its own subject names only the meeting."""
    since = str(today - timedelta(days=days))
    pdfs = [(r, f"{r[1] or ''} {r[2] or ''}") for r in (ann_st.get("rows") or {}).get(sym, [])
            if len(r) > 5 and r[3] and r[0] >= since and str(r[3]).lower().endswith(".pdf")]
    pdfs = [(r, s) for r, s in pdfs if not CALL_HELD.search(s) and not (CALL_NOTICE.search(s) and not FILED.search(s))]
    named_days = {r[0] for r, s in pdfs if r[5] == RESULTS_RULE or RESULTS_NAMED.search(s)}
    rows = [(r, s) for r, s in pdfs if r[5] == RESULTS_RULE or (r[0] in named_days and OUTCOME.search(s) and not RESULTS_PART.search(s))]
    if not rows:
        return None
    first = str(date.fromisoformat(max(r[0] for r, _ in rows)) - timedelta(days=RESULTS_BATCH_DAYS))

    def rank(x):
        r, s = x
        part = bool(RESULTS_PART.search(f"{s} {str(r[3]).rsplit('/', 1)[-1]}")) and not BOARD_OUTCOME.search(s)
        return (not part, not part and bool(FULL_RESULTS.search(s)), r[0])
    d, cat, txt, url, *_ = max((x for x in rows if x[0][0] >= first), key=rank)[0]
    return {"kind": "results", "date": d, "title": (txt or cat)[:140], "url": url}


# ---------- First studies without a call (owner, 29 Nov 2026) ----------
# 173 of the 178 first studies of 29 Nov waited for a call transcript or presentation their companies never file (small
# companies that hold no calls). For the quick check only, the latest results filing and the latest annual report stand in
# (pack fields fallback_docs and docs_basis; narrativ/next.py serves the stock on them). Full stories still need a call.
AR_API = "https://www.nseindia.com/api/annual-reports"  # every annual report NSE holds for a stock (nsearchives .../AR_*.pdf)
AR_CACHE = Path("data/source_cache/annual_reports.json")  # {symbol: {at, rows}}: NSE's list, asked again after AR_RECHECK_DAYS
AR_RECHECK_DAYS = 7
AR_DAYS = 550  # an annual report older than this is not the latest one (filed by September for a March year end)
AR_RULE = "Annual report"  # data/doc_rules.json: announcements whose subject names the annual report (or BRSR)
AR_SUBJECT = re.compile(r"annual report", re.I)
# Measured 29 Nov 2026 on 5 first studies: annual reports are 200-310 pages (6-70 MB), 5-27 s to download and read; the
# AGM notice and the contents page come first, so excerpts start at the Management Discussion and Analysis heading.
MDA = re.compile(r"management(?:['’]s)?\s+discussions?\s*(?:and|&)\s*anal\s?ysis", re.I)  # pypdf: "ANAL YSIS"
MDA_AFTER = re.compile(r"econom|industry|overview|outlook", re.I)
AR_SPAN = 200_000
# results / annual-report reads stop at this share of the pack time budget (config.PACK_MINUTES), so the driver hunts served
# after the first studies (narrativ/next.py feed_order) still get their documents; a first study left out waits a day
FALLBACK_SHARE = 0.65
FALLBACK_KINDS = ("results", "annual_report")
_AR: dict = {}
_AR_STATE = {"loaded": False, "dirty": False}


def _ar_store() -> dict:
    if not _AR_STATE["loaded"]:
        _AR_STATE["loaded"] = True
        try:
            _AR.update(json.loads(AR_CACHE.read_text()))
        except (OSError, ValueError):
            pass
    return _AR


def _ar_save() -> None:
    if _AR_STATE["dirty"]:
        AR_CACHE.parent.mkdir(parents=True, exist_ok=True)
        AR_CACHE.write_text(json.dumps(_AR, separators=(",", ":")))
        _AR_STATE["dirty"] = False


def _ar_date(r: dict) -> str | None:
    """Date of a row of NSE's annual-report list: when it was broadcast; older rows carry '-', then 30 Sep of the year it ends."""
    from datetime import datetime
    try:
        return datetime.strptime(str(r.get("broadcast_dttm") or "")[:11].title(), "%d-%b-%Y").date().isoformat()
    except ValueError:
        y = str(r.get("toYr") or "")
        return f"{y}-09-30" if y.isdigit() else None


def nse_annual_reports(sym: str, ns, today: date) -> list[dict]:
    """NSE's annual reports of an NSE stock, newest first: [{date, fy, url}] (the latest 3; cached AR_RECHECK_DAYS days).
    Not reachable: what was stored, asked again next run."""
    if not sym.endswith(".NS"):
        return []
    st = _ar_store()
    c = st.get(sym) or {}
    if str(c.get("at") or "") >= str(today - timedelta(days=AR_RECHECK_DAYS)):
        return c.get("rows") or []
    j = ns.get(AR_API, params={"index": "equities", "symbol": sym.removesuffix(".NS")})
    if not isinstance(j, dict):
        return c.get("rows") or []
    rows = [{"date": d, "fy": f"{r.get('fromYr')}-{r.get('toYr')}", "url": str(r["fileName"])}
            for r in j.get("data") or [] if str(r.get("fileName") or "").startswith("http") and (d := _ar_date(r))]
    rows = sorted(rows, key=lambda r: r["date"], reverse=True)[:3]
    st[sym] = {"at": str(today), "rows": rows}
    _AR_STATE["dirty"] = True
    return rows


def annual_report_doc(sym: str, ann_st: dict, today: date, ns, fetch: bool = True) -> dict | None:
    """The latest annual report (PDF, AR_DAYS): NSE's annual-report list, else an announcement whose subject names it.
    fetch=False: NSE's list only as cached (the packs job's fingerprint asks nothing)."""
    since = str(today - timedelta(days=AR_DAYS))
    listed = nse_annual_reports(sym, ns, today) if fetch else (_ar_store().get(sym) or {}).get("rows") or []
    rows = [r for r in listed if r["date"] >= since]
    r = next((x for x in rows if x["url"].lower().split("?")[0].endswith(".pdf")), None)  # newest listed PDF (some are .zip)
    if r:
        return {"kind": "annual_report", "date": r["date"], "title": f"Annual report {r['fy']} (NSE annual reports)", "url": r["url"]}
    ann = [r for r in (ann_st.get("rows") or {}).get(sym, []) if len(r) > 5 and r[5] == AR_RULE and r[3] and r[0] >= since
           and AR_SUBJECT.search(f"{r[1]} {r[2]}") and str(r[3]).lower().split("?")[0].endswith(".pdf")]
    if not ann:
        return None
    d, cat, txt, url, *_ = max(ann, key=lambda r: r[0])
    return {"kind": "annual_report", "date": d, "title": (txt or cat)[:140], "url": url}


def ar_section(text: str) -> str:
    """The part of an annual report that holds the outlook: AR_SPAN characters from the Management Discussion and Analysis
    heading that opens the section (followed closely by the economy / industry overview; not the contents page near the
    start, nor a mention in the directors' report); the whole text when there is no such heading."""
    for near, heading in ((150, True), (400, False), (2000, False)):  # a heading in capitals first (GEECEE's FY26 report)
        for m in MDA.finditer(text):
            if (m.start() > len(text) * 0.03 and (m.group().isupper() or not heading)
                    and MDA_AFTER.search(text[m.end():m.end() + near])):
                return text[m.start():m.start() + AR_SPAN]
    return text


def _short(ex_: list[str]) -> list[str]:
    """Excerpts cut to SHORT_CHARS (enrich / recheck packs)."""
    cut, n = [], 0
    for x in ex_:
        if n + len(x) > SHORT_CHARS:
            break
        cut.append(x); n += len(x)
    return cut


def fallback_doc(d: dict, ns) -> dict:
    """Read a results filing or annual report for a first study's quick check: forward excerpts (verbatim), and for results
    the notes too."""
    txt, pages = _text(d["url"], ns)
    d["fallback"] = True
    if not txt or len(txt.strip()) <= 200:
        d.update({"has_text": False, "excerpts": [], "note": "no text layer or not reachable: open the PDF yourself"})
        return d
    qd = quality(txt, pages)
    d.update({"has_text": True, "pages": pages, "quality": qd,
              "excerpts": _short(excerpts(ar_section(txt) if d["kind"] == "annual_report" else txt))})
    if d["kind"] == "results":
        d["notes"] = notes(txt)
        d["note"] = "no call or presentation: quick check from this filing and the annual report; tables lose layout: open the PDF to quote a table"
    else:
        d["note"] = ("no call or presentation: quick check from this annual report and the results filing; excerpts start at "
                     "Management Discussion and Analysis: open the PDF for the chairman's message and directors' report")
    if qd["grade"] == "poor":
        d["note"] = "poor text extraction (likely scanned or garbled): open the PDF yourself"
    return d


def doc_basis(docs: list[dict]) -> tuple[int, int, str | None]:
    """-> (readable call transcripts / presentations, readable results / annual-report fallbacks, docs_basis: 'call',
    'results+annual_report', 'results', 'annual_report' or None). Readable: text that does not grade poor."""
    def ok(d):
        return bool(d.get("has_text")) and (d.get("quality") or {}).get("grade") != "poor"
    call = sum(1 for d in docs if d.get("kind") in ("transcript", "presentation") and ok(d))
    fb = [d["kind"] for d in docs if d.get("fallback") and d.get("kind") in FALLBACK_KINDS and ok(d)]
    basis = "call" if call else "+".join(k for k in FALLBACK_KINDS if k in fb) or None
    return call, len(fb), basis


def first_study(q: dict, theses: dict) -> bool:
    """A never-studied stock's item (narrativ/next.py _group): the quick check first."""
    return q.get("pos") == "first_study" or (q.get("task") == "enrich" and q.get("symbol") not in theses)


# ---------- Why the price is down (issue log b7923a00e1, 1 Dec 2026) ----------
# A price-break item asks why the stock fell since its 52-week high close; a "still unknown" answer must list the documents
# read (narrativ/pricebreak.verify). The item carries `filings` only for the stocks of run.py's exchange records (research,
# requests, the top 80 of the funnel) and never `events`, and a pack held only call transcripts and presentations (results
# for reviews, results and annual report for first studies): about 90 packs of 1 Dec 2026 held nothing to read. Its pack
# now also holds the latest results filing and the stock's announcements filed since the fall began.
PB_EVENTS = 30          # announcements in a price-break pack, newest first
PB_DAYS = 365           # the window when the item does not say when the fall began


def price_break(q: dict) -> bool:
    """An item that asks why the price is down: groups price_break / price_break_other, or any item carrying the ask."""
    from .requeue import PB_GROUPS
    return q.get("pos") in PB_GROUPS or bool(q.get("price_break"))


def pb_window(q: dict, today: date) -> str:
    """The day the item's fall began (requeue.pb_since), else PB_DAYS before `today`."""
    from .requeue import pb_since
    return pb_since(q) or str(today - timedelta(days=PB_DAYS))


def pb_events(sym: str, ann_st: dict, rec: dict | None, since: str) -> list[dict]:
    """The stock's announcements filed on or after `since` with a link, newest first (PB_EVENTS): the announcement store
    (every typed row, info included: narrativ/announcements.recent_events) and the stock's memory record (BSE-only stocks,
    stocks the store does not hold)."""
    from . import announcements as ANN
    rows = ANN.recent_events(ann_st, sym, limit=None, info=True) if (ann_st.get("rows") or {}).get(sym) else []
    out, seen = [], set()
    for e in sorted(rows + list((rec or {}).get("events") or []), key=lambda e: str(e.get("date") or ""), reverse=True):
        u = str(e.get("url") or "")
        if not u.startswith("http") or u in seen or str(e.get("date") or "")[:10] < since:
            continue
        seen.add(u)
        out.append({k: e.get(k) for k in ("date", "type", "sev", "text", "category", "url") if e.get(k) is not None})
    return out[:PB_EVENTS]


def _docs_for(sym: str, ann_st: dict, ex: dict, today: date, transcripts: int = 2, days: int = 400) -> list[dict]:
    """Latest 2 call transcripts and the latest investor presentation within `days`: NSE announcements, then exchange filings
    (BSE for BSE-only listings). Companies that hold no calls simply have none."""
    since = str(today - timedelta(days=days))
    cand = []
    for d, cat, txt, url, _g, rule in (ann_st.get("rows") or {}).get(sym, []):
        if rule in DOC_RULES and url and d >= since and not junk_filing({"text": txt or cat, "url": url}):
            cand.append({"kind": "transcript" if rule == "Transcript" else "presentation", "date": d, "title": (txt or cat)[:140], "url": url})
    for x in (ex.get(sym) or {}).get("filings") or []:
        t = str(x.get("text") or "") + " " + str(x.get("category") or "")
        if x.get("url") and (x.get("date") or "") >= since and not junk_filing(x):
            cand.append({"kind": "transcript" if re.search(r"transcript", t, re.I) else "presentation", "date": x.get("date"),
                         "title": str(x.get("text"))[:140], "url": x["url"]})
    d24 = str(today - timedelta(days=730))
    from .announcements import DEV
    for d, cat, txt, url, *_ in (ann_st.get("rows") or {}).get(sym, []):  # G7: statement of deviation / monitoring agency report
        if url and d >= d24 and DEV.search(f"{cat} {txt}"):
            cand.append({"kind": "deviation", "date": d, "title": (txt or cat)[:140], "url": url})
    out, urls = [], set()
    for k, n in (("transcript", transcripts), ("presentation", 1), ("deviation", 2)):
        for c in sorted((c for c in cand if c["kind"] == k), key=lambda c: c["date"] or "", reverse=True):
            if c["url"] in urls or sum(1 for o in out if o["kind"] == k) >= n:
                continue
            urls.add(c["url"])
            out.append(c)
    return out


def _latest_call_docs(call: dict, docs: list, review: bool, time_left: bool) -> dict:
    """Idea 1 + AlphaStreet fallback (owner, 24 Nov 2026): when the pack has no transcript of the latest call from the
    exchange or the company, add AlphaStreet's (labelled), and its AlphaBrief as leads for a review. -> call + in_pack."""
    from .latest_call import EARLY_DAYS, summary
    lo = str(date.fromisoformat(call["results_filed"]) - timedelta(days=EARLY_DAYS))
    have = any(d.get("kind") == "transcript" and d.get("has_text") and str(d.get("date") or "") >= lo for d in docs)
    src = next((x for x in call.get("sources") or [] if x["src"] == "alphastreet"), None)
    out = {**call}
    if src and not have and time_left:
        txt, _ = _text(src["url"], None)
        if txt:
            d = {"kind": "transcript", "date": src["date"], "title": f"{call['quarter']} earnings call (AlphaStreet transcription)",
                 "url": src["url"], "source": "AlphaStreet India: third-party transcription of the call, not the company's own transcript",
                 "has_text": True, "quality": quality(txt, None), "excerpts": excerpts(txt),
                 "note": "quote with this url (the verifier reads the same text); prefer the company's own transcript once it is filed"}
            if review:
                for x in docs:
                    x.pop("full_text", None)  # the latest call gets the whole-call slot
                d["full_text"] = full_transcript(txt)
            attach_reader(d)
            docs.insert(0, d)
            have = True
            out["fallback"] = "alphastreet"
    if review and len(call.get("recent") or []) > 1 and time_left:
        # the previous quarter's call (owner, 24 Nov 2026): AlphaStreet has briefs for the latest call only, so Claude compares
        # quarters from the transcripts; added when no exchange / company transcript within 10 days of that call is in the pack
        prev = call["recent"][1]
        pd_ = date.fromisoformat(prev["date"])
        near = any(d.get("kind") == "transcript" and d.get("has_text") and d.get("date")
                   and abs((date.fromisoformat(str(d["date"])[:10]) - pd_).days) <= 10 for d in docs)
        if not near:
            from .alphastreet import transcript_url
            u = transcript_url(prev["id"])
            txt, _ = _text(u, None)
            if txt:
                docs.append({"kind": "transcript", "date": prev["date"], "title": f"{prev['call']} earnings call (AlphaStreet transcription, previous quarter)",
                             "url": u, "source": "AlphaStreet India: third-party transcription of the call, not the company's own transcript",
                             "has_text": True, "quality": quality(txt, None), "excerpts": excerpts(txt),
                             "note": "previous quarter: compare what management said then with the latest call; quote with this url"})
                out["previous_call"] = prev["call"]
    if review and call.get("recent"):  # AlphaBriefs of the last calls (latest first): how the story moved quarter to quarter
        from .alphastreet import brief
        bs = []
        for c in call["recent"]:
            b = brief(c["id"])
            if b:
                bs.append({**b, "call": c["call"], "date": c["date"]})
        if bs:
            out["brief"] = {"briefs": bs, "use": "AI-written by AlphaStreet: leads only. Confirm anything you use in the transcript and quote it "
                            "verbatim; never copy its numbers. Compare quarters: what management promised before and what it says now"}
    out["in_pack"] = have
    out["summary"] = summary(call) + ("" if have or call["state"] == "missing" else "; not readable here: open the source")
    return out


def quality(text: str, pages: int | None) -> dict:
    """Extraction quality: characters per page and share of letters. Scanned or garbled PDFs score 'poor'."""
    t = text or ""
    n = len(t)
    alpha = sum(ch.isalpha() for ch in t) / n if n else 0
    cpp = n / pages if pages else None
    bad = garbled(t)
    grade = ("poor" if (cpp is not None and cpp < 300) or alpha < 0.55 or bad
             else "weak" if (cpp is not None and cpp < 900) or alpha < 0.65 else "good")
    return {"grade": grade, "chars_per_page": round(cpp) if cpp else None, "letters_pct": round(alpha * 100)} | ({"garbled": bad} if bad else {})


def garbled(text: str | None) -> str | None:
    """Text cut into fragments mid-word, or words run together: why, or None (issue log 35ff3a4710, 29 Nov 2026: KSCL's Q2
    transcript gave 'major growth se', 'es growth, we h': 44% of its words had 1-2 letters, 21-25% in normal transcripts)."""
    toks = re.findall(r"[A-Za-z]+", text or "")
    if len(toks) < 200:
        return None
    if sum(len(x) <= 2 for x in toks) / len(toks) > 0.35:
        return "broken words"
    if sum(len(x) for x in toks if len(x) >= 20) / sum(map(len, toks)) > 0.05:
        return "missing spaces"
    return None


# pdfplumber (MIT) where pypdf fails on a PDF that has a text layer. Measured 29 Nov 2026 on 10 exchange filings: KSCL's Q2
# transcript (pypdf: 44% of words 1-2 letters, 'major growth s e') reads cleanly; EMAMILTD's results (pypdf pads table rows
# with spaces: 51% letters) grade good. Two settings matter: dedupe_chars() (KSCL's text is laid twice, slightly offset:
# without it 'Rs. 1225.44 crores' for Rs. 125.44) and x_tolerance=1.5 (VADILALIND's results ran words together at the
# default 3). Cost 0.2-0.6 s a page (1.8 on one dense results PDF), so only poor pypdf text is read again, capped in pages.
GRADES = {"poor": 0, "weak": 1, "good": 2}
PLUMBER_MAX_PAGES = 150


def plumber_text(pdf: bytes) -> str | None:
    """pdfplumber's text of the PDF; None when pdfplumber is not installed, the PDF is too long, or it cannot be read."""
    try:
        import logging

        import pdfplumber
    except ImportError:
        return None
    logging.getLogger("pdfminer").setLevel(logging.ERROR)  # font warnings on most filings
    try:
        with pdfplumber.open(io.BytesIO(pdf)) as doc:
            if len(doc.pages) > PLUMBER_MAX_PAGES:
                return None
            return "\n".join((p.dedupe_chars().extract_text(x_tolerance=1.5) or "") for p in doc.pages)
    except Exception as e:  # noqa: BLE001
        print(f"[packs] pdfplumber: {type(e).__name__}: {str(e)[:80]}")
        return None


def better_text(pdf: bytes, text: str, pages: int | None) -> tuple[str, str]:
    """pypdf text graded poor (garbled, or too short or too sparse for its pages) from a PDF with a text layer: pdfplumber's
    text instead when it grades better. Scanned PDFs (no text layer) are left to OCR (narrativ/docread.py).
    -> (text, extractor: 'pypdf' or 'pdfplumber')."""
    if len(text.strip()) < 200 or quality(text, pages)["grade"] != "poor":
        return text, "pypdf"
    alt = plumber_text(pdf)
    if alt and GRADES[quality(alt, pages)["grade"]] > GRADES["poor"]:
        return alt, "pdfplumber"
    return text, "pypdf"


QA = re.compile(r"question[- ]and[- ]answer|q\s*&\s*a session|first question|open the floor for questions|we will now begin the question", re.I)


def full_transcript(text: str, cap: int = 24_000) -> dict:
    """Cleaned text split into management remarks and the Q&A (where the split can be found). The Q&A gets two thirds:
    analysts' questions show what the market doubts; the opening remarks repeat the presentation."""
    t = re.sub(r"[ \t]+", " ", (text or "").replace("\r", ""))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    m = QA.search(t)
    rem, qa = (t[:m.start()], t[m.start():]) if m else (t, "")
    q_cap = cap * 2 // 3 if qa else 0
    return {"remarks": rem[: cap - q_cap], "qa": qa[:q_cap], "truncated": len(t) > cap,
            "note": "shortened: open the PDF (url) for anything not here"}


# Numbers code reads straight from the company's XBRL filing (exact tagged values): Claude does not re-check these.
MACHINE = {"revenue_ttm_cr": "Revenue, last 4 quarters", "pat_ttm_cr": "Profit, last 4 quarters", "equity_cr": "Equity",
           "mcap_cr": "Share count x price (market cap)"}


def machine_checks(Mx: dict) -> tuple[list[dict], list[str]]:
    """-> (numbers read by code from the XBRL filing, what Claude must still check by hand)."""
    mc, need = [], ["Total debt including lease liabilities: read the balance sheet in the results PDF (code has missed "
                    "lease liabilities for some companies, e.g. BANCOINDIA in Nov 2026). Record it as an audit check with "
                    "\"rule\": \"debt_leases\" (RULES.md R7: a pass without it stays at verification pending)"]
    for k, name in MACHINE.items():
        m = Mx.get(k)
        if isinstance(m, dict) and m.get("v") is not None and "NSE filing" in str(m.get("src") or ""):
            mc.append({"field": k, "name": name, "value": m["v"], "source": m.get("src"), "url": m.get("url"), "by": "code, from the XBRL filing"})
        elif isinstance(m, dict) and m.get("v") is not None:
            need.append(f"{name} ({k}): source is '{m.get('src')}', not the NSE XBRL filing: check it against the filing")
    oi = Mx.get("other_income_pct_pbt")
    if isinstance(oi, dict) and (oi.get("v") or 0) > 25:
        need.append(f"Other income is {oi['v']:.0f}% of pre-tax profit (Buy gate R2 needs ≤ 25%): is it recurring (e.g. JV profit)? "
                    "If yes, quote it in other_income_recurring")
    need.append("Related-party purchases and sales as % of turnover, quoted where disclosed (RULES.md R7): audit.related_party "
                "{status: quoted, text, quote, source} or {status: 'not disclosed', checked, source}")
    for k in ("cash_cr", "borrowings_cr"):
        m = Mx.get(k)
        if isinstance(m, dict) and m.get("v") is not None and "NSE filing" not in str(m.get("src") or ""):
            need.append(f"{k}: source is '{m.get('src')}': check it against the filing")
    return mc, need


_BSE_CODES: dict = {}


def _no_link(sym: str, value: str) -> str:
    """Where to find a flagged filing that came with no attachment link (issue log 2626cc8427, 28 Nov 2026)."""
    if not _BSE_CODES:
        try:
            _BSE_CODES.update(json.loads(Path("data/bse_codes.json").read_text()))
        except (OSError, ValueError):
            _BSE_CODES["_"] = ""
    d = str(value or "")[:10]
    if sym.endswith(".BO") and _BSE_CODES.get(sym):
        return f"no attachment link: open the company's BSE announcements (scrip {_BSE_CODES[sym]}) dated {d}"
    return f"no attachment link: open the company's exchange announcements dated {d}"


def build(queue: list[dict], today: date, ann_st: dict, ex: dict, dec: dict, ev: dict, mx: dict, annc: dict, theses: dict,
          mem: dict, val, aflags: dict | None = None, max_minutes: float = 12, calls: dict | None = None,
          sites: dict | None = None, blocked: set | None = None, prune: bool = True, stamp: dict | None = None,
          job: bool = False) -> dict:
    """calls: {symbol: narrativ.latest_call.latest_call(...)}: the latest earnings call and where it is available.
    prune: delete the packs of stocks not in `queue`. stamp: {symbol: fields added to its pack} (the packs job: built,
    data_date, fingerprint; the fingerprint is left out when the documents were not all looked for). job: the research
    packs job (`run_job`): items past the time budget are not written (their old pack stays), and an item that fails gets
    a light pack with the error instead of stopping the job."""
    from .filings import NSESession
    OUT.mkdir(parents=True, exist_ok=True)
    if prune:
        want = {q["symbol"] for q in queue}
        for f in OUT.glob("*.json"):
            if f.stem not in want:
                f.unlink()
    ns, t0, n_docs, n_ok = None, time.time(), 0, 0
    ir = {"tried": 0, "found": 0}
    fb = {"tried": 0, "used": 0}  # first studies without a call: results / annual report looked for, and readable

    def one(q):
        nonlocal ns, n_docs, n_ok
        s = q["symbol"]
        L = (ev.get(s) or {}).get("L") or {}
        gaps = [{"level": k, "id": i["id"], "name": i["n"], "note": i.get("note")} for k, lv in L.items() for i in lv.get("items", [])
                if i.get("m") is None and (i.get("note") in ("needs research", "no order book quoted", "source not connected yet") or k == "out")]
        flags = [{"id": k, "value": v[1], "url": v[3]} | ({} if v[3] else {"where": _no_link(s, v[1])})
                 for k, v in (annc.get(s) or {}).items()
                 if v and v[0] == 1 and k in ("A2", "A4", "A5", "G1", "G2", "G3", "G4")
                 and k not in ((theses.get(s) or {}).get("flag_reviews") or {})]
        docs, thin = [], []
        review = q.get("task") in ("audit", "review") or bool(q.get("requested"))
        pbk = price_break(q)  # why the price is down: its results filing too (b7923a00e1)
        checked = time.time() - t0 < max_minutes * 60  # documents looked for (else the time budget ran out first)
        if checked:
            rd = _results_doc(s, ann_st, today) if review or pbk else None
            if rd:
                ns = ns or NSESession()
                txt, pages = _text(rd["url"], ns)
                n_docs += 1
                if txt and len(txt.strip()) > 200:
                    n_ok += 1
                    rd.update({"has_text": True, "pages": pages, "quality": quality(txt, pages), "notes": notes(txt),
                               "note": "notes and auditor's report sentences, verbatim; numbers in tables lose layout: open the PDF to quote a table"})
                else:
                    rd.update({"has_text": False, "notes": [], "note": "no text layer or not reachable: open the PDF yourself"})
                docs.append(rd)
            for d in _docs_for(s, ann_st, ex, today):
                ns = ns or NSESession()
                f0 = _FETCHES[0]
                txt, pages, src = doc_text(d["url"], ns, d["kind"])
                n_docs += 1
                if src != d["url"]:  # the filing was a cover letter: the document is on the company's website
                    d.update({"filing": d["url"], "url": src,
                              "source_note": "the exchange filing is a cover letter; this is the document it links to: quote with this url"})
                if txt and d["kind"] in ("transcript", "presentation") and thin_text(txt):
                    links = letter_links(d["url"], ns, txt)
                    thin.append({"date": d.get("date"), "title": d.get("title"), "url": d["url"],
                                 "why": "cover letter / audio link / intimation only: not a new document"
                                 + ("; it points to the links below (not a PDF we could read): open them if the document matters" if links else ""),
                                 **({"links": links} if links else {})})
                    continue
                if txt and len(txt.strip()) > 200:
                    n_ok += 1
                    qd = quality(txt, pages)
                    ex_ = excerpts(txt)
                    if not review:  # enrich / recheck: about half the excerpt text
                        ex_ = _short(ex_)
                    d.update({"has_text": True, "pages": pages, "quality": qd, "excerpts": ex_})
                    if d["kind"] == "transcript" and review and not any("full_text" in x for x in docs):
                        d["full_text"] = full_transcript(txt)  # whole call: context, tone and analysts' questions
                    if d["kind"] == "presentation":
                        d["note"] = "tables lose their layout in text: open the PDF before quoting any table number"
                    _docling(d)
                    attach_reader(d)
                    if qd["grade"] == "poor":
                        d["note"] = ("poor text extraction (likely scanned or garbled): open the PDF yourself; the docling job reads "
                                     "it after the daily run and the next pack uses that text")  # issue log 35ff3a4710
                else:
                    d.update({"has_text": False, "excerpts": [], "note": "no text layer or not reachable: open the PDF yourself or skip"})
                docs.append(d)
                if _FETCHES[0] != f0:
                    time.sleep(0.4)
        # no readable call transcript from the exchange: look on the company's own investor pages (letter links, then its website)
        web = [u for t in thin for u in t.get("links") or [] if not u.lower().split("?")[0].endswith(".pdf")] + [(sites or {}).get(s)]
        if (checked and any(web) and not any(d.get("kind") == "transcript" and d.get("has_text") for d in docs)
                and (ir["tried"] < IR_PER_DAY or s in (blocked or ())) and time.time() - t0 < max_minutes * 60):
            ir["tried"] += 1
            have = {d.get("url") for d in docs}
            for w in website_docs([u for u in web if u]):
                if w["url"] in have:
                    continue
                ns = ns or NSESession()
                txt, pages, _src = doc_text(w["url"], ns, w["kind"])
                n_docs += 1
                if not txt or len(txt.strip()) <= 200 or thin_text(txt):
                    continue
                n_ok += 1
                ex_ = excerpts(txt)
                if not review:
                    ex_ = _short(ex_)
                d = {"kind": w["kind"], "date": None, "title": w["title"], "url": w["url"], "has_text": True, "pages": pages,
                     "quality": quality(txt, pages), "excerpts": ex_, "website_page": w["page"],
                     "source_note": "found on the company's investor page (not filed on the exchange): quote with this url; check the "
                                    "quarter in the document itself"}
                if d["kind"] == "transcript" and review and not any("full_text" in x for x in docs):
                    d["full_text"] = full_transcript(txt)
                docs.append(d)
                ir["found"] += 1
        call = (calls or {}).get(s)
        if call:
            call = _latest_call_docs(call, docs, review, time.time() - t0 < max_minutes * 60)
        # a first study with no readable call or presentation: its latest results filing and annual report (owner, 29 Nov 2026)
        fb_checked = None
        if checked and first_study(q, theses) and not doc_basis(docs)[0]:
            fb_checked = time.time() - t0 < max_minutes * 60 * FALLBACK_SHARE
            if fb_checked:
                ns = ns or NSESession()
                fb["tried"] += 1
                for d in (_results_doc(s, ann_st, today), annual_report_doc(s, ann_st, today, ns)):
                    if not d or d["url"] in {x.get("url") for x in docs}:
                        continue
                    f0 = _FETCHES[0]
                    docs.append(fallback_doc(d, ns))
                    n_docs += 1
                    n_ok += bool(d.get("has_text"))
                    if _FETCHES[0] != f0:
                        time.sleep(0.4)
        Mx = mx.get(s) or {}
        nums = {k: val(Mx, k) for k in ("price", "mcap_cr", "revenue_ttm_cr", "pat_ttm_cr", "pe", "ev_ebitda", "roce_pct", "rev_yoy_pct",
                                         "rev_cagr_3y_pct", "ebitda_margin_pct", "de", "promoter_pct")}
        th = theses.get(s) or {}
        pack = {"symbol": s, "date": str(today), "task": q.get("task"), "reason": q.get("reason"), "decision": dec.get(s),
                "broker_targets_wanted": q.get("task") in ("audit", "review", "enrich") and ((dec.get(s) or {}).get("d") in ("Buy", "Strong Buy") or bool((dec.get(s) or {}).get("candidate"))),
                "dossier": f"docs/data/fin/{s}.json", "chart": f"docs/data/charts/{s}.json",
                "broker_targets_have": [{k: b.get(k) for k in ("broker", "target", "date")} for b in (theses.get(s) or {}).get("broker_targets") or []],
                "levels": {k: lv.get("name") for k, lv in L.items()}, "numbers": {k: v for k, v in nums.items() if v is not None},
                "gaps": gaps, "documents": docs, "flags_to_review": flags,
                "open_promises": [{"id": p.get("id"), "promise": p.get("promise"), "due": p.get("due"), "status": p.get("status")}
                                  for p in th.get("promises", []) if p.get("status") in ("pending", "raised", "unverified")],
                "checkpoints": [c for c in (mem.get(s) or {}).get("checkpoints", []) if c.get("status") in ("open", "due")][:8],
                "events": q.get("events") or [], "filings": q.get("filings") or (ex.get(s) or {}).get("filings") or []}
        if pbk and not pack["events"]:  # why the price is down: what the stock filed since the fall began (b7923a00e1)
            pack["events"] = pb_events(s, ann_st, mem.get(s), pb_window(q, today))
        if call:
            pack["latest_call"] = {k: v for k, v in call.items() if k != "brief"}
            if call.get("brief") and review:
                pass  # AlphaStreet briefs removed (owner, 28 Nov 2026)
        pack["docs_checked"] = checked  # live feed (narrativ/next.py): readable call / presentation text, or not looked for yet
        # readable_docs: call transcripts / presentations; fallback_docs: a first study's results filing / annual report
        pack["readable_docs"], pack["fallback_docs"], pack["docs_basis"] = doc_basis(docs)
        if fb_checked is not None:
            pack["fallback_checked"] = fb_checked  # False: the time budget ran out first; looked for in the next daily run
        if pack["docs_basis"] not in (None, "call"):
            fb["used"] += 1
        if thin:
            pack["thin_documents"] = thin
        if q.get("overdue"):  # kill switches / must-go-right items / promises past due: resolve each with filed evidence (or say none is filed)
            pack["overdue"] = q["overdue"]
        if q.get("scan_gaps"):  # scan items with no quote / source / due date
            pack["scan_gaps"] = q["scan_gaps"]
        if not any(d.get("kind") == "transcript" for d in docs):
            pack["no_call_note"] = "No call transcript in the last 400 days (the company may not hold calls): work from results filings, presentations and announcements"
        if pack["docs_basis"] not in (None, "call"):
            pack["no_call_note"] = ("No readable call transcript or presentation in the last 400 days: do the quick check from the "
                                    "results filing and annual report in `documents` (docs_basis; tasks/catalyst.md first study)")
        # every pack carries the numbers, machine checks and Claude's checklist (small): a task can be turned into a full review
        # at any time (owner request, one-off override) without the checks going missing; documents stay task-sized
        # everything the app claims, with formula, inputs and source, for an independent check
        keys = ("mcap_cr", "revenue_ttm_cr", "pat_ttm_cr", "ebitda_margin_pct", "pe", "ev_ebitda", "roce_pct", "roe_pct", "de",
                "net_debt_ebitda", "interest_cover", "rev_yoy_pct", "pat_yoy_pct", "rev_cagr_3y_pct", "pat_cagr_3y_pct", "cfo_to_ebitda_pct",
                "receivable_days", "equity_cr")
        pack["app_numbers"] = {k: {"value": Mx[k].get("v"), "formula": Mx[k].get("f"), "inputs": Mx[k].get("in"), "source": Mx[k].get("src"),
                                   "url": Mx[k].get("url")} for k in keys if isinstance(Mx.get(k), dict)}
        pack["app_basis"] = {k: Mx.get(k) for k in ("basis", "last_quarter", "bs_date", "filed", "kind")}
        pack["consistency_flags"] = (aflags or {}).get(s) or []
        from .funnel import audit_flag_items
        ids = audit_flag_items(Mx, (ev.get(s) or {}).get("lender"))  # the same flags, with the id audit.flag_notes[].flag names
        pack["consistency_flag_ids"] = [{"flag": i, "text": t} for i, t in ids]
        mc, need = machine_checks(Mx)
        pack["machine_checked"] = mc
        pack["claude_checks"] = need + [f"consistency flag [{i}]: {t} (explain it in audit.flag_notes with flag '{i}', note, quote, source)"
                                        for i, t in ids]
        if not s.endswith(".NS"):
            pack["claude_checks"].append("BSE-only stock: code has no shareholding or insider-trading data (R5, T14 promoter buying, "
                                         "T15 not evaluated). Say what you checked instead in audit.bse_only_note {text, source}")
        pack["decision_reasons"] = (dec.get(s) or {}).get("why")
        # RULES.md R8 (owner, 27 Nov 2026): what the research record still lacks before a pass is a verification
        from .funnel import research_missing
        pack["complete_record"] = research_missing(theses.get(s)) or ["complete: keep it current"]
        x = dict((stamp or {}).get(s) or {})
        if not checked or fb_checked is False:
            x.pop("fingerprint", None)  # documents not all looked for: built again by the next run
        pack.update(x)
        write_if_changed(OUT / f"{s}.json", json.dumps(pack, ensure_ascii=False, indent=0, default=str))
    written, not_reached, failed = [], 0, {}
    for q in queue:
        if job and time.time() - t0 >= max_minutes * 60:
            not_reached += 1
            continue
        if not job:
            one(q)
            continue
        try:
            one(q)
            written.append(q["symbol"])
        except Exception as e:  # noqa: BLE001
            failed[q["symbol"]] = f"{type(e).__name__}: {str(e)[:120]}"
            print(f"[packs] {q['symbol']}: {failed[q['symbol']]}")
            from .requeue import light_pack
            lp = light_pack(q["symbol"], q, theses, theses)
            lp.update({k: v for k, v in ((stamp or {}).get(q["symbol"]) or {}).items() if k != "fingerprint"})
            lp["error"] = f"the pack could not be built ({failed[q['symbol']]}): the next packs run tries again"
            write_if_changed(OUT / f"{q['symbol']}.json", json.dumps(lp, ensure_ascii=False, indent=0, default=str))
    _ar_save()
    print(f"[packs] {len(queue)} packs, {n_docs} documents ({n_ok} with text), company websites tried {ir['tried']}, "
          f"documents found there {ir['found']}, first studies without a call: results / annual report looked for {fb['tried']}, "
          f"readable {fb['used']}, {time.time() - t0:.0f}s")
    return {"packs": len(queue), "docs": n_docs, "with_text": n_ok, "website_tried": ir["tried"], "website_found": ir["found"],
            "fallback_tried": fb["tried"], "fallback_used": fb["used"], "written": written, "not_reached": not_reached,
            "failed": failed}


# ---------- Reading pipeline (narrativ/reader.py): stage 1 Flash-Lite, stage 2 Flash, stage 3 Claude ----------
READER = Path("data/reader")
READER_NOTE = ("Found by a free model ({model}, read {read}). Each quote is verified word for word in this document by code; `text` is the model's "
               "summary (`text_not_in_quote` lists numbers it added from elsewhere). Not evidence until you confirm it in context: conditions, later withdrawal, management not "
               "analyst, materiality. Confirmed rows go into drivers/promises with the same quote; then check the Q&A for anything missed.")
LX_NOTE = (" The last {n} row(s) have source \"langextract\": a second free read ({model} through google/langextract) found them and "
           "the first did not; same quote check, and a due date only where the quote states the period.")
OR_NOTE = (" {n} row(s) have source \"openrouter\": a third free read ({model}) found them and the reads before did not; same "
           "quote check.")


def _docling(d: dict) -> None:
    """Layout-aware text from narrativ/docread.py: tables of a presentation, or the OCR flag of a scanned document."""
    from .docread import meta, tables, text_for
    md, m = text_for(d.get("url") or ""), meta(d.get("url") or "")
    if not md:
        return
    if m.get("ocr"):
        d["ocr"] = True
        d["note"] = (f"scanned PDF read by OCR ({m.get('engine') or 'docling'}): quotes are verbatim to the OCR text; check "
                     "numbers against the PDF image before relying on them")
    tb = tables(md)
    if tb:
        d["tables"] = tb
        if d.get("kind") == "presentation":
            d["note"] = ("`tables` are the presentation's tables with rows and columns kept (docling); quote table rows from "
                         "them (the verifier accepts them)")


def reader_store() -> dict:
    f = READER / "store.json"
    return json.loads(f.read_text()) if f.exists() else {}


_STORE: dict | None = None


def attach_reader(d: dict, store: dict | None = None) -> bool:
    """Add the best reader's verified rows to a pack document (Flash over Flash-Lite). Returns True if rows were attached."""
    global _STORE
    if store is None:
        if _STORE is None:
            _STORE = reader_store()
        store = _STORE
    e = store.get(d.get("filing") or d.get("url") or "") or {}  # the reader keys a followed cover letter by the filing url
    for m in ("flash", "lite", "or"):
        r = e.get(m) or {}
        if "rows" in r:
            # lanes E (langextract) and F (OpenRouter): rows the best lane did not find, after its own
            from .reader import extras
            extra, n = extras(e, r["rows"])
            d["reader"] = {"model": r.get("model"), "read": r.get("at"), "rows": r["rows"] + extra,
                           "note": READER_NOTE.format(model=r.get("model"), read=r.get("at"))}
            if n.get("lx"):
                lx = e.get("lx") or {}
                d["reader"]["langextract"] = {"model": lx.get("model"), "read": lx.get("at"), "rows": n["lx"]}
                d["reader"]["note"] += LX_NOTE.format(n=n["lx"], model=lx.get("model"))
            if n.get("or"):
                o = e.get("or") or {}
                d["reader"]["openrouter"] = {"model": o.get("model"), "read": o.get("at"), "rows": n["or"]}
                d["reader"]["note"] += OR_NOTE.format(n=n["or"], model=o.get("model"))
            return True
    return False


def doc_index(syms, ann_st: dict, ex: dict, today: date, rank_of: dict, queue: list[dict]) -> int:
    """data/reader/docs.json: the latest call transcript and investor presentation (400 days) of every scored stock, with its
    readiness rank and today's Claude task, for the reader (no downloads here)."""
    task = {q["symbol"]: q.get("task") for q in queue}
    rows = []
    for s in syms:
        for d in _docs_for(s, ann_st, ex, today, transcripts=1):
            if d["kind"] in ("transcript", "presentation") and str(d.get("url") or "").lower().endswith(".pdf"):
                rows.append({"s": s, "rk": rank_of.get(s), "task": task.get(s), "kind": d["kind"], "date": d["date"], "url": d["url"]})
    READER.mkdir(parents=True, exist_ok=True)
    (READER / "docs.json").write_text(json.dumps({"date": str(today), "docs": rows}, ensure_ascii=False, indent=0))
    print(f"[packs] reader index: {len(rows)} documents, {len({r['s'] for r in rows})} stocks")
    return len(rows)


# ---------- Research packs job (owner, 30 Nov 2026: "yes we can do 1 2 3") ----------
# python3 -m narrativ.packs build [--force] [--minutes M] (packs.yml): after every daily run (workflow_run), after
# republish.yml when the refill or the re-sort added items with no pack from this job (data/packs_trigger.json, written by
# narrativ/requeue.py and the queue-only rebuild), and by hand. The daily run builds no packs since 30 Nov 2026 (its stage
# "research packs" took 26 to 477 s); it writes a light pack (narrativ/requeue.light_pack) for an item that has none.
# Inputs: the saved results of the last daily build (docs/data/fin/<symbol>.json: metrics, levels, decision, audit flags,
# website; data/queue_state.json.gz: exchange filings and subject-line red flags; queue.json / backlog.json), the research
# and memory on disk, the announcement store of the sources cache and the documents already read (doctext cache, docling).
PACK_VERSION = 1   # raise when the pack code changes what a pack holds: every pack is built again
PACK_MAX_DAYS = 7  # a pack is built again at least weekly, whatever its fingerprint
IST = timezone(timedelta(hours=5, minutes=30))


def _jload(p: Path, default):
    try:
        return json.loads(p.read_text()) if p.exists() else default
    except ValueError:
        return default


def select(queue: dict, backlog: dict, theses: dict, today: str, n: int | None = None) -> list[dict]:
    """The items the research runs can be served, one per stock, in the feed's serve order (narrativ/next.py feed_order):
    every review item and the first `n` others (config.PACKS_SERVE_N). Left out: promise history (no pack: the item lists
    the past calls) and stocks worked since the daily run (the feed skips them; next.ladder)."""
    from . import config
    from .next import REVIEW_TASKS, feed_order
    n = config.PACKS_SERVE_N if n is None else n
    qd = str(queue.get("date") or "")[:10]
    items = list(queue.get("items") or [])
    nq = len(items)
    if str(backlog.get("date") or "")[:10] == qd:
        items += list(backlog.get("items") or [])
    keep = []
    for i, it in enumerate(items):
        s = it.get("symbol")
        if not s or it.get("task") == "promise_history":
            continue
        u = str((theses.get(s) or {}).get("updated") or "")[:10]
        if u and (u == today or (i >= nq and u >= qd)):
            continue
        keep.append(it)
    out, seen, others = [], set(), 0
    for it in feed_order(keep):
        if it["symbol"] in seen:
            continue
        if it.get("task") not in REVIEW_TASKS:
            if others >= n:
                continue
            others += 1
        seen.add(it["symbol"])
        out.append(it)
    return out


def wanted(queue: dict, backlog: dict, theses: dict, today: str | None = None) -> list[str]:
    """Selected stocks (`select`) with no pack from this job yet: none, a light pack (refill, re-sort, daily run) or a
    pack the daily run built before the job existed (no `built`)."""
    today = today or str(datetime.now(IST).date())
    out = []
    for it in select(queue, backlog, theses, today):
        pk = _jload(OUT / f"{it['symbol']}.json", None)
        if not pk or not pk.get("built"):
            out.append(it["symbol"])
    return out


_NUMS = re.compile(r"[-+]?\d[\d,.]*%?")


def fingerprint(q: dict, ann_st: dict, ex: dict, today: date, Mx: dict, dec: dict, L: dict, theses: dict, docling: dict) -> str:
    """What changes a pack's content: the documents it would read (kind, url, date, and the docling text's date and size),
    the filed quarter, the decision, the levels, the item's task, group and reason (numbers left out: days late and
    priorities move every day), the research's `updated` date and PACK_VERSION. A pack whose fingerprint is unchanged and
    that is under PACK_MAX_DAYS old is not built again."""
    s = q["symbol"]
    docs: list[dict | None] = list(_docs_for(s, ann_st, ex, today))
    if q.get("task") in ("audit", "review") or q.get("requested"):
        docs.append(_results_doc(s, ann_st, today))
    if first_study(q, theses):
        docs += [_results_doc(s, ann_st, today), annual_report_doc(s, ann_st, today, None, fetch=False)]
    if price_break(q):  # its results filing; its announcements since the fall began are in `pb_events` below
        docs.append(_results_doc(s, ann_st, today))
    key = {"v": PACK_VERSION, "task": q.get("task"), "group": q.get("pos"), "requested": bool(q.get("requested")),
           "reason": _NUMS.sub("#", str(q.get("reason") or "")),
           "docs": [[d.get("kind"), d.get("url"), d.get("date"), (docling.get(d.get("url")) or {}).get("at"),
                     (docling.get(d.get("url")) or {}).get("chars")] for d in docs if d],
           "quarter": Mx.get("last_quarter"), "filed": Mx.get("filed"),
           "decision": [dec.get("d"), dec.get("candidate"), dec.get("verified"), dec.get("incomplete"),
                        [str(g)[:2] for g in dec.get("gates") or []]],
           "levels": {k: (lv or {}).get("name") for k, lv in (L or {}).items()},
           "research": str((theses.get(s) or {}).get("updated") or "")}
    if price_break(q):
        key["pb_events"] = [e["url"] for e in pb_events(s, ann_st, None, pb_window(q, today))]
    return hashlib.sha1(json.dumps(key, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:16]


def run_job(now: datetime | None = None, force: bool = False, minutes: float | None = None, n: int | None = None) -> dict:
    """Build the packs of the selected items whose fingerprint changed, that are PACK_MAX_DAYS old, or that have none from
    this job; delete the packs of stocks in neither queue.json nor backlog.json. -> {selected, built, skipped, not_reached,
    failed, removed, seconds, ...}."""
    from . import announcements as ANN
    from . import config
    from . import latest_call as LC
    from . import memory as M
    from . import metrics as MX
    from . import queuebuild as QB
    from .blocked import live
    from .docread import INDEX
    t0 = time.time()
    now = (now or datetime.now(IST)).astimezone(IST)
    queue, backlog = _jload(Path("docs/data/queue.json"), {}), _jload(Path("docs/data/backlog.json"), {})
    qd = str(queue.get("date") or "")[:10]
    if not qd:
        print("[packs] no queue.json: nothing to build")
        return {"selected": 0}
    today = date.fromisoformat(qd)
    raw, research = _jload(Path("docs/data/theses.json"), {}), _jload(Path("docs/data/research.json"), {})
    st = QB.load() or {}
    sel = select(queue, backlog, raw, str(now.date()), n)
    try:
        ann_st = ANN._load()
    except Exception as e:  # noqa: BLE001
        print(f"[packs] announcement store: {type(e).__name__}: {e}")
        ann_st = {}
    if not (ann_st or {}).get("rows"):  # the Actions cache was evicted: the durable copy in R2
        try:
            from . import dbsync
            dbsync.restore_caches(only={str(ANN.STORE)})
            ann_st = ANN._load()
        except Exception as e:  # noqa: BLE001
            print(f"[packs] announcement store not restored: {type(e).__name__}: {e}")
    if not (ann_st or {}).get("rows"):
        print("[packs] no announcement store: documents from the exchange filings of the daily build only")
        ann_st = {}
    syms = [it["symbol"] for it in sel]
    fins = {s: _jload(Path("docs/data/fin") / f"{s}.json", {}) for s in syms}
    sf = st.get("filings") or {}
    ex = {s: {"filings": sf.get(s) or ((fins[s].get("stock") or {}).get("exchange") or {}).get("filings") or []} for s in syms}
    dec = {s: fins[s].get("decision") or {} for s in syms}
    ev = {s: {"L": fins[s].get("levels") or {}, "lender": (fins[s].get("stock") or {}).get("lender")} for s in syms}
    mx = {s: fins[s].get("metrics") or {} for s in syms}
    docling = _jload(INDEX, {})
    todo, stamp, skipped = [], {}, 0
    built_at = now.isoformat(timespec="minutes")
    for it in sel:
        s = it["symbol"]
        fp = fingerprint(it, ann_st, ex, today, mx[s], dec[s], ev[s]["L"], raw, docling)
        old = _jload(OUT / f"{s}.json", None) or {}
        try:
            age = (now.date() - date.fromisoformat(str(old.get("built"))[:10])).days
        except ValueError:
            age = None
        if not force and not old.get("light") and old.get("fingerprint") == fp and age is not None and age < PACK_MAX_DAYS:
            skipped += 1
            continue
        todo.append(it)
        stamp[s] = {"built": built_at, "data_date": qd, "fingerprint": fp}
    calls = {}
    for it in todo:  # every pack says whether the latest call is in it (idea 1)
        s = it["symbol"]
        try:
            calls[s] = LC.latest_call(s, mx[s].get("last_quarter"), mx[s].get("filed"), ann_st, ex, today, None)
        except Exception as e:  # noqa: BLE001
            print(f"[calls] {s}: {type(e).__name__}: {e}")
    res = build(todo, today, ann_st, ex, dec, ev, mx, st.get("annc") or {}, QB.verified_view(raw, research, st),
                {it["symbol"]: M.load(it["symbol"]) or {} for it in todo}, MX.val,
                {s: fins[s].get("audit_flags") or [] for s in syms}, max_minutes=config.PACK_MINUTES if minutes is None else minutes, calls=calls,
                sites={s: (fins[s].get("stock") or {}).get("website") for s in syms}, blocked=live(raw, now.date()),
                prune=False, stamp=stamp, job=True)
    keep = {x.get("symbol") for x in (queue.get("items") or []) + (backlog.get("items") or [])}
    removed = 0
    for f in OUT.glob("*.json"):
        if f.stem not in keep:
            f.unlink()
            removed += 1
    rep = {"data_date": qd, "selected": len(sel), "built": len(res["written"]), "skipped": skipped,
           "not_reached": res["not_reached"], "failed": len(res["failed"]), "removed": removed, "documents": res["docs"],
           "with_text": res["with_text"], "website_tried": res["website_tried"], "website_found": res["website_found"]}
    # promise history: past calls that are cover letters followed to the transcript (narrativ/histdocs.py; owner, 1 Dec 2026)
    from . import browser
    try:
        from . import histdocs as HD
        from .filings import NSESession
        rep["history"] = HD.run([x for x in backlog.get("items") or [] if x.get("task") == "promise_history"], NSESession, now.date())
    except Exception as e:  # noqa: BLE001
        print(f"[history] failed: {type(e).__name__}: {e}")
    finally:
        browser.close()
    rep["seconds"] = round(time.time() - t0, 1)
    print(f"[packs] job: {json.dumps(rep)}")
    return rep


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Research packs job (packs.yml)")
    ap.add_argument("cmd", choices=["build"])
    ap.add_argument("--force", action="store_true", help="build every selected pack again")
    ap.add_argument("--minutes", type=float, help="time budget (default config.PACK_MINUTES)")
    a = ap.parse_args()
    from narrativ import netlog
    netlog.job("packs")  # requests per source -> data/netlog/packs.jsonl, committed with the packs (packs.yml)
    run_job(force=a.force, minutes=a.minutes)
