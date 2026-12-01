package com.narrativ.app

/*
 * Research queue > Completed: each run-log result ("news false alarm", "review_flag (G1 dismissed, G2 confirmed)",
 * "A4,G3 dismissed", "no_story(priced)") in plain words. The research writes these words freely (narrativ/runlog.py keeps
 * them as written), so the app reads them here (feedback #282, #326: "don't know what is false alarm here").
 */

/** How a Completed row's result reads: green good, amber worth watching, red a real problem, blue information, grey nothing found. */
enum class DoneTone { Good, Watch, Bad, Info, Quiet }

/** One Completed row in words: what was done, what came of it, its tone, and whether something is still open (⚠). */
data class DoneWords(val what: String, val result: String, val tone: DoneTone, val open: Boolean = false)

/** Names of the red-flag checks (funnel.py A / G items), for the Completed rows. */
val FLAG_NAMES = mapOf("A1" to "negative equity", "A2" to "loan default", "A3" to "audit qualification", "A4" to "insolvency",
    "A5" to "rating downgrade", "A6" to "suspension", "G1" to "regulator order", "G2" to "fraud probe", "G3" to "auditor resignation",
    "G4" to "CEO and CFO exits", "G5" to "promoter stake cut", "G6" to "loans to the promoter group", "G7" to "fund use deviation")

/** A red flag's verdict in words: dismissed (the flag was a false alarm) and confirmed. */
fun flagVerdictWords(v: String?): String = when (v) {
    "dismissed" -> "no issue found"
    "confirmed" -> "a real problem"
    null, "" -> "not checked yet"
    else -> v.replace('_', ' ')
}

/** A warning filing's verdict in words (news_reviews: real or false_alarm). */
fun newsVerdictWords(v: String?): String = when (v) {
    "false_alarm" -> "Not a real problem"
    "real" -> "A real problem"
    else -> "Read"
}

private val FLAG_CODE = Regex("\\b[AG]\\d\\b")
private val FLAG_VERDICT = Regex("((?:[AG]\\d\\s*,\\s*)*[AG]\\d)\\s+(dismissed|confirmed|not reviewed|no filing url)", RegexOption.IGNORE_CASE)
private val SYMBOL_LIST = Regex("^[A-Z0-9.&_-]+(,[A-Z0-9.&_-]+)+$")

/** The red flags a result names: a real problem (confirmed), no issue (dismissed), not checked yet; [anyFine] for a bare "dismissed". */
private class Flags(val real: List<String>, val fine: List<String>, val open: List<String>, val anyFine: Boolean) {
    val none get() = real.isEmpty() && fine.isEmpty() && open.isEmpty() && !anyFine
    val count get() = real.size + fine.size + open.size
    fun openNames() = open.joinToString(", ") { FLAG_NAMES[it] ?: it }

    fun text(): String {
        fun n(l: List<String>) = l.joinToString(", ") { FLAG_NAMES[it] ?: it }
        return listOfNotNull(real.takeIf { it.isNotEmpty() }?.let { "${n(it)}: a real problem" },
            fine.takeIf { it.isNotEmpty() }?.let { "${n(it)}: no issue found" } ?: if (anyFine) "no issue found" else null,
            open.takeIf { it.isNotEmpty() }?.let { "${n(it)}: not checked yet" }).joinToString("; ")
    }
}

private fun flagsIn(raw: String, onRecord: Map<String, DoneFlag>): Flags {
    val real = linkedSetOf<String>()
    val fine = linkedSetOf<String>()
    val open = linkedSetOf<String>()
    FLAG_VERDICT.findAll(raw).forEach { m ->
        val codes = FLAG_CODE.findAll(m.groupValues[1]).map { it.value }.toList()
        when (m.groupValues[2].lowercase()) { "confirmed" -> real += codes; "dismissed" -> fine += codes; else -> open += codes }
    }
    val low = raw.lowercase()
    var anyFine = false
    if (real.isEmpty() && fine.isEmpty() && open.isEmpty()) {
        // "review_flag dismissed (A2, G1)" names the flags after the word; "review_flag dismissed" only in the research on record
        val word = when { "dismissed" in low -> "dismissed"; "confirmed" in low -> "confirmed"; else -> null }
        if (word != null) {
            val codes = FLAG_CODE.findAll(raw).map { it.value }.toList().ifEmpty { onRecord.filterValues { it.v == word }.keys.sorted() }
            if (word == "dismissed") { fine += codes; anyFine = codes.isEmpty() } else real += codes
        }
    }
    return Flags(real.toList(), fine.toList(), open.toList(), anyFine)
}

/** "(audio link only)" -> "audio link only", "+ driver" -> "driver", "story + scan" -> "story, scan". */
private fun tidy(s: String): String = s.trim().trimStart('+', ',', ':', ' ').trim()
    .let { if (it.startsWith("(") && it.endsWith(")") && it.count { c -> c == '(' } == 1) it.drop(1).dropLast(1) else it }
    .replace(Regex("\\s*\\(issue [^)]*\\)"), "").replace(Regex("\\s*\\+\\s*"), ", ").replace('_', ' ').trim()

/** What a quick check / first study found, in plain words (owner, 30 Nov 2026: "study no story priced ... could have been
 *  more clear on what actually happened"). RESEARCH.md quick check: a driver, the company able to capture it, not priced in. */
fun triageResult(noStory: Boolean, failsOn: String?): String = when {
    !noStory -> "found a growth story worth following"
    failsOn == "priced" -> "has a story, but the price already reflects it"
    failsOn == "capture" -> "has a growth driver, but the company may not turn it into profit"
    failsOn == "driver" -> "no clear growth trigger found yet"
    else -> "no growth story found yet"
}

/** The heading of the quick check in a Completed row's box: "QUICK CHECK · 29 NOV" (feedback #354). */
fun triageHead(tr: DoneTriage): String = "QUICK CHECK" + (tr.date?.takeIf { it.isNotBlank() }?.let { " · " + skDay(it).uppercase() } ?: "")

/** What the quick check read, in words: "results+annual_report" -> "Read: results, annual report"; null when not recorded. */
fun triageBasis(basis: String?): String? = basis?.split('+', ',')?.map { it.trim().replace('_', ' ') }?.filter { it.isNotEmpty() }
    ?.takeIf { it.isNotEmpty() }?.joinToString(", ", prefix = "Read: ")

private fun failsOnIn(low: String): String? = when {
    "priced" in low -> "priced"
    "capture" in low -> "capture"
    "driver" in low -> "driver"
    else -> null
}

/** A Completed item in plain words. */
fun doneWords(it: DoneItem): DoneWords {
    it.industries?.let { return DoneWords("Industry notes updated", it.trim().replace('_', ' '), DoneTone.Info) }
    val raw = (it.r ?: "").trim()
    val low = raw.lowercase()
    val word = low.split(' ', '(', '+', ':', ',').firstOrNull().orEmpty()
    val rest = raw.drop(word.length).trim()
    val inner = raw.substringAfter("(", "").substringBeforeLast(")", "")
    val flags = flagsIn(raw, it.detail?.flags.orEmpty())
    // "news real", or the filing's subject then the verdict: "news CEO exit (real)" (1 Dec 2026)
    val newsReal = Regex("\\bnews real\\b").containsMatchIn(low) || (word == "news" && "(real)" in low)
    val falseAlarm = "false alarm" in low || "false_alarm" in low  // a run may log the verdict code itself ("false_alarm")
    val integrityOpen = "integrity open" in low
    val read = it.detail?.news.orEmpty()
    val news = when {
        // "news real + false alarm": how many of the filings read are a real problem, when the research on record says
        newsReal && falseAlarm -> read.count { n -> n.v == "real" }.takeIf { n -> n > 0 && read.size > n }
            ?.let { n -> "$n of ${read.size} a real problem" } ?: "some a real problem, some not"
        newsReal -> "a real problem"
        falseAlarm -> "not a real problem"
        else -> null
    }

    // red flags: "A4 dismissed", "review_flag (G2 confirmed; G4 not reviewed: zip)", "review_flag dismissed"
    if (Regex("[a-g]\\d").matches(word) || word in setOf("review_flag", "dismissed", "confirmed", "flag")) {
        if (flags.real.isEmpty() && flags.fine.isEmpty() && !flags.anyFine && flags.open.isNotEmpty())
            return DoneWords("Red flag still open", "${flags.openNames()}: the filing could not be read", DoneTone.Watch, open = true)
        return DoneWords(if (flags.count > 1) "Red flags checked" else "Red flag checked", flags.text().ifEmpty { "checked" },
            if (flags.real.isNotEmpty()) DoneTone.Bad else DoneTone.Good, open = flags.open.isNotEmpty())
    }
    // warning filings (news_reviews): "news false alarm", "news real", "recheck false alarm", "news real + integrity open",
    // or the verdict code alone ("false_alarm", 1 Dec 2026)
    if (news != null && (word == "news" || word == "recheck" || word == "false_alarm")) {
        val tail = if (integrityOpen) "; management integrity question still open" else ""
        // the filing's subject when the run named it: "news CEO exit (real)" -> "CEO exit: a real problem"
        val subject = Regex("^news\\s+(.+?)\\s*\\((?:real|false[ _]alarm)\\)$", RegexOption.IGNORE_CASE).find(raw)?.groupValues?.get(1)
            ?.takeIf { t -> !t.equals("real", true) && !t.startsWith("real", true) }
        return DoneWords(if (newsReal && falseAlarm) "Checked the filings" else "Checked the filing", (subject?.let { t -> "$t: " } ?: "") + news + tail,
            if (newsReal || integrityOpen) DoneTone.Watch else DoneTone.Good, open = integrityOpen)
    }

    val base = when {
        word in setOf("pass", "caution", "fail") || low.startsWith("full review") -> {
            val v = if (word in setOf("pass", "caution", "fail")) word else listOf("caution", "fail", "pass").firstOrNull { v -> v in low.substringAfter("full review") } ?: "caution"
            DoneWords("Full review done", v.replaceFirstChar { c -> c.uppercase() },
                when (v) { "pass" -> DoneTone.Good; "fail" -> DoneTone.Bad; else -> DoneTone.Watch })
        }
        word == "recheck" -> DoneWords("Research refreshed", when {
            Regex("\\+\\s*driver|\\(driver\\)").containsMatchIn(low) -> if (it.dated != 0) "new dated driver found" else "driver noted, date not confirmed"
            "news read" in low -> "warning filings read"
            "no new doc" in low -> "no new filing"
            else -> tidy(rest)
        }, DoneTone.Info)
        // feedback #219: say "found" only when the stock has a verified dated driver on record (it.dated, from the pipeline)
        word == "enrich" -> when {
            "no_concall" in low || "no concall" in low -> DoneWords("Looked for a dated driver", "no earnings call to read", DoneTone.Quiet)
            "none found" in low || it.dated == 0 -> DoneWords("Looked for a dated driver", "none with a confirmed date", DoneTone.Quiet)
            "already had" in low -> DoneWords("Dated driver", "already on record", DoneTone.Info)
            else -> DoneWords("Dated driver found", it.dated?.let { n -> "$n on record" } ?: "", DoneTone.Good)
        }
        // feedback #282: the quick check and first study in plain words (no "first_study" or "no_story" on screen)
        word in setOf("first_study", "story", "no_story", "triage") || low.startsWith("first study") -> {
            // the row's own words decide; the stock's recorded finding only fills in why (it may be a later study)
            val none = "no story" in low || "no_story" in low
            val tr = it.detail?.triage?.takeIf { t -> (t.o == "no_story") == none }
            val res = triageResult(none, failsOnIn(low) ?: tr?.f) + if (!none && "weakening" in low) ", weakening" else ""
            DoneWords(if (word.startsWith("first")) "First study" else "Quick check",
                res + if (!none && "scan" in low) "; outlook written" else "",
                if (none) DoneTone.Quiet else DoneTone.Good)
        }
        word == "scan" -> DoneWords("Outlook scan written", when (val r = tidy(rest).replace("synthesis completed", "summary written")) {
            "gap" -> "a missing part filled"
            "completed" -> ""
            else -> r.replace(Regex("\\bstory\\b(?! weakening)"), "story found")
        }, DoneTone.Info)
        // why the price is down (owner, 30 Nov 2026): "price_break still unknown, no story priced", "price_break real problem"
        word == "price_break" -> {
            val cause = when {
                "real problem" in low -> "a real problem found"
                "sentiment" in low -> "sentiment, no real problem found"
                "market" in low -> "the market or its industry"
                else -> "cause still unknown"
            }
            val story = if ("no story" in low || "no_story" in low) "; " + triageResult(true, failsOnIn(low)) else ""
            DoneWords("Why the price fell", cause + story, if ("real problem" in low) DoneTone.Watch else DoneTone.Info)
        }
        // grading past-due targets and promises (owner, 30 Nov 2026): "graded 2 driver targets delivered"
        word == "graded" -> DoneWords("Targets graded", tidy(rest), DoneTone.Info)
        word == "no_dated_driver" || low.startsWith("no dated") -> DoneWords("Looked for a dated driver", "none with a confirmed date", DoneTone.Quiet)
        word == "no_concall" -> DoneWords("Looked for a dated driver", "no earnings call to read", DoneTone.Quiet)
        low.startsWith("no change") -> DoneWords("Research refreshed", "nothing new" + (tidy(inner).takeIf { s -> s.isNotEmpty() }?.let { s -> ": $s" } ?: ""), DoneTone.Info)
        word == "skipped" -> DoneWords("Skipped", tidy(rest).let { r -> if (r == "same") "nothing new since the last check" else r }, DoneTone.Quiet)
        word == "none" -> DoneWords("Looked for a catalyst", "none found", DoneTone.Quiet)
        word == "researched" || word == "done" || SYMBOL_LIST.matches(raw) -> DoneWords("Research done", "", DoneTone.Info)
        // a task name ("audit ...") becomes its name; any other note is shown whole ("price shock explained by filed Q2 results")
        else -> QUEUE_TASKS[word]?.let { t -> DoneWords(t.first, tidy(rest), DoneTone.Info) } ?: DoneWords("Research done", tidy(raw), DoneTone.Info)
    }
    // what else the run settled on the way: a red flag ("story + flag G4 dismissed") or a warning filing ("+ news false alarm")
    val extra = listOfNotNull(flags.text().takeIf { s -> !flags.none && s.isNotEmpty() }, news?.let { n -> "filing: $n" })
    if (extra.isEmpty()) return base
    return base.copy(result = (listOf(base.result).filter { s -> s.isNotEmpty() } + extra).joinToString("; "),
        tone = if (flags.real.isNotEmpty() && base.tone == DoneTone.Good) DoneTone.Watch else base.tone,
        open = base.open || flags.open.isNotEmpty())
}

/** The filter group of a completed item (feedback #115). */
fun doneGroup(r: String?): String {
    val x = (r ?: "").lowercase()
    val w = x.split(' ', '(', '+', ':', ',').firstOrNull().orEmpty()
    return when {
        w == "pass" -> "Pass"; w == "caution" -> "Caution"; w == "fail" -> "Fail"
        x.startsWith("full review") -> if ("fail" in x) "Fail" else if ("caution" in x) "Caution" else "Pass"
        x.startsWith("review_flag") || "flag" in x || Regex("[a-g]\\d").matches(w) -> "Flags checked"
        x.startsWith("first") || x.startsWith("story") || x.startsWith("no_story") || x.startsWith("triage") -> "First studies"
        x.startsWith("promise_history") || x.startsWith("promise history") -> "Promise history"  // owner, 30 Nov 2026
        x.startsWith("enrich") || x.startsWith("fund_use") -> "Catalyst"
        x.startsWith("recheck") || x.startsWith("news") || x.startsWith("skipped") || "no change" in x -> "Recheck"
        else -> "Other"
    }
}
