"""Layout-aware reading with docling (docling-project/docling, MIT), for what pypdf cannot read well:
  - scanned PDFs (no text layer): OCR
  - investor presentations: tables keep their rows and columns (pypdf runs table cells together)
Runs after the daily run (.github/workflow-src/docling.yml), at most MAX_DOCS documents and MAX_MINUTES a day, in this order:
documents of stocks in Claude's queue (presentations, and transcripts with poor text), then documents the readers could
not read (no text layer). Output data/docling/<sha1(url)>.md (git, so every job sees the same text; its first line
records the source URL, HEAD) and an index.

Scanned pages are OCRed with OCRmyPDF (tesseract) first, then read with pypdf / pdfplumber: about 2 s a page against 30+ s
with docling's OCR. Docling's OCR is the fallback when OCRmyPDF is missing, fails, or its text grades poor.

Used by: packs (`tables` on a presentation, full text for a scanned document), the reader (scanned documents become
readable), and verify.fetch_text (a quote is accepted if it is verbatim in the pypdf text or in this text). OCR text can
contain recognition errors; a quote copied from it is verbatim to the OCR text, which packs flag as `ocr`.
"""
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DIR = Path("data/docling")
INDEX = DIR / "index.json"
MAX_DOCS, MAX_MINUTES = 40, 60
IST = timezone(timedelta(hours=5, minutes=30))


def key(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()


HEAD = "<!-- source: {} -->\n"  # first line of every converted file: the URL it was read from


def _read(url: str) -> tuple[str | None, str | None]:
    """(text without the source line, URL the file records or None for a file written before the line existed)."""
    f = DIR / f"{key(url)}.md"
    if not f.exists():
        return None, None
    t = f.read_text()
    first, _, rest = t.partition("\n")
    if first.startswith("<!-- source: ") and first.endswith(" -->"):
        return rest, first[len("<!-- source: "):-len(" -->")]
    return t, None


def text_for(url: str) -> str | None:
    t, src = _read(url)
    return None if src is not None and src != url else t


def source_text(url: str) -> str | None:
    """Text for quote checks (narrativ/verify.py): only from a file that records this same URL and that the index
    lists as converted from it, so text from another document can never verify a quote whose link is dead."""
    t, src = _read(url)
    return t if t is not None and src == url and meta(url).get("ok") else None


def meta(url: str) -> dict:
    if not INDEX.exists():
        return {}
    return json.loads(INDEX.read_text()).get(url) or {}


def tables(md: str, cap: int = 6000) -> list[str]:
    """Markdown tables from docling output, in order, up to `cap` characters."""
    out, cur, n = [], [], 0
    for line in md.splitlines() + [""]:
        if line.startswith("|"):
            cur.append(line)
        elif cur:
            t = "\n".join(cur)
            if n + len(t) > cap:
                break
            out.append(t); n += len(t); cur = []
    return out


def convert(pdf: bytes, ocr: bool) -> str:
    from docling.datamodel.base_models import DocumentStream, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    opts = PdfPipelineOptions()
    opts.do_ocr = ocr
    opts.do_table_structure = True
    conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    res = conv.convert(DocumentStream(name="doc.pdf", stream=io.BytesIO(pdf)))
    return res.document.export_to_markdown()


# OCRmyPDF (MPL-2.0), measured 29 Nov 2026 on AARON's results PDF (7 pages, 6 of them scans at 136 dpi): 1,312 characters
# -> 16,922. At the scan's own resolution tesseract misread 4 of 10 balance-sheet figures checked against the page image
# (Total Assets 7030.10 for 10030.10); with --oversample 300 all 10 matched, in 2.3 s a page on 4 cores. Exchange filings
# are digitally signed: without --invalidate-digital-signatures OCRmyPDF refuses them. --skip-text keeps pages that
# have text as they are (same as --mode skip in OCRmyPDF 17). --output-type pdf: no PDF/A conversion, no Ghostscript.
OCRMYPDF = "ocrmypdf"
OCR_ARGS = ("--skip-text", "--invalidate-digital-signatures", "--output-type", "pdf", "--optimize", "0",
            "--oversample", "300", "-l", "eng", "-q")
OCR_TIMEOUT = 600


def ocrmypdf(pdf: bytes, exe: str | None = None, timeout: int = OCR_TIMEOUT) -> bytes | None:
    """The PDF with a text layer added to its scanned pages; None when OCRmyPDF is not installed or fails (printed)."""
    path = shutil.which(exe or OCRMYPDF)
    if not path:
        return None
    with tempfile.TemporaryDirectory() as d:
        src, out = Path(d) / "in.pdf", Path(d) / "out.pdf"
        src.write_bytes(pdf)
        try:
            r = subprocess.run([path, *OCR_ARGS, str(src), str(out)], capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            print(f"[ocrmypdf] no result in {timeout}s")
            return None
        if r.returncode != 0 or not out.exists():
            print(f"[ocrmypdf] exit {r.returncode}: {' '.join((r.stderr or '').split())[-160:]}")
            return None
        return out.read_bytes()


def ocr_text(pdf: bytes, exe: str | None = None) -> str | None:
    """Text of the PDF after OCRmyPDF, read like any PDF (pypdf, pdfplumber when better: narrativ/packs.better_text);
    None unless it grades above poor (narrativ/packs.quality), so docling's OCR gets its turn."""
    from pypdf import PdfReader

    from .packs import better_text, quality
    out = ocrmypdf(pdf, exe)
    if not out:
        return None
    try:
        rd = PdfReader(io.BytesIO(out))
        pages = len(rd.pages) or 1
        t = "\n".join((p.extract_text() or "") for p in rd.pages)
    except Exception as e:  # noqa: BLE001
        print(f"[ocrmypdf] unreadable output: {type(e).__name__}: {str(e)[:80]}")
        return None
    t = better_text(out, t, pages)[0]
    return t if len(t.strip()) >= 200 and quality(t, pages)["grade"] != "poor" else None


def read_pdf(pdf: bytes, ocr: bool) -> tuple[str, bool, str]:
    """(text, OCR used, engine). OCR: OCRmyPDF first, docling's OCR if that gives nothing usable. Otherwise docling's
    layout-aware text (tables), and OCR when that is under 300 characters a page (slides that are images, SEAMECLTD:
    2,509 characters without OCR)."""
    if not ocr:
        from pypdf import PdfReader
        md = convert(pdf, False)
        if len(md) / (len(PdfReader(io.BytesIO(pdf)).pages) or 1) >= 300:
            return md, False, "docling"
    t = ocr_text(pdf)
    if t:
        return t, True, "ocrmypdf"
    return convert(pdf, True), True, "docling"


def plan() -> list[dict]:
    docs = json.loads(Path("data/reader/docs.json").read_text())["docs"] if Path("data/reader/docs.json").exists() else []
    store = json.loads(Path("data/reader/store.json").read_text()) if Path("data/reader/store.json").exists() else {}
    idx = json.loads(INDEX.read_text()) if INDEX.exists() else {}
    poor = set()
    for f in Path("docs/data/packs").glob("*.json"):
        for d in json.loads(f.read_text()).get("documents") or []:
            if d.get("url") and ((d.get("quality") or {}).get("grade") == "poor" or d.get("has_text") is False):
                poor.add(d["url"])
    no_text = {u for u, e in store.items() if any("no text" in str((e.get(m) or {}).get("error") or "") for m in ("lite", "flash"))}
    todo = []
    for d in docs:
        u = d["url"]
        if u in idx and (idx[u].get("ok") or (idx[u].get("tries") or 0) >= 2):
            continue
        scanned = u in poor or u in no_text
        if d.get("task") and (d["kind"] == "presentation" or scanned):
            todo.append({**d, "ocr": scanned, "why": "Claude's queue"})
        elif scanned:
            todo.append({**d, "ocr": True, "why": "no text layer"})
    # the filing behind each red flag a run must review (issue #277, 28 Nov 2026: VIKRAMSOLR's IBBI notice is a scanned PDF the
    # run could not reach): converted first, so `python3 -m narrativ.verify --text <url>` and the quote check read it from git
    seen = {d["url"] for d in todo}
    for f in sorted(Path("docs/data/packs").glob("*.json")):
        for fl in json.loads(f.read_text()).get("flags_to_review") or []:
            u = str(fl.get("url") or "")
            if (u.lower().endswith(".pdf") and u not in seen
                    and not (u in idx and (idx[u].get("ok") or (idx[u].get("tries") or 0) >= 2))):
                seen.add(u)
                todo.append({"url": u, "s": f.stem, "kind": "flag filing", "ocr": False, "why": "red flag to review"})
    # other pack documents with poor text that the reader index does not list, e.g. the results filing (issue log 8bc10c30d1,
    # 29 Nov 2026: AARON's results PDF gave 1.3k characters from 7 pages); packs read docling's text instead once it exists.
    # Not annual reports (a first study's stand-in for a call, 200-300 pages): one would take much of a day's OCR time
    for f in sorted(Path("docs/data/packs").glob("*.json")):
        for d in json.loads(f.read_text()).get("documents") or []:
            u = str(d.get("url") or "")
            if (u in poor and u not in seen and u.lower().split("?")[0].endswith(".pdf") and d.get("kind") != "annual_report"
                    and not (u in idx and (idx[u].get("ok") or (idx[u].get("tries") or 0) >= 2))):
                seen.add(u)
                todo.append({"url": u, "s": f.stem, "kind": d.get("kind") or "document", "ocr": True, "why": "Claude's queue"})
    order = {"red flag to review": 0, "Claude's queue": 1}
    todo.sort(key=lambda d: (order.get(d["why"], 2), d.get("rk") or 10 ** 9))
    return todo


def run() -> None:
    from narrativ.filings import NSESession
    from narrativ.packs import _pdf_bytes
    DIR.mkdir(parents=True, exist_ok=True)
    idx = json.loads(INDEX.read_text()) if INDEX.exists() else {}
    todo, t0, ns, n = plan(), time.time(), NSESession(), 0
    print(f"[docling] {len(todo)} documents to read; this run up to {MAX_DOCS} / {MAX_MINUTES} min")
    for d in todo[:MAX_DOCS]:
        if time.time() - t0 > MAX_MINUTES * 60:
            break
        u, t1 = d["url"], time.time()
        e = idx.setdefault(u, {"s": d["s"], "kind": d["kind"]})
        try:
            pdf = _pdf_bytes(u, ns)
            if not pdf:
                raise ValueError("not reachable")
            md, d["ocr"], engine = read_pdf(pdf, d["ocr"])
            if len(md.strip()) < 200:
                raise ValueError("no text after conversion")
            (DIR / f"{key(u)}.md").write_text(HEAD.format(u) + md)
            e.update({"ok": True, "ocr": d["ocr"], "engine": engine, "at": str(datetime.now(IST).date()), "chars": len(md),
                      "tables": len(tables(md, 10 ** 9)), "secs": round(time.time() - t1)})
            n += 1
            print(f"[docling] {d['s']} {d['kind']}{' (OCR: ' + engine + ')' if d['ocr'] else ''}: {len(md)} chars, "
                  f"{e['tables']} tables, {e['secs']}s")
        except Exception as ex:  # noqa: BLE001
            e.update({"ok": False, "tries": (e.get("tries") or 0) + 1, "error": f"{type(ex).__name__}: {str(ex)[:120]}"})
            print(f"[docling] {d['s']}: {e['error']}")
        INDEX.write_text(json.dumps(idx, ensure_ascii=False, indent=0))
    print(f"[docling] {n} converted in {round((time.time() - t0) / 60)} min")


if __name__ == "__main__":
    from narrativ import netlog
    netlog.job("docling")  # requests per source -> data/netlog/docling.jsonl, committed with data/docling (docling.yml)
    if len(sys.argv) > 1:
        MAX_DOCS = int(sys.argv[1])
    run()
