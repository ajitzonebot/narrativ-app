package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Owner feedback of 30 Nov 2026 (app 2.33.8): #352 SYRMA Buy beside "Wait", #353 TALBRO twice on Track record,
 *  #354 Queue story cut, #356 KINGFA removed yet showing a buy plan. */
class FeedbackNov30Test {
    // #352: "No setup" is about the price, so a Buy reads "Buy · Wait for entry", never a bare "Wait"
    @Test fun noSetupSaysWaitForEntry() {
        assertEquals("Wait for entry", setupName("No setup"))
        assertEquals("Avoid · trend broken", setupName("No setup", trendBroken = true))
        assertEquals("Near entry", setupName("Base"))
        val syrma = P("SYRMA.NS", c = "SYRMA", dc = "Buy", su = "No setup", vd = "Undervalued quality")
        assertEquals("Wait for entry", setupName(syrma.su, syrma.tb == 1))
        assertFalse(setupName("No setup") == "Wait")
    }

    // #353: one row per stock; the earlier call sits under the latest one, and each call still counts once in the averages
    private val first = CallRec(symbol = "TALBROAUTO.NS", kind = "verified", decision = "Buy", date = "2026-11-16", price = 413.4,
        ended = "2026-11-23", endDecision = "Exit level ₹399.06 broken", toEndVsNifty = -3.93, stop = 399.06, reentryAfter = "2026-12-08")
    private val again = CallRec(symbol = "TALBROAUTO.NS", kind = "verified", decision = "Buy", date = "2026-11-30", price = 402.0)
    private val other = CallRec(symbol = "SATIN.NS", kind = "verified", decision = "Buy", date = "2026-11-20", price = 250.0, nowVsNifty = 2.0)

    @Test fun reEntryIsOneRow() {
        val rows = buyStocks(listOf(first, other, again))
        assertEquals(listOf("SATIN.NS", "TALBROAUTO.NS"), rows.map { it.latest.symbol })
        val talbro = rows.single { it.latest.symbol == "TALBROAUTO.NS" }
        assertEquals("2026-11-30", talbro.latest.date)
        assertEquals(listOf(first), talbro.earlier)
        assertTrue(rows.single { it.latest.symbol == "SATIN.NS" }.earlier.isEmpty())
    }

    @Test fun earlierCallInWords() {
        val line = earlierCallLine(first)
        assertTrue(line, line.startsWith("Bought before on "))
        assertTrue(line, line.contains("(exit level ₹399.06 hit)"))
        assertTrue(line, line.endsWith(" vs Nifty"))
        assertFalse(line, line.contains("re-entry"))
        assertTrue(earlierCallLine(first.copy(endDecision = "Sell", stop = null)).contains("(rated Sell)"))
    }

    // #354: the box says what the quick check read, in words
    @Test fun triageBasisInWords() {
        assertEquals("Read: results, annual report", triageBasis("results+annual_report"))
        assertEquals("Read: annual report", triageBasis("annual_report"))
        assertNull(triageBasis(null))
        assertNull(triageBasis(" + "))
        assertEquals("QUICK CHECK", triageHead(DoneTriage(o = "story")))
    }

    // #356: a removed stock (box "Not rated", lists Sell) or a Sell shows no buy plan
    @Test fun noBuyPlanWhenRemovedOrSell() {
        val kingfa = P("KINGFA.NS", c = "KINGFA", dc = "Sell", vd = "Removed", out = Out(4, "scored 44.7 of 100, below the 45 needed"))
        assertFalse(showsBuyPlan(kingfa, null))
        assertFalse(showsBuyPlan(P("X.NS", dc = "Strong Sell"), null))
        assertTrue(showsBuyPlan(P("X.NS", dc = "Buy"), null))
        assertTrue(showsBuyPlan(P("X.NS", dc = "Hold"), null))
        assertFalse(showsBuyPlan(P("X.NS", dc = "Hold"), Detail(decision = Decision("Sell"))))
    }
}
