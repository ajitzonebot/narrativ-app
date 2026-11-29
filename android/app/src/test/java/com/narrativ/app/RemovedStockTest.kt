package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Owner, 29 Nov 2026: Search finds removed stocks too (after the live ones), and the stock page's decision box says
 *  "Not rated" with why the rules removed the stock. */
class RemovedStockTest {
    private val docs = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "docs/data") }.first { it.exists() || it.path == "/docs/data" }

    private fun removed(l: Int, w: String? = "overvalued on all 3 anchors (EV / mid-cycle EBITDA)") =
        P("CUPID.NS", c = "CUPID", n = "Cupid Limited", i = "Personal Products", p = 389.5, d1 = 4.96, mc = 52375.0,
            t = listOf(1, 2, 5, 2, 2, 1, 0), sc = listOf(95, 67, 0, 76, 69, 83, 65), vd = "Removed", pr = 44.9, dc = "Sell", out = Out(l, w))

    @Test fun cupidReason() {
        assertEquals("Removed by the rules: Valuation failed: overvalued on all 3 anchors (EV / mid-cycle EBITDA)", removalReason(removed(3)))
    }

    @Test fun reasonForEveryLevel() {
        // Out.l counts from 1 in the order of P.t: 1 Stability .. 7 Outlook
        val names = listOf("Stability", "Quality", "Valuation", "Management", "Momentum", "Discovery", "Outlook")
        names.forEachIndexed { i, n ->
            val r = removalReason(removed(i + 1, "the rule's words"))!!
            assertEquals("Removed by the rules: $n failed: the rule's words", r)
            assertFalse(r.contains("null"))
        }
    }

    @Test fun reasonWithMissingParts() {
        assertEquals("Removed by the rules: overvalued", removalReason(removed(0, "overvalued")))
        assertEquals("Removed by the rules: Quality failed", removalReason(removed(2, null)))
        assertEquals("Removed by the rules: Quality failed", removalReason(removed(2, "  ")))
        assertEquals("Removed by the rules: Quality failed: thin margin", removalReason(removed(2, "thin margin.")))
        assertEquals("Removed by the rules", removalReason(removed(9, null)))
        assertNull(removalReason(P("LIVE.NS", c = "LIVE", dc = "Buy")))
    }

    @Test fun decisionBoxSaysNotRated() {
        val cupid = removed(3)
        assertEquals("Not rated", boxDecision(cupid, null)?.d)
        assertEquals(listOf(removalReason(cupid)), boxReasons(cupid, null, paper = false))
        assertEquals(listOf(removalReason(cupid)), boxReasons(cupid, null, paper = true))
        val live = P("LIVE.NS", c = "LIVE", dc = "Buy")
        assertEquals("Buy", boxDecision(live, null)?.d)
        assertEquals(decisionReasons(live, null, paper = false), boxReasons(live, null, paper = false))
    }

    @Test fun searchListsRemovedAfterLive() {
        val liveLow = P("CUPIDLOW.NS", c = "CUPIDLOW", n = "Cupid Low", pr = 10.0)
        val liveHigh = P("ACUP.NS", c = "ACUP", n = "A Cup Ltd", pr = 90.0)
        val gone = removed(3).copy(pr = 99.0)
        val other = P("OTHER.NS", c = "OTHER", n = "Other Ltd", pr = 50.0)
        val hits = searchHits(listOf(gone, other, liveHigh, liveLow), "cup")
        assertEquals(listOf("CUPIDLOW.NS", "ACUP.NS", "CUPID.NS"), hits.map { it.s })
        assertTrue(searchHits(listOf(gone), "  ").isEmpty())
    }

    @Test fun allResultsInStocksMatchesTheCount() {
        // "All N results in Stocks" opens the q: preset; with removed stocks shown it lists exactly what Search counted
        val f = File(docs, "picks.json")
        if (!f.exists()) return
        val pf = json.decodeFromString(PicksFile.serializer(), f.readText())
        listOf("cup", "bank", "Personal Products", "ltd").forEach { q ->
            val hits = searchHits(pf.picks, q)
            val stocks = presetFilt("q:$q", pf).results(pf.picks) { false }
            assertEquals(hits.map { it.s }.toSet(), stocks.map { it.s }.toSet())
            val firstRemoved = hits.indexOfFirst { it.out != null }
            assertTrue(hits.drop(firstRemoved).all { it.out != null })
        }
        assertTrue(searchHits(pf.picks, "CUPID").any { it.s == "CUPID.NS" })
    }
}
