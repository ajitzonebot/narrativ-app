"""Issue log bb67be18da (CAPLIPOINT, 30 Nov 2026): a cover letter's company link wraps across two lines; the link extractor
cut it at the line end, so verify --text tried a cut address and gave no text."""
import json

import narrativ.packs as P

CAPLIN_LETTER = (
    "Sub : Transcript of the Earnings Call - Q1 - FY 2026 - 27\n"
    "the transcript of the earnings call held on August 13, 2026 is available on the Company's website at\n"
    "https://www.caplinpoint.net/wp-content/uploads/2026/08/Q1-FY-27-Earnings-\n"
    "Call-Transcript.pdf.\n"
    "Kindly take the same on your records.\n"
    "E-mail : info@caplinpoint.net / Website : www.caplinpoint.net\n")
FULL = "https://www.caplinpoint.net/wp-content/uploads/2026/08/Q1-FY-27-Earnings-Call-Transcript.pdf"


def test_wrapped_link_joined():
    assert FULL in P.text_links(CAPLIN_LETTER)
    assert P.clean_links(P.text_links(CAPLIN_LETTER))[0] == FULL
    # pypdf may leave a space before the line break
    assert FULL in P.text_links(CAPLIN_LETTER.replace("Earnings-\n", "Earnings- \n"))


def test_unrelated_next_line_not_joined():
    # a whole address at the line end, then a sentence: never joined
    t = "available at https://www.example.com/ir/Transcript-Q2.pdf\nKindly take the same on record."
    assert P.text_links(t) == ["https://www.example.com/ir/Transcript-Q2.pdf"]
    # a site address with no path, then a word that ends like a file: not joined (the first part is not cut mid-path)
    assert P.text_links("website www.example.com\nnotice.pdf attached") == ["www.example.com"]
    # a cut path whose next line is prose (no document ending): not joined
    assert P.text_links("see https://www.example.com/investors/\nthe call recording") == ["https://www.example.com/investors/"]
    # an address that ends a sentence: not joined to the next line
    assert P.text_links("at https://www.example.com/investors.\nAnnual-Report.pdf") == ["https://www.example.com/investors."]
    # the next line is another address: not joined
    assert P.text_links("at https://www.example.com/ir/\nhttps://www.other.com/a.pdf") == [
        "https://www.example.com/ir/", "https://www.other.com/a.pdf"]


def test_docling_markdown_escapes_removed():
    t = "is available at https://www.caplinpoint.net/wp-content/uploads/2026/08/360ONECaplinPoint-Nov12-2026\\_final-1.pdf."
    assert P.clean_links(P.text_links(t)) == [
        "https://www.caplinpoint.net/wp-content/uploads/2026/08/360ONECaplinPoint-Nov12-2026_final-1.pdf"]


def test_verify_text_follows_wrapped_link(monkeypatch, tmp_path):
    from narrativ import verify
    real = "Moderator: Good evening. " + "We expect revenue growth of 20% next year with margin expansion. " * 60
    monkeypatch.setattr(P, "TXT", tmp_path)
    monkeypatch.setattr(verify, "_fetch_text", lambda u: real if u == FULL else None)
    t, u, tried = verify.linked_text(CAPLIN_LETTER)
    assert u == FULL and t == real and tried[0] == FULL


def test_cached_cut_link_gives_way(monkeypatch, tmp_path):
    letter = "https://nsearchives.nseindia.in/corporate/CAPLINPOINT_19082026180100_SE_Transcript_final.pdf"
    import hashlib
    monkeypatch.setattr(P, "TXT", tmp_path)
    cut = FULL.split("Call-")[0]
    (tmp_path / (hashlib.sha1(letter.encode()).hexdigest() + ".links")).write_text(json.dumps([cut, "https://www.caplinpoint.net"]))
    out = P.letter_links(letter, None, CAPLIN_LETTER)
    assert out[0] == FULL and cut not in out
