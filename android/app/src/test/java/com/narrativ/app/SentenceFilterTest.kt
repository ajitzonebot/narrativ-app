package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** The filter sentence (owner, 28 Nov 2026); the Stocks tab opens on "Show me all stocks" (feedback #317). */
class SentenceFilterTest {
    private val names: (Int) -> List<String> = { i -> DEFAULT_TIERS[LEVELS[i]] ?: emptyList() }
    private val mps = P("MPSLTD.NS", dc = "Buy", vf = "pass", cv = "High", p = 2097.5, ez = listOf(2050.1, 2152.61))
    private val talbro = P("TALBROAUTO.NS", dc = "Buy", vf = "pass", cv = "High", p = 379.15, ez = listOf(345.8, 363.09))
    private val suraksha = P("SURAKSHA.NS", dc = "Buy", vf = "pass", cv = "Low", p = 311.3, ez = listOf(295.0, 309.75))
    private val pending = P("THEJO.NS", dc = "Buy", vf = "pass", ic = 1, cv = "High", p = 1993.7, ez = listOf(1865.0, 1958.25))
    private val noZone = P("MACPOWER.NS", dc = "Buy", vf = "pass", cv = "High", p = 2082.2)

    @Test fun defaultSentenceShowsAllStocks() {
        listOf(mps, talbro, noZone, suraksha, pending, P("H.NS", dc = "Hold"), P("S.NS", dc = "Sell"), P("N.NS")).forEach { assertTrue(it.s, DEFAULT_SENTENCE.match(it)) }
        // feedback #331: all stocks means every stock in the file, the ones the rules removed too
        assertTrue(DEFAULT_SENTENCE.match(P("OUT.NS", dc = "Sell", out = Out(2, "Debt too high"))))
        assertEquals("all stocks", decText(DEFAULT_SENTENCE))
        assertEquals("All stocks", sentenceSummary(DEFAULT_SENTENCE, names))
        assertEquals(listOf("dec"), visibleBlanks(sentenceBlanks(DEFAULT_SENTENCE, names), emptySet()).map { it.id })
    }

    @Test fun readyToBuyKeepsVerifiedBuysOfHighOrMediumConviction() {
        assertTrue(READY_TO_BUY.match(mps))
        assertTrue(READY_TO_BUY.match(talbro))
        assertTrue(READY_TO_BUY.match(noZone))
        assertFalse(READY_TO_BUY.match(suraksha))
        assertFalse(READY_TO_BUY.match(pending))
        assertTrue(READY_TO_BUY.match(P("ASAHISONG.NS", dc = "Buy", vf = "pass", cv = "Medium", p = 358.85)))
    }

    @Test fun sellsBlankKeepsSellsAndStrongSells() {
        assertTrue(callMatch(P("A.NS", dc = "Sell"), "Sells"))
        assertTrue(callMatch(P("B.NS", dc = "Strong Sell"), "Sells"))
        assertFalse(callMatch(P("C.NS", dc = "Hold"), "Sells"))
    }

    @Test fun nearIsInTheZoneOrUpToThreePercentAbove() {
        assertTrue(zoneMatch(suraksha, "Near"))
        assertFalse(zoneMatch(suraksha, "In zone"))
        assertFalse(zoneMatch(talbro, "Near"))
        assertTrue(zoneMatch(mps, "In zone"))
        assertFalse(zoneMatch(mps, "Below"))
        assertFalse(zoneMatch(noZone, "Near"))
        assertTrue(zoneMatch(noZone, "Any"))
        assertEquals("4.4% above the entry zone", zoneWhere(talbro))
        assertEquals("In the entry zone", zoneWhere(mps))
    }

    @Test fun decisionAndConvictionBlanks() {
        assertTrue(callMatch(pending, "Pending Buys"))
        assertFalse(callMatch(pending, "Verified Buys"))
        assertTrue(callMatch(pending, "All Buys"))
        assertTrue(cvMatch(suraksha, "Any"))
        assertTrue(cvMatch(mps, "High or medium"))
        assertFalse(cvMatch(suraksha, "High or medium"))
        assertFalse(cvMatch(P("X.NS", dc = "Hold", cv = "High"), "High"))
    }

    @Test fun sentenceReadsInPlainWords() {
        val ready = Filt(call = "Verified Buys", cv = "High", zone = "Near")
        assertEquals("Verified Buys, high conviction, near the entry price", sentenceSummary(ready, names))
        assertEquals("Verified Buys, high or medium conviction", sentenceSummary(READY_TO_BUY, names))
        val more = ready.copy(minTier = listOf(0, 2, 2, 0, 0, 0, 0), disc = listOf(1, 2))
        assertEquals("Verified Buys, high conviction, near the entry price, good quality, good valuation, a good discovery stage",
            sentenceSummary(more, names))
        assertEquals("Buys, high conviction", sentenceSummary(Filt(cv = "High"), names))
        assertEquals("Sells", decText(Filt(dc = "Sell")))
        assertEquals("verified stocks", decText(Filt(research = "Verified")))
    }

    @Test fun everyBlankCanBeRemoved() {
        val f = READY_TO_BUY.copy(setup = "Breakout", industry = "Chemicals", industryExact = true, turnaround = true)
        val cleared = sentenceBlanks(f, names).fold(f) { g, b -> b.clear(g) }
        assertEquals(Filt(), cleared)
    }

    /** Feedback #331: "Show me all stocks" lists every stock in the file (removed ones last); other sentences hide removed
     *  stocks unless "Show removed stocks" is on, as before. */
    @Test fun allStocksMeansEveryStock() {
        val live = P("LIVE.NS", c = "LIVE", dc = "Sell", pr = 10.0)
        val gone = P("GONE.NS", c = "GONE", dc = "Sell", pr = 90.0, out = Out(3, "overvalued"))
        val grey = P("GREY.NS", c = "GREY", dc = "Not rated", t = List(7) { 0 }, pr = 50.0)
        val all = listOf(gone, live, grey)
        assertEquals(listOf("GREY.NS", "LIVE.NS", "GONE.NS"), DEFAULT_SENTENCE.results(all) { false }.map { it.s })
        assertEquals(listOf("GONE.NS"), Filt(q = "gone").results(all) { false }.map { it.s })  // a search in all stocks finds it too
        assertEquals(listOf("LIVE.NS"), Filt(call = "Sells").results(all) { false }.map { it.s })
        assertEquals(listOf("GONE.NS", "LIVE.NS"), Filt(call = "Sells", showRemoved = true).results(all) { false }.map { it.s })
        assertEquals(emptyList<String>(), Filt(minTier = listOf(0, 3, 0, 0, 0, 0, 0)).results(listOf(gone, grey)) { false }.map { it.s })
        assertTrue(DEFAULT_SENTENCE.copy(sort = "Market cap", includeGrey = true).allStocks())
        assertFalse(Filt(call = "Holds").allStocks())
        assertFalse(Filt(syms = listOf("A.NS")).allStocks())
        assertEquals("Removed · Valuation failed: overvalued", removedRowLine(gone))
    }

    /** The real file (docs/data/picks.json): all stocks = every row, the same as Search's "All N results" and the export. */
    @Test fun allStocksCountOnRealData() {
        val docs = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "docs/data") }.first { it.exists() || it.path == "/docs/data" }
        val f = File(docs, "picks.json").takeIf { it.exists() } ?: return
        val pf = json.decodeFromString(PicksFile.serializer(), f.readText())
        val researched: (P) -> Boolean = { it.vf in setOf("pass", "caution", "fail") }
        val res = presetFilt(null, pf).results(pf.picks, researched)
        assertEquals(pf.picks.size, res.size)
        assertEquals(pf.picks.map { it.s }.toSet(), res.map { it.s }.toSet())
        assertEquals(res.size, exportRows(res) { stockRowNote(it, DEFAULT_SENTENCE) }.size)
        val firstRemoved = res.indexOfFirst { it.out != null }
        if (firstRemoved >= 0) assertTrue(res.drop(firstRemoved).all { it.out != null })
        // Search counts every stock whose code, name or industry has the text; Stocks opened from it lists the same ones
        listOf("ltd", "bank", "a").forEach { q ->
            assertEquals(searchHits(pf.picks, q).size, presetFilt("q:$q", pf).results(pf.picks, researched).size)
            assertEquals(searchHits(pf.picks, q).size, DEFAULT_SENTENCE.copy(q = q).results(pf.picks, researched).size)
        }
        val removed = pf.picks.count { it.out != null }
        println("All stocks (data of ${pf.date}): ${res.size} = ${pf.picks.size - removed} live + $removed removed")
    }
}
