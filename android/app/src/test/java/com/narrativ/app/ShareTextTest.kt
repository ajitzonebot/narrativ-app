package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** feedback #316: the share texts carry only what the Summary and the Story sheet show, and no em dash. */
class ShareTextTest {
    private val docs = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "docs/data") }.first { it.exists() || it.path == "/docs/data" }

    private val p = P("SATIN.NS", c = "SATIN", x = "NSE", n = "Satin Creditcare Network Limited", p = 255.72, d1 = 0.21, dc = "Buy", cv = "Medium",
        vd = "Undervalued quality", pr = 90.9, su = "Breakout", vf = "pass", why = "Results beat: price up after results, profit growing")
    private val det = Detail(
        decision = Decision("Buy", why = listOf("Stability: Rock solid", "Guidance: AUM growth guided at 20% to 25%", "Margin: ROA guided at 3.5% to 4%",
            "Verified by Narrativ.ai's full review on 2026-11-23")),
        conviction = Conviction(level = "Medium", score = 45, size = "half"),
        setup = Setup(type = "Breakout", stop = 240.0),
        exitHit = ExitHit(stop = 257.38, date = "2026-11-18", reentryAfter = "2026-12-03"),
        narrativ = NarrativSheet(what = "A lender.", money = "Interest.", going = NarrativGoing("Profit up 231%."),
            plans = listOf(NarrativPlan("Grow AUM 20%"), NarrativPlan("Reach ₹32,000 crore by Mar 2030", "2030-03-31"), NarrativPlan("Third")),
            risks = listOf("Stress returns"), oneLine = "A small lender, cheap.", written = "2026-11-26"))

    @Test fun summaryHasTheSummaryFacts() {
        val t = shareSummaryText("SATIN.NS", p, det, ReviewState("pass", "2026-11-23"), 1, "2026-11-27", paper = true)
        val lines = t.lines()
        assertEquals("SATIN (NSE) · Satin Creditcare Network", lines[0])
        assertEquals("₹255.72 · +0.21% today", lines[1])
        assertEquals("Decision: Buy · Medium conviction (45/100, half position)", lines[2])
        assertTrue(t.contains("#1 in today's Top 10"))
        assertTrue(t.contains("Narrativ.ai verified 23 Nov 2026"))
        assertTrue(t.contains("Undervalued quality · Breaking out"))
        assertTrue(t.contains("Overall score 91/100"))
        assertTrue(t.contains("Results beat: price up after results, profit growing\n• AUM growth guided at 20% to 25%\n• ROA guided at 3.5% to 4%"))
        assertTrue(t.contains("Exit level ₹257.38 hit on 18 Nov"))  // the Plan's own line (exitHitLine)
        assertTrue(t.contains("Exit if it closes below ₹240"))
        assertTrue(t.endsWith("Data of 27 Nov 2026\n$SHARE_DISCLAIMER"))
        assertFalse(t.contains("—"))
    }

    @Test fun classicSummaryListsTheClassicReasons() {
        val t = shareSummaryText("SATIN.NS", p, det, ReviewState(), null, null, paper = false)
        assertFalse(t.contains("Results beat"))  // Classic shows no lead line
        assertTrue(t.contains("• AUM growth guided at 20% to 25%\n• ROA guided at 3.5% to 4%"))
        assertTrue(t.contains("Rules only, not studied by Narrativ.ai"))
        assertEquals(decisionReasons(p, det, false), t.lines().filter { it.startsWith("• ") }.map { it.removePrefix("• ") })
    }

    @Test fun storyFollowsTheSheet() {
        // older data (no `next`): Today, then the old plans and risks under Next
        val t = shareStoryText("SATIN.NS", p, det.narrativ)!!
        assertTrue(t.startsWith("SATIN's story (Satin Creditcare Network)\n\nA small lender, cheap.\n\nToday\n• A lender.\n• Profit up 231%.\n\nNext\n"))
        assertTrue(t.contains("• Plans to grow: Grow AUM 20% / Reach ₹32,000 crore by Mar 2030\n"))  // the due month is already in the text
        val dated = shareStoryText("SATIN.NS", p, NarrativSheet(plans = listOf(NarrativPlan("Reach ₹32,000 crore", "2030-03-31"))))
        assertTrue(dated!!.contains("• Plans to grow: Reach ₹32,000 crore (by Mar 2030)"))
        assertTrue(shareStoryText("EPL.NS", P("EPL.NS", c = "EPL", n = "EPL Limited"), det.narrativ)!!.startsWith("EPL's story\n\n"))
        assertFalse(t.contains("Third"))
        assertFalse(t.contains("Interest."))  // "How they make money" is not shown (owner, 29 Nov 2026)
        assertTrue(t.contains("• What could go wrong: Stress returns"))
        assertTrue(t.endsWith("Written 26 Nov 2026\n$SHARE_DISCLAIMER"))
        assertNull(shareStoryText("SATIN.NS", p, null))
        assertNull(shareStoryText("SATIN.NS", p, NarrativSheet(what = " ")))
    }

    @Test fun storyNextBlock() {
        val nx = NarrativNext(
            changing = listOf(NarrativPlan("Vizag unit: first filings", "2027-03-31"), NarrativPlan("Sterile facility by Aug '27", "2027-08-31")),
            why = NarrativQuoted("Targets 20% to 25% growth this year. Revenue today: up 18% on the same quarter last year.", "q", "https://x.invalid"),
            trust = NarrativQuoted("Too early: 6 promises on record, the first due Mar 2027."),
            price = "Deep value · P/E 22.8×",
            watch = NarrativWatch("First DMFs filed (Q4 FY27 press release)", "2027-05-31", "Thervoy unit not completed in CY27", "2028-02-15"),
            watchRed = listOf(NarrativRed("US FDA rated the inspection \"Official Action Indicated\".", "2026-11-17", "https://x.invalid/fda")))
        val t = shareStoryText("CAPLIPOINT.NS", P("CAPLIPOINT.NS", c = "CAPLIPOINT", n = "Caplin Point Laboratories Limited"),
            NarrativSheet(what = "Makes medicines.", oneLine = "A drug maker.", plans = listOf(NarrativPlan("old plan")), risks = listOf("old risk"), next = nx))!!
        assertTrue(t.startsWith("CAPLIPOINT's story (Caplin Point Laboratories)\n\nA drug maker.\n\nToday\n• Makes medicines.\n\nNext\n"))
        assertTrue(t.contains("• What's changing: Vizag unit: first filings (by Mar 2027) / Sterile facility by Aug '27 (by Aug 2027)\n"))
        assertTrue(t.contains("• Why it matters: Targets 20% to 25% growth this year. Revenue today: up 18% on the same quarter last year.\n"))
        assertTrue(t.contains("• Can we trust it: Too early: 6 promises on record, the first due Mar 2027.\n• Price: Deep value · P/E 22.8×\n"))
        assertTrue(t.contains("• Watch: 17 Nov 2026: US FDA rated the inspection \"Official Action Indicated\". Next check: First DMFs filed (Q4 FY27 press release) (by May 2027). " +
            "The story breaks if: Thervoy unit not completed in CY27 (checked by Feb 2028).\n"))
        assertFalse(t.contains("old plan") || t.contains("old risk"))  // `next` replaces the old rows
        // only what exists: a stock with a price and nothing else under Next
        val bare = shareStoryText("X.NS", null, NarrativSheet(what = "W.", next = NarrativNext(price = "Fairly valued · P/E 58.1×")))!!
        assertTrue(bare.contains("Next\n• Price: Fairly valued · P/E 58.1×\n\n"))
    }

    @Test fun everyStockInTodaysDataGivesCleanText() {
        val pf = File(docs, "picks.json").takeIf { it.exists() }?.let { json.decodeFromString<PicksFile>(it.readText()) } ?: return
        pf.picks.filter { it.dc == "Buy" }.take(40).forEach { pk ->
            val f = File(docs, "fin/${pk.s}.json").takeIf { it.exists() } ?: return@forEach
            val d = json.decodeFromString<Detail>(f.readText())
            listOfNotNull(shareSummaryText(pk.s, pk, d, ReviewState(pk.vf), null, pf.date, true), shareStoryText(pk.s, pk, d.narrativ)).forEach { t ->
                assertFalse("${pk.s} em dash", t.contains("—"))
                assertFalse("${pk.s} missing figure", t.contains("–\n") || Regex("\\bnull\\b").containsMatchIn(t))
                assertTrue(t.endsWith(SHARE_DISCLAIMER))
            }
        }
    }
}
