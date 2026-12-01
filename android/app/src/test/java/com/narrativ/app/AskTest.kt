package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Ask Narrativ.ai: filters come from the words or the model's checked fields, stocks only from the data. Rows from the
 *  app's data of 30 Nov 2026. */
class AskTest {
    private val caplin = P("CAPLIPOINT.NS", c = "CAPLIPOINT", n = "Caplin Point Laboratories Limited", i = "Pharmaceuticals & Biotechnology",
        sec = "Healthcare", p = 2049.5, d1 = -0.64, mc = 15576.0, sc = listOf(100, 76, 100, 94, 17, 67, 40), vd = "Undervalued quality",
        pr = 80.2, dc = "Buy", vf = "pass", cv = "Medium", why = "Capacity coming: work in progress ≥ 20% of fixed assets: 33.0%",
        su = "Base", ez = listOf(1965.0, 2063.25), up = 20.6, na = 2,
        cp = listOf(Cp2("results", "2027-02-14", "Quarterly results for quarter ending 2026-12-31", "open"),
            Cp2("shareholding", "2027-01-21", "Shareholding pattern for quarter ending 2026-12-31", "open")))
    private val arrow = P("ARROWGREEN.NS", c = "ARROWGREEN", p = 638.9, mc = 964.0, vd = "Undervalued quality", dc = "Buy", cv = "Medium", pr = 90.0)
    private val talbro = P("TALBROAUTO.NS", c = "TALBROAUTO", p = 402.0, mc = 2481.0, vd = "Undervalued quality", dc = "Buy", cv = "High", pr = 70.0)
    private val moldtech = P("MOLDTECH.NS", c = "MOLDTECH", p = 100.0, mc = 255.0, vd = "Watchlist", dc = "Buy", pr = 60.0)
    private val bls = P("BLS.NS", c = "BLS", p = 221.21, mc = 9108.0, vd = "Undervalued quality", dc = "Hold", pr = 93.4)
    private val all = listOf(caplin, arrow, talbro, moldtech, bls)

    @Test fun wordsBecomeFilters() {
        val s = Ask.parse("Buys under ₹5,000 cr that are undervalued quality, smallest first", all)
        assertEquals(AskSpec(dc = "Buy", verdict = "Undervalued quality", mcapMax = 5000.0, sort = "mc_asc"), s)  // the verdict is not also "cheap"
        assertEquals(listOf("ARROWGREEN", "TALBROAUTO"), Ask.apply(s, all).map { it.c })
        assertEquals(listOf("Decision = Buy", "Verdict = Undervalued quality", "Market cap < ₹5,000 cr", "Smallest first"), s.chips())
    }

    @Test fun unitsAndConviction() {
        assertEquals(20_000.0, Ask.parse("buys above 20k cr", all).mcapMin!!, 0.0)
        assertNull(Ask.parse("buys under 5k", all).mcapMax)  // a bare 5k may be a price
        assertEquals(100_000.0, Ask.parse("holds over 1 lakh crore", all).mcapMin!!, 0.0)
        assertNull(Ask.parse("buys under 500", all).mcapMax)  // a bare number may be a price, not a market cap
        assertEquals("High", Ask.parse("high conviction buys", all).cv)
        assertEquals(listOf("TALBROAUTO"), Ask.apply(Ask.parse("high conviction buys", all), all).map { it.c })
        assertEquals("Healthcare", Ask.parse("buys in healthcare", all).sector)
        assertNull(Ask.parse("buys over 2 key stocks", all).mcapMin)  // "key" is not "k"
        assertNull(Ask.parse("holds under 50 crash", all).mcapMax)
        val it = listOf(P("TANLA.NS", c = "TANLA", i = "IT - Software", dc = "Buy"))
        assertTrue(Ask.parse("buys with strong momentum", it).industries.isEmpty())  // "IT" is not the "it" in "with"
        assertEquals(listOf("IT - Software"), Ask.parse("buys in IT", it).industries)
    }

    @Test fun sortAlone() {
        val s = Ask.parse("show the biggest stocks", all)
        assertTrue(s.isEmpty() && s.sort == "mc_desc")
        assertEquals("CAPLIPOINT", Ask.apply(s, all).first().c)
    }

    @Test fun entryZone() {
        assertEquals(0, Ask.inZone(caplin))
        assertEquals(listOf("CAPLIPOINT"), Ask.apply(Ask.parse("buys inside their entry zone", all), all).map { it.c })
    }

    @Test fun modelFieldsAreChecked() {
        val r = """Sure! {"decision": "buy", "valuation": "Deep value", "conviction": "High", "mcap_max_cr": 5000, "sort": "upside"}"""
        val s = Ask.fromModel(r, all)
        assertEquals("Buy", s.dc)
        assertNull(s.verdict)  // "Deep value" is not a verdict in the data
        assertEquals("High", s.cv)
        assertEquals(5000.0, s.mcapMax!!, 0.0)
        assertEquals("upside", s.sort)
        assertTrue(Ask.fromModel("no json here", all).isEmpty())
        assertTrue(Ask.fromModel(null, all).isEmpty())
    }

    @Test fun whyFromTheData() {
        assertEquals(listOf(
            "Decision Buy, Undervalued quality, conviction Medium. Verified by a full review.",
            "Reason: Capacity coming: work in progress ≥ 20% of fixed assets: 33.0%.",
            "Price ₹2,049.5 is inside the entry zone ₹1,965 to ₹2,063.25.",
            "Weak spot: Momentum, its lowest score (17 of 100).",
            "Next: Shareholding pattern for quarter ending 31 Dec 2026, 21 Jan 2027."), Ask.why(caplin))
        assertEquals(listOf("Momentum: 17 of 100.", "Outlook: 40 of 100."), Ask.weakSpot(caplin))
        assertEquals("21 Jan 2027: Shareholding pattern for quarter ending 31 Dec 2026.", Ask.next(caplin).first())
    }

    @Test fun numbersMustBeInTheFacts() {
        val f = Ask.facts(caplin)
        assertTrue(Ask.numbersHold("The 2 analysts' average target is 20.6% above today's price of ₹2,049.5.", f))
        assertTrue(Ask.numbersHold("Momentum scores 17.", f))
        assertFalse(Ask.numbersHold("It could rise 45% by 2028.", f))
        assertFalse(Ask.numbersHold("The P/E is 22.8.", f))
        // review of 1 Dec 2026: right numbers on the wrong facts
        assertFalse(Ask.numbersHold("Analysts expect 17% upside.", f))  // 17 is a score, not a percentage
        assertFalse(Ask.numbersHold("The price rose 0.6% today.", f))  // it fell 0.6%
        assertFalse(Ask.numbersHold("Results come on 21 Feb 2027.", f))  // 21 Jan 2027 and 14 Feb 2027 are dates; this one is not
        assertFalse(Ask.numbersHold("It could rise twenty percent.", f))
        assertTrue(Ask.numbersHold("Results are due on 14 Feb 2027; it fell -0.6% today.", f))
    }
}
