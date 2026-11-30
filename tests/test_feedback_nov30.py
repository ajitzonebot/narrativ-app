"""Owner feedback of 30 Nov 2026 (app 2.33.8): #356 KINGFA "what happened here" (management removal reason in plain words,
the leadership check naming the role that left) and #354 Queue (Completed box texts cut mid-sentence)."""
from datetime import date

from narrativ import announcements as A
from narrativ import funnel as F
from narrativ.runlog import HARD_CAP, detail, whole


# ---------------------------------------------------------------- #356 KINGFA
KINGFA_ITEMS = [  # the scored management items of KINGFA on 30 Nov 2026 (docs/data/fin/KINGFA.NS.json)
    {"id": "C1", "n": "Promoter holding", "m": 2, "v": "67.0%", "pts": [15, 15]},
    {"id": "C2", "n": "Ownership: promoter stake held, little dilution", "m": 0,
     "v": "promoter -8.0 pts (8 quarters) · shares +11.9% (3 years)", "pts": [0, 25]},
    {"id": "C3", "n": "Promoter buying in the open market (12 months)", "m": 1, "v": "no open-market trades by promoters", "pts": [5, 10]},
    {"id": "C4", "n": "No promoter pledge", "m": 2, "v": "none pledged", "pts": [10, 10]},
    {"id": "C6", "n": "Promises kept", "m": None, "pts": [0, 15]},
    {"id": "C7", "n": "Leadership stable (24 months)", "m": 1, "v": "1 CEO/MD/CFO exit", "pts": [5, 10]},
    {"id": "C8", "n": "Capital allocation: returns held while growing", "m": 0,
     "v": "ROCE FY23 22.6% → FY26 16.5%, revenue 12.4% a year", "pts": [0, 10]},
    {"id": "C9", "n": "Dividends 3 of 3 years", "m": 1, "v": "paid in 2 of the last 3 years", "pts": [3, 5]},
]


def test_management_removal_in_plain_words():
    got = sum(i["pts"][0] for i in KINGFA_ITEMS if i["m"] is not None)
    avail = sum(i["pts"][1] for i in KINGFA_ITEMS if i["m"] is not None)
    score = got / avail * 100  # 38 / 85 = 44.7: below the pass mark, though it rounds to 45
    t = F.mgmt_removal(score, avail, KINGFA_ITEMS)
    assert t.startswith("scored 44.7 of 100, below the 45 needed (on the 85 of 100 points with data)")
    assert "conviction" not in t and "coverage" not in t
    assert t.endswith("failed on ownership (promoter -8.0 pts (8 quarters) · shares +11.9% (3 years)) and capital allocation "
                      "(ROCE FY23 22.6% → FY26 16.5%, revenue 12.4% a year)")


def test_management_removal_partly_met_and_whole_score():
    items = [dict(i, m=1 if i["m"] == 0 else i["m"]) for i in KINGFA_ITEMS]  # nothing failed outright
    t = F.mgmt_removal(40.2, 100, items)
    assert t.startswith("scored 40 of 100, below the 45 needed; lost points on ownership")
    assert "points with data" not in t
    assert F.mgmt_removal(30, 50, [], total=65) == "scored 30 of 100, below the 45 needed (on the 50 of 65 points with data)"


def test_management_level_uses_the_plain_reason():
    Mx = {"dilution_3y_pct": {"v": 11.9}}
    hist = [{"promoter_pct": 67.0}] * 4
    # C1 15/15, C2 0/25 (shares +11.9%), C3 5/10, C4 0/10 (20% pledged): 20 of 60 points = 33
    lv = F.management(Mx, hist, {}, False, None, {"cf": {"pit_ok": True}, "shp": {"pledge": 20}, "shp_ok": True})
    assert lv["out"] and lv["t"] == 4 and lv["why"] == lv["rm"]
    assert lv["rm"].startswith("scored 33 of 100, below the 45 needed (on the 60 of 100 points with data); failed on ownership")
    assert "promoter pledge (20.0% of promoter shares pledged)" in lv["rm"] and "conviction" not in lv["rm"]


KINGFA_ROID = ("Resignation of Chief Technology Officer (Senior Management Personnel); Resignation of Executive Director (Director); "
               "Resignation of Executive Director (Director); Resignation of Chief Financial Officer (Key Managerial Personnel). "
               "Reason: Reduced involvement in the day-to-day operations")


def test_exit_role_names_the_cfo():
    assert A.exit_role(KINGFA_ROID) == "Resignation of Chief Financial Officer (Key Managerial Personnel)"
    assert A.exit_role("Cessation of Mr X as Managing Director") == "Cessation of Mr X as Managing Director"
    assert A.exit_role("") == ""


def test_leadership_check_quotes_the_role_past_160_characters():
    st = {"months": {f"m{i}": 1 for i in range(A.MONTHS)},
          "rows": {"KINGFA.NS": [["2026-08-15", A.ROID_CAT, KINGFA_ROID, "https://nsearchives.nseindia.in/x_ROID_1_KMP_Doc.zip"]]}}
    res = A.checks(st, "KINGFA.NS", date(2026, 11, 30))
    m, v, _, _ = res["C7"]
    assert m == 1
    assert v == "1 CEO/MD/CFO exit, 2026-08-15: Resignation of Chief Financial Officer (Key Managerial Personnel)"


# ---------------------------------------------------------------- #354 Completed box texts
def test_whole_cuts_at_a_sentence_end():
    t = ("The probe concerns another company, not this one. The company says the probe does not involve it and no outcome "
         "is known yet, so it is worth watching for a quick reply.")
    assert whole(t, 60) == "The probe concerns another company, not this one."
    assert whole(t, 500) == t
    assert whole("Below the Rs. 1 crore floor, so set aside. Next sentence here.", 45) == "Below the Rs. 1 crore floor, so set aside."
    assert whole("First part; second part runs on and on", 20) == "First part."
    assert whole(None, 10) is None and whole("  ", 10) is None


def test_whole_keeps_a_long_first_sentence_whole():
    one = "A single long sentence " + "with many words " * 20 + "ending here."
    assert whole(one, 100) == one
    huge = "word " * 200
    out = whole(huge, 100)
    assert out.endswith("…") and len(out) <= HARD_CAP + 1 and not out[:-1].endswith(" ")


def test_detail_texts_end_at_a_sentence():
    note = ("The order concerns a subsidiary, not the listed company. The company says the probe does not involve it, and no "
            "outcome is known yet. A third sentence adds more on what was read in the filing and where it was filed, "
            "and why it is not a problem for the listed company today.")
    th = {"flag_reviews": {"G2": {"verdict": "dismissed", "note": note}},
          "news_reviews": [{"verdict": "false_alarm", "why": note, "source": "https://x/a.pdf"}],
          "triage": {"outcome": "no_story", "fails_on": "driver", "story": note, "date": "2026-11-29"}}
    d = detail(th)
    for t in (d["flags"]["G2"]["note"], d["news"][0]["why"]):
        assert t.endswith(".") and note.startswith(t)
    assert d["triage"]["t"] == note  # 400 characters fit the quick check's sentence whole
