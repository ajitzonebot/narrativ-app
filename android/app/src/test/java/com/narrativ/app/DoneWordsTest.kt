package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Feedback #326 (29 Nov 2026, "don't know what is false alarm here"): every Completed result in plain words. */
class DoneWordsTest {
    private val docs = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "docs/data") }.first { it.exists() || it.path == "/docs/data" }

    private fun w(r: String, dated: Int? = 0, flags: Map<String, DoneFlag> = emptyMap()) =
        doneWords(DoneItem(s = "X.NS", r = r, dated = dated, detail = if (flags.isEmpty()) null else DoneDetail(flags = flags)))
    private fun line(r: String, dated: Int? = 0, flags: Map<String, DoneFlag> = emptyMap()) = w(r, dated, flags).let { "${it.what} · ${it.result}" }

    @Test fun warningFilings() {
        assertEquals("Checked the filing · not a real problem", line("news false alarm"))
        assertEquals("Checked the filing · not a real problem", line("recheck false alarm"))
        assertEquals("Checked the filing · not a real problem", line("recheck news reviews false alarm"))
        assertEquals("Checked the filing · a real problem", line("news real"))
        assertEquals("Checked the filings · some a real problem, some not", line("news real + false alarm"))
        val dabur = DoneItem(s = "DABUR.NS", r = "news real + false alarm", detail = DoneDetail(news = listOf(DoneNews("real"), DoneNews("false_alarm"))))
        assertEquals("1 of 2 a real problem", doneWords(dabur).result)
        val integrity = w("news real + integrity open")
        assertEquals("a real problem; management integrity question still open", integrity.result)
        assertTrue(integrity.open)
        assertEquals("Research refreshed · warning filings read", line("recheck news read"))
        assertEquals("Quick check · has a story, but the price already reflects it; filing: not a real problem", line("no_story priced + news false alarm"))
        assertEquals(DoneTone.Good, w("news false alarm").tone)
        assertEquals(DoneTone.Watch, w("news real").tone)
    }

    @Test fun redFlags() {
        assertEquals("Red flag checked · insolvency: no issue found", line("A4 dismissed"))
        assertEquals("Red flag checked · fraud probe: no issue found", line("review_flag G2 dismissed"))
        assertEquals("Red flag checked · insolvency: no issue found", line("review_flag (A4 dismissed)"))
        assertEquals("Red flags checked · insolvency, auditor resignation, CEO and CFO exits: no issue found", line("A4,G3,G4 dismissed"))
        assertEquals("Red flags checked · loan default, fraud probe: a real problem; regulator order: no issue found", line("A2,G2 confirmed, G1 dismissed"))
        assertEquals("Red flags checked · loan default, regulator order: no issue found", line("review_flag dismissed (A2, G1)"))
        // no flag named in the result: the flags on record say which
        assertEquals("Red flag checked · insolvency: no issue found", line("review_flag dismissed", flags = mapOf("A4" to DoneFlag("dismissed", "closure"))))
        assertEquals("Red flag checked · no issue found", line("review_flag dismissed"))
        val zip = w("review_flag (G2 confirmed; G4 not reviewed: zip)")
        assertEquals("fraud probe: a real problem; CEO and CFO exits: not checked yet", zip.result)
        assertTrue(zip.open)
        assertEquals(DoneTone.Bad, zip.tone)
        assertEquals("Red flags checked · insolvency: no issue found; loan default: not checked yet", line("A4 dismissed (A2 no filing url)"))
        assertEquals("Red flag still open · auditor resignation: the filing could not be read", line("review_flag (G3 not reviewed: zip)"))
        assertEquals("Full review done · Pass; regulator order: no issue found", line("pass (G1 dismissed)"))
        assertEquals("Full review done · Fail; rating downgrade: a real problem", line("fail (A5 confirmed)"))
        assertEquals("Quick check · found a growth story worth following; CEO and CFO exits: no issue found", line("story + flag G4 dismissed"))
        assertEquals("no issue found", flagVerdictWords("dismissed"))
        assertEquals("a real problem", flagVerdictWords("confirmed"))
        assertEquals("Not a real problem", newsVerdictWords("false_alarm"))
    }

    @Test fun otherResults() {
        assertEquals("Full review done · Caution", line("full review caution→pass-candidate (scan + dated driver added, audit redated)"))
        assertEquals("First study · found a growth story worth following", line("first study story (annual report only)"))
        assertEquals("Quick check · no clear growth trigger found yet", line("triage no story (driver)"))
        assertEquals("Quick check · has a growth driver, but the company may not turn it into profit", line("no_story capture"))
        assertEquals("Research refreshed · new dated driver found", line("recheck + driver", dated = 2))
        assertEquals("Research refreshed · nothing new: passed 28 Nov", line("no change (passed 28 Nov)"))
        assertEquals("Skipped · nothing new since the last check", line("skipped (same)"))
        assertEquals("Skipped · already audited pass 2026-11-28", line("skipped, already audited pass 2026-11-28 (issue 50b98ce32d sighting)"))
        assertEquals("Outlook scan written · story found", line("scan + story"))
        assertEquals("Looked for a dated driver · none with a confirmed date", line("no dated trigger"))
        assertEquals("Research done · price shock explained by filed Q2 results", line("price shock explained by filed Q2 results"))
        assertEquals("Flags checked", doneGroup("A4 dismissed"))
        assertEquals("Recheck", doneGroup("news false alarm"))
        assertEquals("Pass", doneGroup("pass (scan)"))
        assertEquals("First studies", doneGroup("first study story"))
        assertEquals("Promise history", doneGroup("promise_history 4 calls"))
    }

    @Test fun priceBreakAndBareFalseAlarm() {  // 1 Dec 2026: codes the research runs wrote
        val pb = doneWords(DoneItem(s = "NAM-INDIA.NS", r = "price_break still unknown, no story priced"))
        assertEquals("Why the price fell", pb.what)
        assertEquals("cause still unknown; has a story, but the price already reflects it", pb.result)
        assertEquals("a real problem found", doneWords(DoneItem(s = "X.NS", r = "price_break real problem")).result)
        val ceo = doneWords(DoneItem(s = "X.NS", r = "news CEO exit (real)"))
        assertEquals("Checked the filing" to "CEO exit: a real problem", ceo.what to ceo.result)
        assertEquals("ICRA outlook positive: not a real problem", doneWords(DoneItem(s = "X.NS", r = "news ICRA outlook positive (false alarm)")).result)
        assertEquals("Targets graded", doneWords(DoneItem(s = "X.NS", r = "graded 2 driver targets delivered")).what)
        val fa = doneWords(DoneItem(s = "X.NS", r = "false_alarm"))
        assertEquals("Checked the filing" to "not a real problem", fa.what to fa.result)
    }

    /** Every result in the real file (docs/data/research_done.json, 7 days) reads in plain words: no codes, no "false alarm". */
    @Test fun realFileHasNoCodes() {
        val f = File(docs, "research_done.json").takeIf { it.exists() } ?: return
        val d = json.decodeFromString(DoneFile.serializer(), f.readText())
        val seen = linkedMapOf<String, String>()
        d.runs.flatMap { it.items }.filter { it.industries == null }.forEach { it ->
            val o = doneWords(it)
            val text = "${o.what} · ${o.result}"
            seen.getOrPut(it.r ?: "") { text }
            assertFalse("${it.r} -> $text", text.contains("_"))
            assertFalse("${it.r} -> $text", text.contains("false alarm", true))
            assertFalse("${it.r} -> $text", text.contains("dismissed", true))
            assertFalse("${it.r} -> $text", text.contains("review_flag") || text.contains("news ") || text.contains("→"))
            assertFalse("${it.r} -> $text", Regex("\\b[AG]\\d\\b").containsMatchIn(o.result))
            assertTrue("${it.r} -> $text", o.what.first().isUpperCase())
        }
        println("Completed results (data since ${d.since}): ${seen.size} distinct")
        seen.forEach { (r, t) -> println("$r => $t") }
    }

    @Test fun firstStudyUsesTheRecordedFindingAndShowsItsSentence() {
        val d = DoneItem(s = "BOSCHLTD.NS", r = "first study no story",
            detail = DoneDetail(triage = DoneTriage(o = "no_story", f = "priced", t = "Growth is real but the valuation is rich.")))
        val w = doneWords(d)
        assertEquals("First study", w.what)
        assertEquals("has a story, but the price already reflects it", w.result)
        // an older row keeps its own outcome when the stock was studied again with another result
        val older = DoneItem(s = "BOSCHLTD.NS", r = "first study story", detail = d.detail)
        assertEquals("found a growth story worth following", doneWords(older).result)
    }
}
