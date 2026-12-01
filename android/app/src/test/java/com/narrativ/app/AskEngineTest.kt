package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Ask Narrativ.ai, the conversation: the question set read as intended, typos, memory and answers from the data. Stocks as in
 *  the app's data of 30 Nov 2026 (codes, names, industries, decisions, grades). */
class AskEngineTest {
    private fun p(c: String, n: String, i: String, sec: String, dc: String, t: List<Int>, mc: Double, vd: String = "Watchlist",
                  cv: String? = null, x: String = "NSE") =
        P("$c.NS", c = c, n = n, i = i, sec = sec, dc = dc, t = t, sc = t.map { 100 - 20 * (it - 1) }, mc = mc, vd = vd, cv = cv, p = 100.0, x = x, pr = mc / 1000)

    private val picks = listOf(
        p("CAPLIPOINT", "Caplin Point Laboratories Limited", "Pharmaceuticals & Biotechnology", "Healthcare", "Buy", listOf(1, 2, 1, 1, 5, 1, 3), 15576.0, "Undervalued quality", "Medium"),
        p("SYRMA", "Syrma SGS Technology Limited", "Industrial Manufacturing", "Industrials", "Buy", listOf(1, 1, 2, 2, 3, 5, 3), 31027.0, "Undervalued quality", "Medium"),
        p("TALBROAUTO", "Talbros Automotive Components Limited", "Auto Components", "Consumer Discretionary", "Buy", listOf(1, 2, 1, 1, 3, 1, 5), 2481.0, "Undervalued quality", "High"),
        p("IOC", "Indian Oil Corporation Limited", "Petroleum Products", "Energy", "Hold", listOf(1, 2, 3, 2, 4, 3, 1), 201807.0, "Early story"),
        p("HINDZINC", "Hindustan Zinc Limited", "Non - Ferrous Metals", "Commodities", "Hold", listOf(1, 1, 3, 2, 5, 3, 2), 228995.0, "Early story"),
        p("TMCV", "Tata Motors Limited", "Agricultural, Commercial & Construction Vehicles", "Industrials", "Hold", listOf(2, 2, 3, 3, 3, 3, 3), 100000.0),
        p("TMPV", "Tata Motors Passenger Vehicles Limited", "Automobiles", "Consumer Discretionary", "Sell", listOf(2, 3, 3, 3, 4, 3, 4), 150000.0),
        p("TCS", "Tata Consultancy Services Limited", "IT - Software", "Information Technology", "Hold", listOf(1, 1, 3, 1, 4, 5, 3), 1100000.0),
        p("TATATECH", "Tata Technologies Limited", "IT - Services", "Information Technology", "Sell", listOf(1, 2, 4, 2, 5, 4, 4), 25000.0),
        p("SMARTLINK", "Smartlink Holdings Limited", "IT - Hardware", "Information Technology", "Not rated", listOf(3, 3, 3, 3, 3, 3, 3), 200.0),
        p("RELIANCE", "Reliance Industries Limited", "Petroleum Products", "Energy", "Hold", listOf(1, 2, 3, 1, 3, 3, 3), 1900000.0),
        p("RPOWER", "Reliance Power Limited", "Power", "Utilities", "Sell", listOf(4, 4, 3, 4, 3, 3, 4), 15000.0),
        p("HDFCBANK", "HDFC Bank Limited", "Banks", "Financial Services", "Hold", listOf(1, 1, 3, 1, 3, 4, 3), 1500000.0),
        p("HDFCLIFE", "HDFC Life Insurance Company Limited", "Insurance", "Financial Services", "Hold", listOf(1, 2, 3, 1, 3, 4, 3), 150000.0),
        p("ARROWGREEN", "Arrow Greentech Limited", "Industrial Products", "Industrials", "Buy", listOf(1, 1, 1, 1, 5, 1, 3), 964.0, "Undervalued quality", "Medium"),
        p("BESTAGRO", "Best Agrolife Limited", "Fertilizers & Agrochemicals", "Commodities", "Sell", listOf(3, 4, 3, 4, 5, 3, 4), 800.0),
    ).map { if (it.c == "CAPLIPOINT") it.copy(vf = "pass") else it }
    private val d = AskData(picks)

    @Test fun questionSetIsReadAsIntended() {
        val wrong = AskCases.ALL.mapNotNull { c ->
            val got = AskEngine.read(c.q, d, c.memory()).key()
            if (got == c.want) null else "\"${c.q}\": got \"$got\", want \"${c.want}\""
        }
        assertEquals(wrong.joinToString("\n"), 0, wrong.size)
    }

    @Test fun typosAreFixedToKnownWords() {
        val (fixed, fixes) = Typo.fix("stocks with good outlok but bad momemtum", d.vocab)
        assertEquals("stocks with good outlook but bad momentum", fixed)
        assertEquals(listOf("outlok" to "outlook", "momemtum" to "momentum"), fixes)
        assertEquals("hindzinc", Typo.fix("hindzink", d.vocab).first)
        // an everyday word is not turned into a stock
        assertEquals("show me something", Typo.fix("show me something", d.vocab).first)
    }

    @Test fun findAnswersFromTheData() {
        val r = AskEngine.read("show me stocks with good outlook but bad momentum", d, AskMemory())
        val a = AskEngine.respond(r, d, AskMemory()) { null }
        val list = a.blocks.filterIsInstance<AskBlock.Stocks>().single()
        assertEquals(listOf("HINDZINC.NS", "IOC.NS"), list.syms)  // outlook top two grades, momentum bottom two
        assertTrue(list.chips.contains("Momentum = Neutral or Weak"))
        // "the second one" in the next question is IOC
        assertEquals("stock IOC.NS why", AskEngine.read("why is the second one a hold", d, a.memory).key())
    }

    @Test fun followUpNarrowsTheList() {
        val m1 = AskEngine.respond(AskEngine.read("buys", d, AskMemory()), d, AskMemory()) { null }.memory
        assertEquals(4, m1.list.size)
        val r2 = AskEngine.read("weak momentum too", d, m1)
        val m2 = AskEngine.respond(r2, d, m1) { null }.memory
        assertEquals(setOf("CAPLIPOINT.NS", "ARROWGREEN.NS"), m2.list.toSet())
    }

    @Test fun vagueAsksBackThenGuesses() {
        var m = AskMemory()
        repeat(2) {
            val a = AskEngine.respond(AskEngine.read("good stocks?", d, m), d, m) { null }
            assertEquals("Good in which way?", (a.blocks.first() as AskBlock.Text).text)
            assertEquals(5, a.choices.size)
            m = a.memory
        }
        val r = AskEngine.read("good stocks?", d, m)
        assertEquals("find dc=Buy", r.key())  // after two questions back: the best guess, said as a guess
        assertTrue(r.guess!!.startsWith("Showing Buys"))
    }

    @Test fun ambiguousNameAsksWhich() {
        val a = AskEngine.respond(AskEngine.read("tata motors outlook", d, AskMemory()), d, AskMemory()) { null }
        assertEquals(listOf("TMPV · Tata Motors Passenger Vehicles Limited", "TMCV · Tata Motors Limited"), a.choices.map { it.label })
        assertEquals("stock TMPV.NS outlook", AskEngine.read(a.choices.first().q, d, a.memory).key())
    }

    @Test fun stockTopicsFromItsPage() {
        val t = StockText(what = "A maker of medicines.", risks = listOf("Thervoy unit late"), breaks = "Thervoy unit late",
            levelWhy = mapOf(2 to "P/E 22.6 vs own 21.2–29.9"))
        val r = AskEngine.read("what does it do and is it cheap?", d, AskMemory(focus = "CAPLIPOINT.NS"))
        val a = AskEngine.respond(r, d, AskMemory(focus = "CAPLIPOINT.NS")) { t }
        val texts = a.blocks.filterIsInstance<AskBlock.Text>()
        assertEquals(listOf("What they do", "Valuation"), texts.map { it.label })
        assertEquals("A maker of medicines.", texts[0].text)
        assertTrue(texts[1].text, texts[1].text.startsWith("Valuation: Deep value (score 100 of 100). P/E 22.6 vs own 21.2–29.9."))
        val risks = AskEngine.topic(Topic.RISKS, picks[0], t, d)
        assertEquals("The story breaks if: Thervoy unit late.", risks)
    }

    @Test fun compareNamesTheStrongerSide() {
        val a = AskEngine.respond(AskEngine.read("compare caplipoint vs syrma", d, AskMemory()), d, AskMemory()) { null }
        val sum = (a.blocks.last() as AskBlock.Text).text
        assertTrue(sum, sum.startsWith("Both are Buys."))
        assertTrue(sum, sum.contains("CAPLIPOINT is stronger on valuation, management, discovery"))
        assertTrue(sum, sum.contains("SYRMA is stronger on quality, momentum"))
    }

    @Test fun reviewFixes() {
        val mem = AskMemory(list = listOf("IOC.NS", "HINDZINC.NS"))
        assertTrue(AskEngine.read("how were the first quarter results", d, mem).stocks.isEmpty())
        assertEquals("stock IOC.NS why", AskEngine.read("why is the first one a hold", d, mem).key())
        assertEquals("what's next", Typo.fix("what's next", d.vocab).first)
        val gone = AskEngine.respond(Reading(Reading.Kind.COMPARE, stocks = listOf("GONE.NS", "SYRMA.NS")), d, AskMemory()) { null }
        assertTrue((gone.blocks.single() as AskBlock.Text).text.startsWith("I couldn't find both"))
    }

    @Test fun noFilterMatchOffersToDropOne() {
        val a = AskEngine.respond(AskEngine.read("sells with strong outlook", d, AskMemory()), d, AskMemory()) { null }
        assertTrue((a.blocks.first() as AskBlock.Text).text.startsWith("No stock matches"))
        assertEquals("find out+", AskEngine.read(a.choices.first { it.label.startsWith("Without Decision") }.q, d, AskMemory()).key())
    }
}
