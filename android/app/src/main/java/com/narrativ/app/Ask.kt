package com.narrativ.app

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString

/**
 * Ask Narrativ.ai (owner, 1 Dec 2026): a question about the app's own data. It reads only what the app already holds
 * (picks.json: decisions, verdicts, scores, entry zones, analysts, dates to watch; the numbers sheet data/ask_sheet.json for
 * figures, AskMetrics.kt) and never states a fact the data does not.
 *
 *  - A question on a list screen becomes the app's own filters ([AskSpec]): the stocks come from [apply], never from the
 *    model, and the filters used are shown under the answer. The words are read by [parse]; Gemini Nano, where the phone has
 *    it, only fills the filter fields ([fromModel]), each checked against the values that exist.
 *  - On a stock page the three suggested questions are answered from the stock's data ([why], [weakSpot], [next]). A typed
 *    question goes to Gemini Nano with the stock's facts ([facts]); an answer holding a number the facts do not hold is
 *    dropped ([numbersHold]) and the facts' own answer shown instead.
 * This file has no Android dependency so the logic is unit-tested (AskTest).
 */
@Serializable
data class AskSpec(
    val dc: String? = null, val verdict: String? = null, val cv: String? = null,
    val mcapMin: Double? = null, val mcapMax: Double? = null, val setup: String? = null,
    val industries: List<String> = emptyList(), val sector: String? = null, val inZone: Boolean = false,
    val sort: String? = null,
    /** Level index (LEVELS) -> 1 good (its top two grades) or -1 bad (its bottom two). */
    val levels: Map<Int, Int> = emptyMap(),
    /** Only stocks whose research passed a full review. */
    val verified: Boolean = false,
    /** The main reason must name this trigger (P.why): "Promoters buying", "Capacity coming", ... */
    val trigger: String? = null,
    /** "top 5": how many to show. */
    val limit: Int? = null,
    /** Figure filters from the numbers sheet: "ROCE > 20%", "P/E < 15x" (AskMetrics.kt). */
    val where: List<Cond> = emptyList(),
) {
    /** No filter at all: a figure sort ("highest ROE") counts as one, since it keeps only stocks that have the figure. */
    fun isEmpty(): Boolean = this == AskSpec(sort = sort, limit = limit) && AskMetrics.sortOf(sort) == null

    /** The filters in words, as chips under the answer. */
    fun chips(tiers: Map<String, List<String>> = DEFAULT_TIERS): List<String> = listOfNotNull(
        if (verified) "Verified by a full review" else null, trigger?.let { "Reason = $it" }, dc?.let { "Decision = $it" }, verdict?.let { "Verdict = $it" }, cv?.let { "Conviction = $it" },
        mcapMin?.let { "Market cap > ₹${fmt(it, 0)} cr" }, mcapMax?.let { "Market cap < ₹${fmt(it, 0)} cr" },
        setup?.let { "Setup = $it" }, industries.takeIf { it.isNotEmpty() }?.let { "Industry = ${it.joinToString(" or ")}" },
        sector?.let { "Sector = $it" }, if (inZone) "Price inside the entry zone" else null) +
        levels.toSortedMap().map { (i, g) -> "${LEVEL_SHORT[i]} = " + gradeNames(i, g, tiers).joinToString(" or ") } + where.map { it.words() } +
        listOfNotNull(sortWords(sort))

    /** This filter with [o]'s filled in where this one has none (a follow-up narrows the list already shown). */
    fun merge(o: AskSpec): AskSpec = AskSpec(dc ?: o.dc, verdict ?: o.verdict, cv ?: o.cv, mcapMin ?: o.mcapMin, mcapMax ?: o.mcapMax,
        setup ?: o.setup, industries.ifEmpty { o.industries }, sector ?: o.sector, inZone || o.inZone, sort ?: o.sort, o.levels + levels, verified || o.verified, trigger ?: o.trigger, limit ?: o.limit,
        o.where.filter { w -> where.none { it.key == w.key && it.op == w.op } } + where)
}

/** The grade names a good (1: top two) or bad (-1: bottom two) level filter keeps, from the data's tier names. */
fun gradeNames(level: Int, g: Int, tiers: Map<String, List<String>> = DEFAULT_TIERS): List<String> {
    val names = tiers[LEVELS[level]] ?: DEFAULT_TIERS[LEVELS[level]].orEmpty()
    return if (g > 0) names.take(2) else names.drop(3).take(2)
}

/** Sort keys: score (the app's priority), upside (analysts), mc_asc / mc_desc (market cap), day (today's move). */
val ASK_SORTS = listOf("score", "upside", "mc_asc", "mc_desc", "day")
private fun sortWords(s: String?): String? = when (s) {
    "upside" -> "Sorted by analyst upside"; "mc_asc" -> "Smallest first"; "mc_desc" -> "Largest first"
    "day" -> "Sorted by today's move"; else -> AskMetrics.sortWords(s)
}

val DECISIONS = listOf("Buy", "Hold", "Sell", "Strong Sell", "Not rated")
val CONVICTION_LEVELS = listOf("High", "Medium", "Low")
val SETUP_NAMES = listOf("Breakout", "Pullback", "Base", "No setup")

/** A stock's sector, as the Stocks list groups it. */
fun sectorOf(p: P): String? = p.sec ?: p.i?.let { SECTOR_OF[it] }

object Ask {
    private val MONEY = Regex("""(under|below|less than|upto|up to|<|over|above|more than|>)\s*(?:rs\.?|₹|inr)?\s*([\d,]+(?:\.\d+)?)\s*(lakh crore|lakh cr|k crore|k cr|crores?|cr)?\b""")

    /** Whether the question names [name] as whole words ("IT" is not the "it" in "with"). */
    fun has(s: String, name: String): Boolean = Regex("""(?<![a-z0-9])${Regex.escape(name.lowercase())}(?![a-z0-9])""").containsMatchIn(s)

    /** The filters a question names, read from its words (works without a model). */
    fun parse(q: String, picks: List<P>): AskSpec {
        // figure filters and sorts first ("roce above 20", "highest roe", "near 52 week low"); the rest is read without their words
        val fig = AskMetrics.read(" " + q.lowercase().replace("’", "'") + " ")
        val s = fig.rest
        // the first decision named ("holds that might become buys" asks for Holds)
        val dc = listOf("Strong Sell" to """\bstrong sells?\b""", "Not rated" to """\bnot rated\b""", "Buy" to """\bbuys?\b""",
            "Hold" to """\bholds?\b""", "Sell" to """(?<!strong )\bsells?\b""")
            .mapNotNull { (k, r) -> Regex(r).find(s)?.let { k to it.range.first } }.minByOrNull { it.second }?.first
        val verdict = picks.map { it.vd }.filter { it.isNotBlank() }.distinct().sortedByDescending { it.length }
            .firstOrNull { has(s, it) }
        val cv = CONVICTION_LEVELS.firstOrNull { Regex("""\b${it.lowercase()}[- ]conviction\b""").containsMatchIn(s) }
        var lo: Double? = null; var hi: Double? = null
        MONEY.findAll(s).forEach { m ->
            val n = m.groupValues[2].replace(",", "").toDoubleOrNull() ?: return@forEach
            val unit = m.groupValues[3]
            val cr = when {
                unit.startsWith("lakh") -> n * 100_000
                unit.startsWith("k") -> n * 1_000  // "20k cr"; a bare "5k" may be a price
                unit.startsWith("cr") -> n
                else -> return@forEach  // a bare number is not a market cap ("under 500" could be a price)
            }
            if (m.groupValues[1] in setOf("under", "below", "less than", "upto", "up to", "<")) hi = cr else lo = cr
        }
        // "market cap above 5000 cr" read as a figure is the same market-cap filter
        fig.where.filter { it.key == "mcap" }.forEach { c -> if (c.op == ">") lo = c.value else hi = c.value }
        val setup = SETUP_NAMES.firstOrNull { Regex("""\b${it.lowercase()}\b""").containsMatchIn(s) }
        val levels = levelWords(if (verdict != null) s.replace(verdict.lowercase(), " ") else s)
        val inZone = Regex("""entry zone|in (the )?zone|near entry|at entry""").containsMatchIn(s)
        val industries = industriesIn(q, s, picks)
        val sector = if (industries.isNotEmpty()) null else picks.mapNotNull { sectorOf(it) }.distinct().sortedByDescending { it.length }
            .firstOrNull { has(s, it) }
        val sort = fig.sort ?: when {
            Regex("""upside|analyst target""").containsMatchIn(s) -> "upside"
            Regex("""smallest|small first""").containsMatchIn(s) -> "mc_asc"
            Regex("""largest|biggest""").containsMatchIn(s) -> "mc_desc"
            Regex("""today's (move|gain)|gainers|moved today""").containsMatchIn(s) -> "day"
            else -> null
        }
        val verified = Regex("""\bverified\b""").containsMatchIn(s)
        val trigger = TRIGGERS.firstOrNull { (r, _) -> Regex(r).containsMatchIn(s) }?.second
        val limit = Regex("""\btop (\d{1,2})\b""").find(s)?.groupValues?.get(1)?.toIntOrNull()
        // "promoters buying" is now the filing's promoter change (a figure), not the main-reason text
        val trigger2 = if (fig.where.any { it.key == "prom_chg" }) null else trigger
        return AskSpec(dc, verdict, cv, lo, hi, setup, industries, sector, inZone, sort, levels, verified, trigger2, limit, fig.where.filter { it.key != "mcap" })
    }

    /** Everyday words for the main reasons the data gives (P.why starts with these). */
    private val TRIGGERS = listOf(
        """promoters? (are )?(buying|bought|purchas)|insider buying""" to "Promoters buying",
        """mutual funds? (are )?(buying|entering|adding)|\bmf buying""" to "Mutual funds entering",
        """capacity (coming|expansion|addition)|new capacity|expanding capacity""" to "Capacity coming",
        """results? beat|beat (estimates|expectations)|good results""" to "Results beat",
        """(analyst )?(estimates?|eps) (upgraded|upgrades|raised)|upgrades?""" to "Analyst estimates upgraded",
        """revenue (accelerating|growing fast)|sales accelerating""" to "Revenue accelerating",
        """big orders?|order wins?|new orders?""" to "Single order",
        """buyback""" to "Buyback announced")

    // the seven levels in everyday words (index = LEVELS)
    private val LEVEL_WORDS = listOf(
        "stability|stable|safety|balance sheet", "quality|business quality|business|businesses|companies", "valuation|value|valued|price tag",
        "management|promoters?|governance", "momentum|trend|price trend|chart", "discovery|discovered", "outlook|future|prospects")
    private const val GOOD = "very strong|good|strong|high|great|excellent|solid|positive|best|top|healthy|improving|rising"
    private const val BAD = "bad|weak|poor|low|negative|worst|falling|declining|broken|no"

    /** Good / bad level filters a question names: "good outlook but bad momentum", "momentum is weak", "cheap", "low debt". */
    fun levelWords(s: String): Map<Int, Int> {
        val out = linkedMapOf<Int, Int>()
        LEVEL_WORDS.forEachIndexed { i, w ->
            val m = Regex("""\b($GOOD|$BAD)\s+(?:[a-z]+\s+)?($w)\b""").find(s)?.groupValues?.get(1)
                ?: Regex("""\b($w)\s+(?:is\s+|are\s+|looks?\s+)?($GOOD|$BAD)\b""").find(s)?.groupValues?.get(2)
            if (m != null) {
                val good = Regex("""^($GOOD)$""").matches(m)
                // a low or high valuation means cheap or dear: the other way round from every other level
                out[i] = if (i == 2 && (m == "low" || m == "high")) (if (m == "low") 1 else -1) else if (good) 1 else -1
            }
        }
        if (2 !in out) when {
            Regex("""\b(cheap|cheaper|cheapest|undervalued|bargains?|low p/?e|inexpensive)\b""").containsMatchIn(s) -> out[2] = 1
            Regex("""\b(expensive|overvalued|costly|pricey|rich valuation|high p/?e)\b""").containsMatchIn(s) -> out[2] = -1
        }
        if (0 !in out) when {
            Regex("""\b(low debt|debt[- ]free|no debt|zero debt|safe)\b""").containsMatchIn(s) -> out[0] = 1
            Regex("""\b(high debt|heavy debt|risky balance sheet|distressed|fragile)\b""").containsMatchIn(s) -> out[0] = -1
        }
        if (4 !in out) when {
            Regex("""\b(uptrend|going up|price rising|rising price|surging|breaking out)\b""").containsMatchIn(s) -> out[4] = 1
            Regex("""\b(downtrend|going down|price falling|falling price|beaten[- ]down|crashed|crashing)\b""").containsMatchIn(s) -> out[4] = -1
        }
        return out
    }

    // industry words too general to pick an industry by themselves
    private val GENERIC = setOf("other", "products", "product", "services", "service", "equipment", "manufacturing", "industrial",
        "consumer", "diversified", "general", "supplies", "materials", "construction", "trading", "accessories", "infrastructure")

    /** Industries a question names: the whole name, "IT", or a word that starts an industry word ("pharma", "auto", "bank"). */
    fun industriesIn(raw: String, s: String, picks: List<P>): List<String> {
        val names = picks.mapNotNull { it.i }.distinct()
        names.filter { has(s, it) }.takeIf { it.isNotEmpty() }?.let { return it.sortedByDescending { n -> n.length }.take(1) }
        if (Regex("""\bIT\b""").containsMatchIn(raw) || Regex("""\b(software|tech) (stocks|companies|shares)\b""").containsMatchIn(s))
            return names.filter { it.startsWith("IT -") }.sorted()
        val words = Regex("""[a-z]{4,}""").findAll(s).map { it.value }.filter { it !in GENERIC && it !in Typo.COMMON }.toList()
        return names.filter { n ->
            val toks = Regex("""[a-z]{4,}""").findAll(n.lowercase()).map { it.value }.filter { it !in GENERIC }.toList()
            words.any { w -> toks.any { t -> t.startsWith(w) || (w.endsWith("s") && t.startsWith(w.dropLast(1))) } }
        }.sorted()
    }

    /** The stocks the filters keep, sorted. Decisions and verdicts come from the data, never from the model. */
    fun apply(spec: AskSpec, picks: List<P>, sheet: AskSheet = AskSheet.EMPTY): List<P> {
        val figSort = AskMetrics.sortOf(spec.sort)
        val kept = picks.filter { p ->
            (spec.dc == null || p.dc == spec.dc) && (spec.verdict == null || p.vd == spec.verdict) &&
                (spec.cv == null || p.cv == spec.cv) &&
                (spec.mcapMin == null || (p.mc ?: -1.0) > spec.mcapMin) && (spec.mcapMax == null || (p.mc != null && p.mc < spec.mcapMax)) &&
                (spec.setup == null || p.su == spec.setup) && (spec.industries.isEmpty() || p.i in spec.industries) &&
                (spec.sector == null || sectorOf(p) == spec.sector) &&
                (!spec.inZone || inZone(p) == 0) &&
                (!spec.verified || p.vf == "pass") && (spec.trigger == null || p.why?.startsWith(spec.trigger) == true) &&
                spec.levels.all { (i, g) -> p.tier(i).let { t -> if (g > 0) t in 1..2 else t in 4..5 } } &&
                spec.where.all { it.holds(sheet.value(p, it.key)) } &&
                // a figure sort keeps the stocks that have the figure; a lowest multiple must be a real one (above 0)
                (figSort == null || sheet.value(p, figSort.first.key)?.let { v -> figSort.second || figSort.first.key !in POSITIVE_ONLY || v > 0 } == true)
        }
        if (figSort != null) return if (figSort.second) kept.sortedByDescending { sheet.value(it, figSort.first.key) } else kept.sortedBy { sheet.value(it, figSort.first.key) }
        return when (spec.sort) {
            "upside" -> kept.sortedByDescending { it.up ?: Double.NEGATIVE_INFINITY }
            "mc_asc" -> kept.sortedBy { it.mc ?: Double.MAX_VALUE }
            "mc_desc" -> kept.sortedByDescending { it.mc ?: -1.0 }
            "day" -> kept.sortedByDescending { it.d1 ?: Double.NEGATIVE_INFINITY }
            else -> kept.sortedByDescending { it.pr }
        }
    }

    /** Multiples that mean nothing at or below 0 (a loss): "lowest P/E" leaves those out. */
    private val POSITIVE_ONLY = setOf("pe", "pb", "ev_ebitda", "peg")

    /** -1 below the entry zone, 0 inside, 1 above; null without a zone or a price. */
    fun inZone(p: P): Int? {
        val z = p.ez ?: return null
        val pr = p.p ?: return null
        if (z.size < 2) return null
        return when { pr < z[0] -> -1; pr > z[1] -> 1; else -> 0 }
    }

    // ------------------------------------------------------------ model output -> filters

    @Serializable
    private data class Raw(val decision: String? = null, val valuation: String? = null, val conviction: String? = null,
                           @SerialName("mcap_min_cr") val mcapMinCr: Double? = null, @SerialName("mcap_max_cr") val mcapMaxCr: Double? = null,
                           val setup: String? = null, val industry: String? = null, val sector: String? = null,
                           @SerialName("in_entry_zone") val inEntryZone: Boolean? = null, val sort: String? = null,
                           val good: List<String> = emptyList(), val bad: List<String> = emptyList())

    /** The prompt that turns a question into filter fields; every allowed value is listed so nothing else can be named. */
    fun filterPrompt(q: String, picks: List<P>): String {
        val vds = picks.map { it.vd }.filter { it.isNotBlank() }.distinct().sorted()
        val secs = picks.mapNotNull { sectorOf(it) }.distinct().sorted()
        return """
            You turn a question about Indian stocks into a JSON filter for a stock list. Reply with JSON only, no other text.
            Keys (leave a key out when the question does not ask for it):
            "decision": one of ${DECISIONS.joinToString()}
            "valuation": one of ${vds.joinToString()}
            "conviction": one of ${CONVICTION_LEVELS.joinToString()}
            "mcap_min_cr", "mcap_max_cr": market cap in crore rupees (1 lakh crore = 100000)
            "setup": one of ${SETUP_NAMES.joinToString()}
            "sector": one of ${secs.joinToString()}
            "industry": an industry name the question names
            "in_entry_zone": true when the question asks for stocks inside their entry zone
            "sort": one of ${ASK_SORTS.joinToString()}
            "good": levels asked to be strong, from ${LEVEL_SHORT.joinToString()}
            "bad": levels asked to be weak, from ${LEVEL_SHORT.joinToString()}
            Question: $q
        """.trimIndent()
    }

    /** Filter fields from the model's reply: the first JSON object in it, each value kept only when it exists in the data. */
    fun fromModel(reply: String?, picks: List<P>): AskSpec {
        val obj = reply?.let { Regex("""\{[\s\S]*?\}""").find(it)?.value } ?: return AskSpec()
        val r = runCatching { json.decodeFromString<Raw>(obj) }.getOrNull() ?: return AskSpec()
        fun pick(v: String?, from: Collection<String>): String? = v?.trim()?.let { x -> from.firstOrNull { it.equals(x, ignoreCase = true) } }
        return AskSpec(
            dc = pick(r.decision, DECISIONS), verdict = pick(r.valuation, picks.map { it.vd }.filter { it.isNotBlank() }.toSet()),
            cv = pick(r.conviction, CONVICTION_LEVELS),
            mcapMin = r.mcapMinCr?.takeIf { it > 0 }, mcapMax = r.mcapMaxCr?.takeIf { it > 0 },
            setup = pick(r.setup, SETUP_NAMES), industries = listOfNotNull(pick(r.industry, picks.mapNotNull { it.i }.toSet())),
            sector = pick(r.sector, picks.mapNotNull { sectorOf(it) }.toSet()), inZone = r.inEntryZone == true,
            sort = pick(r.sort, ASK_SORTS),
            levels = (r.good.mapNotNull { g -> LEVEL_SHORT.indexOfFirst { it.equals(g.trim(), true) }.takeIf { it >= 0 }?.let { it to 1 } } +
                r.bad.mapNotNull { b -> LEVEL_SHORT.indexOfFirst { it.equals(b.trim(), true) }.takeIf { it >= 0 }?.let { it to -1 } }).toMap())
    }

    // ------------------------------------------------------------ one stock

    private val MON = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    /** "14 Feb 2027" from an ISO date; the text as it is when it is not one. */
    fun day(iso: String?): String {
        val m = Regex("""^(\d{4})-(\d{2})-(\d{2})""").find(iso ?: return "–") ?: return iso
        val (y, mo, d) = m.destructured
        return "${d.toInt()} ${MON.getOrElse(mo.toInt() - 1) { mo }} $y"
    }

    /** A date-to-watch text with its ISO dates in words ("quarter ending 31 Dec 2026"). */
    fun plain(t: String?): String = Regex("""\b\d{4}-\d{2}-\d{2}\b""").replace(t.orEmpty()) { day(it.value) }

    private fun rs(v: Double?): String = "₹" + fmt(v, 2)

    /** The open dates to watch, soonest first. */
    fun dates(p: P): List<Cp2> = p.cp.filter { it.status == "open" && !it.due.isNullOrBlank() && !it.what.isNullOrBlank() }.sortedBy { it.due }

    /** The stock's facts as lines: everything a typed question may be answered from. */
    fun facts(p: P): List<String> = buildList {
        add("Stock: ${p.c} (${p.n})")
        p.dc?.let { add("Decision: $it" + when (p.vf) { "pass" -> ", verified by a full review"; "pending" -> ", research pending"; else -> "" }) }
        p.cv?.let { add("Conviction: $it") }
        if (p.vd.isNotBlank()) add("Valuation verdict: ${p.vd}")
        p.p?.let { add("Price: ${rs(it)}" + (p.d1?.let { d -> " (${pctStr(d)} today)" } ?: "")) }
        p.mc?.let { add("Market cap: ₹${fmt(it, 0)} cr") }
        listOfNotNull(p.i?.let { "Industry: $it" }, sectorOf(p)?.let { "Sector: $it" }).takeIf { it.isNotEmpty() }?.let { add(it.joinToString(" · ")) }
        p.why?.let { add("Main reason: $it") }
        p.su?.let { add("Setup: $it") }
        p.ez?.takeIf { it.size >= 2 }?.let { z ->
            add("Entry zone: ${rs(z[0])} to ${rs(z[1])}" + when (inZone(p)) { 0 -> ", price inside it"; -1 -> ", price below it"; 1 -> ", price above it"; else -> "" })
        }
        p.up?.let { add("Analysts' average target: ${fmt(it, 1)}% above today's price" + (p.na?.let { n -> " ($n analysts)" } ?: "")) }
        scores(p).takeIf { it.isNotEmpty() }?.let { s -> add("Scores out of 100: " + s.joinToString { (n, v) -> "$n $v" }) }
        dates(p).take(4).forEach { add("Date to watch: ${day(it.due)}, ${plain(it.what)}") }
    }

    /** (level, score) for each level the stock was scored at. */
    fun scores(p: P): List<Pair<String, Int>> = p.sc.mapIndexedNotNull { i, v -> v?.let { LEVEL_SHORT.getOrNull(i)?.let { n -> n to v } } }

    /** "Why Buy?": verdict, the main reason, the price against the entry zone, the weak spot and the next date. */
    fun why(p: P): List<String> = buildList {
        val verdict = p.vd.ifBlank { null }
        add(listOfNotNull(p.dc?.let { "Decision $it" }, verdict, p.cv?.let { "conviction $it" }).joinToString(", ") +
            when (p.vf) { "pass" -> ". Verified by a full review."; "pending" -> ". Research pending."; else -> "." })
        p.why?.let { add("Reason: $it.") }
        p.ez?.takeIf { it.size >= 2 && p.p != null }?.let { z ->
            val w = when (inZone(p)) { 0 -> "inside"; -1 -> "below"; else -> "above" }
            add("Price ${rs(p.p)} is $w the entry zone ${rs(z[0])} to ${rs(z[1])}.")
        }
        weakest(p)?.let { (n, v) -> add("Weak spot: $n, its lowest score ($v of 100).") }
        dates(p).firstOrNull()?.let { add("Next: ${plain(it.what)}, ${day(it.due)}.") }
    }

    private fun weakest(p: P): Pair<String, Int>? = scores(p).minByOrNull { it.second }

    /** "What's the weak spot?": the two lowest scores. */
    fun weakSpot(p: P): List<String> {
        val low = scores(p).sortedBy { it.second }.take(2)
        if (low.isEmpty()) return listOf("No scores for ${p.c} yet.")
        return low.map { (n, v) -> "$n: $v of 100." } + listOfNotNull(if (p.tb == 1) "The price trend is broken." else null)
    }

    /** "What's next?": the open dates to watch, soonest first. */
    fun next(p: P): List<String> = dates(p).take(4).map { "${day(it.due)}: ${plain(it.what)}." }.ifEmpty { listOf("No dates to watch for ${p.c}.") }

    /** The prompt for a typed question about one stock: its facts and the rules. */
    fun stockPrompt(q: String, p: P): String = """
        Answer the question about the Indian stock ${p.c} using only the facts below, in at most 3 short sentences.
        Use only numbers that appear in the facts, written the same way. If the facts do not answer it, reply exactly: NO_ANSWER
        Never forecast prices or returns and never give advice beyond the facts.
        Facts:
        ${facts(p).joinToString("\n")}
        Question: $q
    """.trimIndent()

    private val DATE = Regex("""\b(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* (\d{4})\b""")
    private val NUM = Regex("""([-−+]?)\d[\d,]*(?:\.\d+)?(\s?%)?""")
    private val SPELLED = Regex("""\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|lakh|crore|million|billion|double|twice|triple|percent)\b""", RegexOption.IGNORE_CASE)

    /** A number as compared: sign (a minus only), value without commas or trailing zeros, and whether it is a percentage. */
    private fun tokens(t: String): Set<String> = NUM.findAll(t).map { m ->
        val v = m.value.trimEnd('%', ' ').trimStart('-', '−', '+').replace(",", "").let { if (it.contains('.')) it.trimEnd('0').trimEnd('.') else it }
        (if (m.groupValues[1] == "-" || m.groupValues[1] == "−") "-" else "") + v + if (m.groupValues[2].isNotEmpty()) "%" else ""
    }.toSet()

    private fun dates(t: String): Set<String> = DATE.findAll(t).map { "${it.groupValues[1].toInt()} ${it.groupValues[2]} ${it.groupValues[3]}" }.toSet()

    /** Whether every number in [answer] matches the facts: whole dates must be a date in the facts, a percentage a percentage,
     *  a negative number a negative one; a number written in words is not accepted (it cannot be checked). */
    fun numbersHold(answer: String, facts: List<String>): Boolean {
        if (SPELLED.containsMatchIn(answer)) return false
        val f = facts.joinToString("\n")
        if (!dates(f).containsAll(dates(answer))) return false
        return tokens(DATE.replace(f, " ")).containsAll(tokens(DATE.replace(answer, " ")))
    }
}
