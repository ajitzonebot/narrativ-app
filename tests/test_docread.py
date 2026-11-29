from narrativ.docread import tables


def test_tables_extracted_in_order_and_capped():
    md = "# Results\n\n| Item | FY26 |\n|---|---|\n| Revenue | 1,200 |\n\nText.\n\n| Plant | Capacity |\n|---|---|\n| A | 10,000 |\n"
    t = tables(md)
    assert len(t) == 2 and t[0].startswith("| Item") and "10,000" in t[1]
    assert tables(md, cap=40) == [t[0]] if len(t[0]) <= 40 else tables(md, cap=40) == []


# issue log 35ff3a4710 (KSCL: transcript text cut mid-word) and 8bc10c30d1 (AARON: results PDF, 1.3k characters from 7 pages)
SPEECH = ("Ladies and gentlemen, good day and welcome to the earnings conference call. Revenue from operations grew by 29 percent "
          "to Rs. 1,041 crores in the first half, driven by strong demand for cotton and maize seeds in the northern markets. ")
# pypdf text of KSCL_02112026182559_Q2Earnings29102026.pdf (page 2, as read 29 Nov 2026): column fragments, words cut
FRAGMENTS = ("rore, a gr\nto Rs. 1,04\nhalf 26. E\ncrores as c\nOn a segm\na decline \ncrore, a de\nThe majo\nFirst hal f \n"
             "deficit i m\ntowards p\nPa\nd gentlemen, go\nConference Cal\ninder, all parti c\no ask questions \ncorded. \n"
             "s today on thi s\ne to mention th\nand maize in v\nhe earnings pres\now like to hand\nou. Good eve n\nce Call. We ho p\n"
             "able on our web\nouch upon the \na Q&A session.\nfrom operation\nwth of 29.84 %\nt loss narrowed \nmental basis, n\n"
             "growth of 29 %\nrowth of Rs. 4 1\n41 crores. EBIT\nEBITDA marg i\ncompared to Rs\nmental basis, no\nof 12.12% w h\n"
             "ecline of 1.3%. \nor highlights: \nf of 2021 was \nmpacted sowin g\npremium high- v\nage 2 of 17 \n") * 8


def test_garbled_text_is_poor():
    from narrativ.packs import garbled, quality
    assert garbled(SPEECH * 20) is None and quality(SPEECH * 20, 2)["grade"] == "good"
    assert garbled(FRAGMENTS) == "broken words"
    q = quality(FRAGMENTS, 2)
    assert q["grade"] == "poor" and q["garbled"] == "broken words"
    assert garbled(SPEECH.replace(" ", "") * 20 + SPEECH * 5) == "missing spaces"


def test_poor_pypdf_text_replaced_by_docling_text(monkeypatch, tmp_path):
    import hashlib

    from narrativ import docread
    from narrativ import packs as P
    url = "https://nsearchives.nseindia.in/corporate/KSCL_02112026182559_Q2Earnings29102026.pdf"
    monkeypatch.setattr(P, "TXT", tmp_path / "txt")
    monkeypatch.setattr(docread, "DIR", tmp_path / "docling")
    (tmp_path / "txt").mkdir()
    k = hashlib.sha1(url.encode()).hexdigest()
    (tmp_path / "txt" / f"{k}.txt").write_text(FRAGMENTS)
    (tmp_path / "txt" / f"{k}.pages").write_text("18")
    assert P._text(url, None) == (FRAGMENTS, 18)  # no docling text yet: the pypdf text, graded poor by the pack
    (tmp_path / "docling").mkdir()
    (tmp_path / "docling" / f"{docread.key(url)}.md").write_text(docread.HEAD.format(url) + SPEECH * 20)
    assert P._text(url, None) == (SPEECH * 20, 18)
    good = "https://x/y.pdf"
    (tmp_path / "txt" / (hashlib.sha1(good.encode()).hexdigest() + ".txt")).write_text(SPEECH * 20)
    assert P._text(good, None)[0] == SPEECH * 20  # good text is kept


def test_plan_queues_poor_pack_documents(monkeypatch, tmp_path):
    import json

    from narrativ import docread
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs/data/packs").mkdir(parents=True)
    res = "https://nsearchives.nseindia.in/corporate/AARON_30102026113206_BMOutcome_UAFR_Q2H1FY27.pdf"
    tr = "https://nsearchives.nseindia.in/corporate/KSCL_02112026182559_Q2Earnings29102026.pdf"
    ok = "https://nsearchives.nseindia.in/corporate/AARON_ok.pdf"
    (tmp_path / "docs/data/packs/AARON.NS.json").write_text(json.dumps({"documents": [
        {"kind": "results", "url": res, "has_text": True, "quality": {"grade": "poor", "chars_per_page": 187}},
        {"kind": "transcript", "url": ok, "has_text": True, "quality": {"grade": "good"}}]}))
    (tmp_path / "docs/data/packs/KSCL.NS.json").write_text(json.dumps({"documents": [
        {"kind": "transcript", "url": tr, "has_text": True, "quality": {"grade": "poor", "garbled": "broken words"}}]}))
    (tmp_path / "data/reader").mkdir(parents=True)
    (tmp_path / "data/reader/docs.json").write_text(json.dumps({"docs": [
        {"s": "KSCL.NS", "rk": 958, "task": "enrich", "kind": "transcript", "date": "2026-11-02", "url": tr}]}))
    todo = docread.plan()
    assert [(d["url"], d["why"]) for d in todo] == [(tr, "Claude's queue"), (res, "Claude's queue")]
    (tmp_path / "data/docling").mkdir(parents=True)
    (tmp_path / "data/docling/index.json").write_text(json.dumps({res: {"ok": True}}))
    assert [d["url"] for d in docread.plan()] == [tr]  # converted: not queued again
