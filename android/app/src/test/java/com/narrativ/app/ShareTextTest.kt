package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** feedback #316: the share texts carry only what the Summary and the Narrativ sheet show, and no em dash. */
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
        val t = shareStoryText("SATIN.NS", p, det.narrativ)!!
        assertTrue(t.startsWith("SATIN's Narrativ (Satin Creditcare Network)\n\nWhat they do\nA lender.\n\nHow they make money\nInterest."))
        assertTrue(t.contains("Plans to grow\n• Grow AUM 20%\n• Reach ₹32,000 crore by Mar 2030\n\n"))  // the due month is already in the text
        val dated = shareStoryText("SATIN.NS", p, NarrativSheet(plans = listOf(NarrativPlan("Reach ₹32,000 crore", "2030-03-31"))))
        assertTrue(dated!!.contains("• Reach ₹32,000 crore (by Mar 2030)"))
        assertTrue(shareStoryText("EPL.NS", P("EPL.NS", c = "EPL", n = "EPL Limited"), det.narrativ)!!.startsWith("EPL's Narrativ\n\n"))
        assertFalse(t.contains("Third"))
        assertTrue(t.contains("What could go wrong\n• Stress returns"))
        assertTrue(t.endsWith("Written 26 Nov 2026\n$SHARE_DISCLAIMER"))
        assertNull(shareStoryText("SATIN.NS", p, null))
        assertNull(shareStoryText("SATIN.NS", p, NarrativSheet(what = " ")))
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
