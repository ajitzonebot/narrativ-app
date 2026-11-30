"""pdfplumber where pypdf text is poor (narrativ/packs.better_text), in the packs and in the quote verifier. No network:
PDFs are built here, downloads and pdfplumber are monkeypatched where the test is about the choice, not the extractor."""
import hashlib

import pytest

from narrativ import packs as P
from narrativ import verify as V

# issue log 35ff3a4710: KSCL's Q2 transcript, as pypdf read it (column fragments, words cut)
GARBLED = ("rore, a gr\nto Rs. 1,04\nhalf 26. E\ncrores as c\nOn a segm\na decline \ncrore, a de\nThe majo\nFirst hal f \n"
           "deficit i m\ntowards p\nPa\nd gentlemen, go\nConference Cal\ninder, all parti c\no ask questions \ncorded. \n") * 20
CLEAN = ("Ladies and gentlemen, good day and welcome to the earnings conference call. Revenue from operations grew by 29 percent "
         "to Rs. 1,041 crores in the first half, driven by strong demand for cotton and maize seeds in the northern markets. ") * 80


def tiny_pdf(pages: list[list[str]], twice: bool = False) -> bytes:
    """A minimal PDF with one text line per string (Helvetica). twice=True lays every line a second time 0.3 pt to the
    right, as KSCL's transcript does (fake bold), which made pdfplumber read 'Rs. 1225.44' for 'Rs. 125.44'."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        ops = []
        for dx in ((0, 0.3) if twice else (0,)):
            for i, s in enumerate(lines):
                esc = s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"BT /F1 10 Tf {50 + dx} {800 - 14 * i} Td ({esc}) Tj ET")
        stream = "\n".join(ops).encode("latin-1")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream.decode('latin-1')}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {len(objs)} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offs).encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def test_better_text_only_when_pypdf_is_poor_and_pdfplumber_grades_better(monkeypatch):
    calls = []
    monkeypatch.setattr(P, "plumber_text", lambda pdf: calls.append(pdf) or CLEAN)
    assert P.better_text(b"%PDF", GARBLED, 18) == (CLEAN, "pdfplumber")
    assert P.better_text(b"%PDF", CLEAN, 2) == (CLEAN, "pypdf") and len(calls) == 1  # good pypdf text: not read again
    assert P.better_text(b"%PDF", "Page 1 cover letter", 7) == ("Page 1 cover letter", "pypdf")  # scanned: OCR's job
    assert len(calls) == 1
    monkeypatch.setattr(P, "plumber_text", lambda pdf: GARBLED[:-3])  # pdfplumber no better: pypdf's text is kept
    assert P.better_text(b"%PDF", GARBLED, 18) == (GARBLED, "pypdf")
    monkeypatch.setattr(P, "plumber_text", lambda pdf: None)  # not installed / failed
    assert P.better_text(b"%PDF", GARBLED, 18) == (GARBLED, "pypdf")


def test_plumber_text_drops_doubled_glyphs(monkeypatch):
    pytest.importorskip("pdfplumber")
    pdf = tiny_pdf([["Revenue from operations was at Rs. 125.44 crores as compared to Rs. 96.61 crores."]], twice=True)
    t = P.plumber_text(pdf)
    assert "Rs. 125.44 crores" in t and "1225" not in t
    assert P.plumber_text(b"not a pdf") is None
    monkeypatch.setattr(P, "PLUMBER_MAX_PAGES", 0)  # too long: not read
    assert P.plumber_text(pdf) is None


def test_packs_text_uses_pdfplumber_and_records_extractor(monkeypatch, tmp_path):
    url = "https://nsearchives.nseindia.in/corporate/KSCL_x.pdf"
    monkeypatch.setattr(P, "TXT", tmp_path)
    pdf = tiny_pdf([GARBLED.splitlines()[:50], GARBLED.splitlines()[50:]])
    monkeypatch.setattr(P, "_pdf_bytes", lambda u, ns: pdf)
    monkeypatch.setattr(P, "plumber_text", lambda b: CLEAN if b == pdf else None)
    assert P._text(url, None) == (CLEAN, 2)
    k = tmp_path / hashlib.sha1(url.encode()).hexdigest()
    assert k.with_suffix(".txt").read_text() == CLEAN and k.with_suffix(".via").read_text() == "pdfplumber"


def test_poor_cached_text_is_read_again_once(monkeypatch, tmp_path):
    url = "https://nsearchives.nseindia.in/corporate/KSCL_y.pdf"
    monkeypatch.setattr(P, "TXT", tmp_path)
    k = tmp_path / hashlib.sha1(url.encode()).hexdigest()
    k.with_suffix(".txt").write_text(GARBLED)  # cached by a run before pdfplumber: no .via file
    k.with_suffix(".pages").write_text("18")
    gets = []
    monkeypatch.setattr(P, "_pdf_bytes", lambda u, ns: gets.append(u) or None)
    assert P._text(url, None) == (GARBLED, 18) and not k.with_suffix(".via").exists()  # download failed: tried next run
    monkeypatch.setattr(P, "_pdf_bytes", lambda u, ns: gets.append(u) or b"%PDF-1.4")
    monkeypatch.setattr(P, "plumber_text", lambda b: CLEAN)
    assert P._text(url, None) == (CLEAN, 18) and k.with_suffix(".via").read_text() == "pdfplumber"
    assert P._text(url, None) == (CLEAN, 18) and len(gets) == 2  # read again once, then the cache
    good = "https://x/good.pdf"
    g = tmp_path / hashlib.sha1(good.encode()).hexdigest()
    g.with_suffix(".txt").write_text(CLEAN)
    assert P._text(good, None)[0] == CLEAN and len(gets) == 2  # good cached text: no download


class _Resp:
    status_code = 200
    text = ""

    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


def test_verify_reads_the_same_text_as_the_pack(monkeypatch, tmp_path):
    url = "https://nsearchives.nseindia.in/corporate/KSCL_z.pdf"
    monkeypatch.setattr(V, "CACHE", tmp_path)
    monkeypatch.setattr(V, "DEAD", set())
    lines = GARBLED.splitlines()
    pdf = tiny_pdf([lines[:50], lines[50:100], lines[100:150]])
    monkeypatch.setattr(P, "plumber_text", lambda b: CLEAN)
    key = tmp_path / (hashlib.sha1(url.encode()).hexdigest() + ".txt")
    key.write_text(GARBLED)  # cached before pdfplumber
    monkeypatch.setattr(V, "_get", lambda u: (_ for _ in ()).throw(OSError("proxy")))
    assert V._fetch_text(url) == GARBLED  # fetch failed: the cached text, not nothing
    monkeypatch.setattr(V, "DEAD", set())
    from narrativ import sameday
    monkeypatch.setattr(sameday, "FAILED_MINUTES", 0)  # a later run, past the same-day window for failed documents
    monkeypatch.setattr(V, "_get", lambda u: _Resp(pdf))
    assert V._fetch_text(url) == CLEAN and key.with_suffix(".via").exists()
    monkeypatch.setattr(V, "_get", lambda u: (_ for _ in ()).throw(AssertionError("no second download")))
    assert V._fetch_text(url) == CLEAN
