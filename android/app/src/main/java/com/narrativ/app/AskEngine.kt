package com.narrativ.app

import kotlinx.serialization.decodeFromString

/**
 * Ask Narrativ.ai, the conversation (owner, 1 Dec 2026: "understand the questions first and try hard to give a solution;
 * understand typos and grammatical errors, ask doubt if not clear, hold memory of the chat, break the question down").
 *
 * The app does the thinking; a model, where there is one, only helps read the words (AskUi.kt). Each turn:
 *  1. [Typo.fix] corrects misspelt words to the nearest word the app knows (stock codes, company names, industries, level
 *     and grade names, everyday words), so grammar and spelling stop mattering.
 *  2. [AskEngine.read] turns the words into a [Reading]: find stocks (filters), one or two stocks with the topics asked about
 *     (several topics in one question are answered one by one), a comparison, a price forecast (not made), or a question back.
 *     [AskMemory] supplies "it" (the stock in focus), "the first one" (the last list) and the filters already on.
 *  3. A vague or ambiguous question gets one question back with choices to tap; after two in a row the best guess is answered
 *     and the guess said.
 *  4. [AskEngine.respond] answers from the app's data only: picks.json, the stock's own page ([StockText]) and the numbers
 *     sheet ([AskSheet], AskMetrics.kt: figure filters, sorts and a stock's figures).
 * No Android dependency: unit-tested with the question set [AskCases] (AskEngineTest).
 */
object Typo {
    /** Everyday and app words that are never "corrected" into a stock. */
    val COMMON: Set<String> = ("a an the is are was were be been am do does did doing done have has had what which who whom whose " +
        "why how when where there here this that these those it its they them their i me my we us our you your he she his her " +
        "and or but if then than so too also only just not no yes all any some more most less least few many much very " +
        "show list give find tell get see compare versus vs between with without about of in on at to for from by into over under " +
        "above below up down out off again same other another each every both either neither one two three first second third last next " +
        "stock stocks share shares company companies firm business businesses market markets sector sectors industry industries " +
        "price prices cheap cheaper cheapest expensive costly value valued valuation undervalued overvalued good better best bad worse " +
        "worst strong stronger weak weaker high higher low lower great top poor solid positive negative healthy improving rising falling " +
        "declining broken quality outlook momentum stability stable management promoter promoters governance discovery discovered future " +
        "prospects trend chart buy buys hold holds sell sells rated rating ratings decision verdict conviction setup entry zone breakout " +
        "pullback base analyst analysts target targets upside downside risk risks risky danger concern concerns worry wrong plan plans " +
        "expansion capex debt safe safety balance sheet profit profits revenue sales growth results quarter quarters date dates when " +
        "upcoming event events news why reason reasons weak spot weakness should would could will can may might must double triple " +
        "forecast predict prediction return returns money invest investing investment worth doing going make makes made sell sold " +
        "products product service services cap small mid large smallest largest biggest crore lakh cr please thanks thank ok okay " +
        "like such kind sort order sorted first explain meaning mean means define term terms suggest recommend pick picks idea ideas " +
        "today now currently recent latest new old year years month months week weeks day days something anything nothing everything " +
        "dose want wants need needs know think looking look looks able lot lots really still even well way ways thing things time " +
        "right wrong sure maybe please help hello hey hi tell said say says ask asked answer question questions mean meant thing " +
        "people person someone anyone place part parts point points number numbers name names case cases fact facts " +
        "free real gain gains loss losses fall fell rise rose high highs lows long short term terms ever never always often " +
        "rate rates app did pls plz thx bro sir tomorrow small cap caps penny dividend dividends portfolio holdings peers peer " +
        "competitors rivals honest everything overview summary both become might whats hows thats ones guys yeah yes")
        .split(" ").filter { it.isNotBlank() }.toSet()

    /** Damerau-Levenshtein (optimal string alignment) distance, capped at [max] + 1. */
    fun dist(a: String, b: String, max: Int = 2): Int {
        if (kotlin.math.abs(a.length - b.length) > max) return max + 1
        val d = Array(a.length + 1) { IntArray(b.length + 1) }
        for (i in 0..a.length) d[i][0] = i
        for (j in 0..b.length) d[0][j] = j
        for (i in 1..a.length) {
            var rowMin = Int.MAX_VALUE
            for (j in 1..b.length) {
                val c = if (a[i - 1] == b[j - 1]) 0 else 1
                var v = minOf(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c)
                if (i > 1 && j > 1 && a[i - 1] == b[j - 2] && a[i - 2] == b[j - 1]) v = minOf(v, d[i - 2][j - 2] + 1)
                d[i][j] = v; rowMin = minOf(rowMin, v)
            }
            if (rowMin > max) return max + 1
        }
        return d[a.length][b.length]
    }

    /** The question with misspelt words corrected, and the corrections made (word -> corrected word). App words win ties
     *  over stock codes and company names; a word of three letters or fewer, a number or a known word is left as it is. */
    fun fix(q: String, vocab: AskVocab): Pair<String, List<Pair<String, String>>> {
        val fixes = mutableListOf<Pair<String, String>>()
        val out = Regex("""[A-Za-z][A-Za-z']*""").replace(q) { m ->
            val w = m.value; val lw = w.lowercase()
            if (lw.length <= 3 || '\'' in lw || lw in vocab.words) return@replace w
            val max = if (lw.length <= 7) 1 else 2
            // a stock code or company-name word only one letter off: an unknown everyday word must not turn into a stock
            val best = vocab.byLen(lw.length, max).mapNotNull { c ->
                dist(lw, c, max).takeIf { it <= (if (c in vocab.terms) max else if (lw.length >= 6) 1 else -1) }?.let { c to it }
            }.minWithOrNull(compareBy<Pair<String, Int>> { it.second }.thenBy { if (it.first in vocab.terms) 0 else 1 }.thenBy { it.first })
            if (best == null) w else { fixes += w to best.first; best.first }
        }
        return out to fixes
    }
}

/** The words the app knows: [terms] (everyday and app words, industries, grades) and stock codes and company-name words. */
class AskVocab(picks: List<P>, tiers: Map<String, List<String>>) {
    val terms: Set<String> = buildSet {
        addAll(Typo.COMMON)
        (tiers.values.flatten() + DEFAULT_TIERS.values.flatten() + LEVEL_SHORT + LEVEL_TITLES + DECISIONS + CONVICTION_LEVELS + SETUP_NAMES +
            picks.mapNotNull { it.i } + picks.mapNotNull { sectorOf(it) } + picks.map { it.vd })
            .forEach { t -> Regex("""[a-z]{2,}""").findAll(t.lowercase()).forEach { add(it.value) } }
        addAll(AskMetrics.TERMS)
        addAll(listOf("pharma", "pharmaceutical", "banks", "bank", "banking", "auto", "autos", "metal", "metals", "power", "cement",
            "chemical", "chemicals", "realty", "textile", "textiles", "fmcg", "telecom", "defence", "defense", "software", "hardware"))
    }
    val words: Set<String> = terms + picks.flatMap { p ->
        listOf(p.c.lowercase()) + Regex("""[a-z]{4,}""").findAll(p.n.lowercase()).map { it.value }.take(2).toList()
    }
    private val lens = words.groupBy { it.length }
    fun byLen(n: Int, max: Int): List<String> = (n - max..n + max).flatMap { lens[it].orEmpty() }
}

/** What a stock question asks about. */
enum class Topic(val label: String) {
    BUSINESS("What they do"), GOING("How it's going"), WHY("Why this rating"), WEAK("Weak spot"), RISKS("Risks"), PLANS("Plans"),
    NEXT("Dates to watch"), VALUATION("Valuation"), MOMENTUM("Momentum"), OUTLOOK("Outlook"), QUALITY("Quality"),
    STABILITY("Stability"), MANAGEMENT("Management"), DISCOVERY("Discovery"), ANALYSTS("Analysts"), PRICE("Price"),
    /** Named figures from the numbers sheet (Reading.metrics): "what is its ROE", "debt to equity", "52 week high". */
    FIGURES("Figures")
}

/** What the stock's own page holds beyond picks.json (data/fin/<symbol>.json): the Story and each level's grade and reason. */
data class StockText(val what: String? = null, val going: String? = null, val plans: List<String> = emptyList(),
                     val risks: List<String> = emptyList(), val breaks: String? = null, val levelWhy: Map<Int, String> = emptyMap(),
                     val summary: String? = null) {
    companion object {
        fun of(d: Detail?): StockText? {
            d ?: return null
            val n = d.narrativ
            val plans = (n?.next?.changing.orEmpty().ifEmpty { n?.plans.orEmpty() }).map { p -> p.text + (p.due?.let { " (by ${Ask.day(it)})" } ?: "") }
            val levelRisks = d.levels.values.flatMap { it.risks }.map { it.text }
            return StockText(
                what = n?.what?.takeIf { it.isNotBlank() }, going = n?.going?.text?.takeIf { it.isNotBlank() }, plans = plans,
                risks = (n?.risks.orEmpty() + levelRisks).filter { it.isNotBlank() }.distinct(),
                breaks = n?.next?.watch?.breaks,
                levelWhy = LEVELS.withIndex().mapNotNull { (i, k) -> d.levels[k]?.why?.takeIf { it.isNotBlank() }?.let { i to it } }.toMap(),
                summary = d.stock.summary?.takeIf { it.isNotBlank() })
        }
    }
}

/** A choice under a question back: tapping it asks [q] (written so the app reads it the intended way). */
data class AskChoice(val label: String, val q: String)

/** The conversation so far: the stock in focus ("it"), the last list in order ("the first one"), the filters on, and how many
 *  questions back in a row. [lock]: asked from a stock's page, so every answer is about that stock only. */
data class AskMemory(val focus: String? = null, val list: List<String> = emptyList(), val filters: AskSpec = AskSpec(),
                     val clarified: Int = 0, val recent: List<String> = emptyList(), val lock: String? = null) {
    /** After an answer about [syms]: they lead the stocks talked about ("compare both"). */
    fun talked(syms: List<String>): List<String> = (syms + recent).distinct().take(4)
}

/** How a question was read. [key] is a short form for the question set and the agreement check. */
data class Reading(val kind: Kind, val stocks: List<String> = emptyList(), val topics: List<Topic> = emptyList(),
                   val spec: AskSpec = AskSpec(), val refine: Boolean = false, val ask: String? = null,
                   val choices: List<AskChoice> = emptyList(), val fixes: List<Pair<String, String>> = emptyList(),
                   val guess: String? = null, val metrics: List<String> = emptyList()) {
    enum class Kind { FIND, STOCK, COMPARE, FORECAST, CLARIFY, HELP, EXPLAIN, PEERS, SMALL, SCOPE }

    fun key(): String = when (kind) {
        Kind.FIND -> "find" + (if (refine) "+" else "") + " " + specKey(spec)
        Kind.STOCK -> "stock ${stocks.joinToString(",")} ${topics.joinToString(",") { it.name.lowercase() }}" + mKey()
        Kind.COMPARE -> "compare ${stocks.joinToString(",")}" + mKey()
        Kind.FORECAST -> "forecast" + if (stocks.isNotEmpty()) " ${stocks.joinToString(",")}" else ""
        Kind.CLARIFY -> "clarify"
        Kind.HELP -> "help"
        Kind.EXPLAIN -> "explain ${ask.orEmpty()}"
        Kind.PEERS -> "peers ${stocks.joinToString(",")}"
        Kind.SMALL -> "small"
        Kind.SCOPE -> "scope"
    }.trim()

    private fun mKey(): String = if (metrics.isEmpty()) "" else " m=" + metrics.joinToString(",")

    companion object {
        fun specKey(s: AskSpec): String = listOfNotNull(
            s.dc?.let { "dc=$it" }, s.verdict?.let { "vd=$it" }, s.cv?.let { "cv=$it" }, s.mcapMin?.let { "mc>${it.toLong()}" },
            s.mcapMax?.let { "mc<${it.toLong()}" }, s.setup?.let { "setup=$it" },
            s.industries.takeIf { it.isNotEmpty() }?.let { "ind=${it.joinToString("|")}" }, s.sector?.let { "sec=$it" },
            if (s.inZone) "zone" else null, s.sort?.let { "sort=$it" }, if (s.verified) "verified" else null,
            s.trigger?.let { "why=$it" }, s.limit?.let { "top=$it" }).plus(
            s.levels.toSortedMap().map { (i, g) -> "${LEVELS[i]}${if (g > 0) "+" else "-"}" }).plus(
            s.where.map { "${it.key}${it.op}${fmtKey(it.value)}" }).joinToString(" ")

        private fun fmtKey(v: Double): String = if (v == Math.floor(v) && kotlin.math.abs(v) < 1e12) v.toLong().toString() else v.toString()
    }
}

/** One block of an answer. */
sealed class AskBlock {
    data class Text(val text: String, val label: String? = null) : AskBlock()
    data class Stocks(val syms: List<String>, val total: Int, val chips: List<String>) : AskBlock()
    data class Table(val head: List<String>, val rows: List<List<String>>, val better: Set<Pair<Int, Int>> = emptySet()) : AskBlock()
}

/** An answer: its blocks, choices to tap, the memory after it, and the facts its numbers must match. */
data class AskReply(val blocks: List<AskBlock>, val choices: List<AskChoice> = emptyList(), val memory: AskMemory,
                    val facts: List<String> = emptyList(), val note: String? = null)

/** The data an answer may use. */
class AskData(val picks: List<P>, val tiers: Map<String, List<String>> = DEFAULT_TIERS, val sheet: AskSheet = AskSheet.EMPTY) {
    val bySym: Map<String, P> = picks.associateBy { it.s }
    val vocab = AskVocab(picks, tiers)
    private val byCode = picks.groupBy { it.c.lowercase() }
    private fun nameWords(p: P) = Regex("""[a-z]+""").findAll(p.n.lowercase()).map { it.value }.toList()
    private val byFirst = picks.groupBy { nameWords(it).firstOrNull().orEmpty() }
    private val byTwo = picks.groupBy { nameWords(it).take(2).joinToString(" ") }
    private val codes = byCode.keys.toList()


    /** Stocks the words name, in order: a code ("caplipoint", "IOC"), a company's first two name words ("tata motors"), or a
     *  first name word nothing else shares ("syrma"). A name several stocks share comes back as one group to ask about. */
    fun mentions(raw: String, fixed: String): List<List<P>> {
        val out = mutableListOf<List<P>>()
        val rawTokens = Regex("""[A-Za-z][A-Za-z0-9&-]*""").findAll(raw).map { it.value }.toList()
        val toks = Regex("""[a-z][a-z0-9&-]*""").findAll(fixed.lowercase()).map { it.value }.toList()
        var i = 0
        while (i < toks.size) {
            val t = toks[i]; val two = if (i + 1 < toks.size) "$t ${toks[i + 1]}" else null
            val upper = rawTokens.getOrNull(i)?.let { it.length >= 2 && it == it.uppercase() && it.any(Char::isLetter) } == true
            val joined = two?.replace(" ", "")
            when {
                two != null && t !in Typo.COMMON && byTwo[two] != null -> { out += byTwo.getValue(two); i += 2; continue }
                // "talbros auto" -> TALBROAUTO: two words run together, one letter off a code
                joined != null && joined.length >= 7 && t !in vocab.terms && toks[i + 1] !in Typo.COMMON &&
                    codes.firstOrNull { Typo.dist(joined, it, 1) <= 1 } != null -> {
                    out += byCode.getValue(codes.first { Typo.dist(joined, it, 1) <= 1 }); i += 2; continue
                }
                byCode[t] != null && (t !in Typo.COMMON || upper) -> out += byCode.getValue(t)
                t.length >= 4 && t !in vocab.terms && byFirst[t] != null -> out += byFirst.getValue(t)
                // "sbi" -> SBIN, SBICARD, SBILIFE: a short word that starts codes (asked about when several)
                t.length >= 3 && t !in vocab.terms && t !in Typo.COMMON ->
                    codes.filter { it.startsWith(t) }.takeIf { it.size in 1..6 }?.let { m -> out += m.flatMap { byCode.getValue(it) } }
            }
            i++
        }
        return out.distinctBy { g -> g.joinToString { it.s } }
    }

    fun tierName(p: P, level: Int): String? = p.tier(level).takeIf { it > 0 }?.let { (tiers[LEVELS[level]] ?: DEFAULT_TIERS[LEVELS[level]])?.getOrNull(it - 1) }
}

object AskEngine {
    private val TOPIC_WORDS: List<Pair<Topic, Regex>> = listOf(
        Topic.BUSINESS to Regex("""wh?at (does|do|dose|is) (?:[a-z0-9&-]+ ){1,3}(do|make|makes|sell|sells|does)\b|\bwhat\b[^?]{0,30}\b(do|does|make|makes|sell|sells)\s*\??\s*$|\bbusiness\b(?!\s+(good\s+)?quality)|what they do|what it does|\bproducts?\b|about (the )?company|\bwhat is (it|this)\b(?!'s)|tell me about"""),
        Topic.GOING to Regex("""how('s| is| are)? (it|this|the business|business|they|the company|things) (doing|going)|\bhow (is|are|'s) [a-z0-9&-]+ (doing|performing)\b|\bresults?\b|\bprofits?\b|\brevenue\b|\bsales\b|\bearnings\b|\bquarter"""),
        Topic.WHY to Regex("""\bwhy\b.*\b(buy|hold|sell|rated|rating|recommend)|\brating\b|\bdecision\b|should i (buy|sell|hold)|is (it|this|[a-z0-9&-]+) (a|an) (good )?(buy|hold|sell)\b|\bis (it|this|[a-z0-9&-]+) (good|bad|worth|any good)\b|\bbuy or (not|sell)\b|\bverdict\b"""),
        Topic.WEAK to Regex("""weak spot|weakness|weakest|\bworst\b|bad about|downside of"""),
        Topic.RISKS to Regex("""\brisks?\b|risky|go wrong|went wrong|\bconcerns?\b|\bworr(y|ies)\b|red flags?|\bdanger"""),
        Topic.PLANS to Regex("""\bplans?\b|expansion|\bcapex\b|new (plant|unit|factory|product|capacity)|\bpipeline\b|\bgrowing\b"""),
        Topic.NEXT to Regex("""\bnext\b(?!\s+(year|years|month|months))|\bwhen\b|\bdates?\b|upcoming|\bevents?\b|what to watch|watch for"""),
        Topic.VALUATION to Regex("""\bcheap|\bexpensive|valuation|\bvalued?\b|undervalued|overvalued|\bp/?e\b|price to earnings"""),
        Topic.MOMENTUM to Regex("""momentum|\btrend|\bchart\b|why is (it|the price) (down|falling|up|rising)|price (falling|rising|down|up)|\bfalling\b"""),
        Topic.OUTLOOK to Regex("""outlook|\bfuture\b|prospects|\btriggers?\b|catalysts?|growth (ahead|prospects)"""),
        Topic.QUALITY to Regex("""\bquality\b|\broce\b|\bmargins?\b"""),
        Topic.STABILITY to Regex("""stability|\bstable\b|\bdebt\b|balance sheet|\bsafe\b|bankrupt"""),
        Topic.MANAGEMENT to Regex("""management|promoters?|\bceo\b|governance|\bboard\b"""),
        Topic.DISCOVERY to Regex("""discovery|discovered|institutions|mutual funds?|\bfiis?\b|\bdiis?\b|who owns|ownership"""),
        Topic.ANALYSTS to Regex("""analysts?|\btarget\b|upside"""),
        Topic.PRICE to Regex("""\bentry\b|buy (it )?at|what price|\bprice\b(?!\s+target)|\bstop\b|\bexit\b"""),
    )
    private val FORECAST = Regex("""\bwill\s+(go|rise|fall|grow|jump|crash|shoot)\b|\btomorrow\b|\bdouble\b|\btriple\b|multibagger|will (it|this|they|[a-z]+) (go|rise|fall|grow|hit|reach|make)|\bpredict|\bforecast|how much will|price (in|by|next) (\d|a |next|20)|future price""")
    private val COMPARE = Regex("""\bcompare\b|\bvs\.?\b|\bversus\b|better than|\bor\b.*\bbetter\b|which is better|difference between""")
    private val REFINE = Regex("""\bonly\b|\bfilter\b|\bof (these|them|those)\b|\bamong (these|them|those)\b|\btoo\b|\balso\b|\bwhich of\b|\bthese\b|\bthose\b|\bthem\b|\bnarrow|\bjust the\b|\bfrom (these|this list)\b""")
    private val VAGUE = Regex("""\b(good|best|top|great|nice) (stocks?|shares?|companies|picks?|ideas?)\b|what should i buy|\bsuggest|\brecommend|\bstocks? to buy\b|\bany ideas\b|^\s*(good|best|top) ones?\??\s*$""")
    private val ORDINALS = listOf("first" to 0, "1st" to 0, "second" to 1, "2nd" to 1, "third" to 2, "3rd" to 2, "fourth" to 3, "4th" to 3,
        "fifth" to 4, "5th" to 4)
    private val IT_WORDS = Regex("""\b(it|this|that one|that stock|this one|this stock|this company|the company|the stock|its|it's)\b""")
    // words that make a question about the stock list, not the stock in focus
    private val LIST_WORDS = Regex("""\b(stocks|shares|companies|companys|names|which|list|show|any (stocks?|shares?|compan\w+|names?)|find|top \d+|all the)\b""")
    // on a stock's page only words that plainly ask for other stocks do ("show me the risks" is about the page's stock)
    private val LOCK_LIST_WORDS = Regex("""\b(stocks|companies|companys|other (stocks?|shares?|compan\w+)|any (stocks?|shares?|compan\w+)|top \d+|all the)\b""")
    private val EXPLAIN = Regex("""\bwhat (is|are|does) (an? |the )?(.+?)( mean| means| stand for)?\s*\??\s*$|\bexplain\b|\bmeaning of\b|\bdefine\b|what do you mean by""")
    private val EVERYTHING = Regex("""\beverything\b|\boverview\b|\bsummary\b|full picture|all about|in short""")
    private val PEERS = Regex("""\bpeers?\b|competitors?|\brivals?\b|similar (stocks|companies)|(vs|versus|compared to|than) (the )?(industry|sector|others)""")
    private val CAPS = Regex("""\b(small|mid|large)[- ]?caps?\b""")
    private val THANKS = Regex("""^\s*(thanks?( you)?|thx|ty|great thanks|cool thanks)\W*$""")
    private val NOD = Regex("""^\s*(ok|okay|k|hmm+|cool|nice|great|fine|alright|yes|no|yeah|nope|lol)\W*$""")
    private val HELLO = Regex("""^\s*(hi|hello|hey|hii+|namaste|good (morning|evening|afternoon))\W*$""")

    /** The stock an ordinal or "the last one" points at in the last list. */
    private fun ordinal(s: String, mem: AskMemory): String? {
        if (mem.list.isEmpty()) return null
        Regex("""\b(?:no\.?|number|#)\s*(\d{1,2})\b""").find(s)?.groupValues?.get(1)?.toIntOrNull()?.let { return mem.list.getOrNull(it - 1) }
        if (Regex("""\b(last|bottom) one\b""").containsMatchIn(s)) return mem.list.last()
        if (Regex("""\b(top|first) one\b""").containsMatchIn(s)) return mem.list.first()
        // "the first one", "second stock", "the 3rd": not "smallest first"
        return ORDINALS.firstOrNull { (w, _) -> Regex("""\b(the )?$w (one|stock|company|share|name)\b|\bthe $w\s*[?.!]?\s*$""").containsMatchIn(s) }?.let { mem.list.getOrNull(it.second) }
    }

    /** Reads one question in the light of the conversation so far. On a stock's page ([AskMemory.lock]) every reading is about
     *  that stock; one about other stocks or a list reads as [Reading.Kind.SCOPE]. */
    fun read(q: String, d: AskData, mem: AskMemory): Reading {
        val lock = mem.lock ?: return readAny(q, d, mem, false)
        val m = mem.copy(focus = lock, list = emptyList())
        val (fixed, _) = Typo.fix(q, d.vocab)
        val groups = d.mentions(q, fixed)
        if (groups.any { g -> g.none { it.s == lock } } || ordinalWord(" " + fixed.lowercase() + " ")) return Reading(Reading.Kind.SCOPE, stocks = listOf(lock))
        // a name several stocks share, this one among them ("tata motors" on its page): this one
        val q2 = groups.firstOrNull { it.size > 1 }?.let { g -> q.replace(Regex("""(?i)\b${Regex.escape(sharedWords(g, q))}\b"""), d.bySym[lock]?.c ?: lock) } ?: q
        return scoped(readAny(q2, d, m, true), m)
    }

    /** [r] kept to the page's stock when Ask was opened on one; anything else reads as [Reading.Kind.SCOPE]. */
    fun scoped(r: Reading, mem: AskMemory): Reading {
        val lock = mem.lock ?: return r
        val out = Reading(Reading.Kind.SCOPE, stocks = listOf(lock), fixes = r.fixes)
        return when (r.kind) {
            Reading.Kind.STOCK, Reading.Kind.PEERS -> if (r.stocks.isNotEmpty() && r.stocks.all { it == lock }) r else out
            Reading.Kind.FORECAST -> if (r.stocks.all { it == lock }) r.copy(stocks = listOf(lock)) else out
            Reading.Kind.FIND, Reading.Kind.COMPARE, Reading.Kind.CLARIFY -> out
            Reading.Kind.EXPLAIN, Reading.Kind.SMALL, Reading.Kind.HELP, Reading.Kind.SCOPE -> r
        }
    }

    @Suppress("CyclomaticComplexMethod", "LongMethod", "ReturnCount")
    private fun readAny(q: String, d: AskData, mem: AskMemory, locked: Boolean): Reading {
        val (fixed, fixes) = Typo.fix(q, d.vocab)
        val s = " " + fixed.lowercase().replace("’", "'").replace(Regex("""\s+"""), " ")
            .replace(Regex("""\bwhat'?s\b"""), "what is").replace(Regex("""\bhow'?s\b"""), "how is").replace(Regex("""\bthat'?s\b"""), "that is") + " "
        val bare = s.trim()
        when {
            THANKS.matches(bare) -> return Reading(Reading.Kind.SMALL, ask = "Glad to help.")
            HELLO.matches(bare) -> return Reading(Reading.Kind.SMALL, ask = "Hello. Ask about any stock, or for a list.")
            NOD.matches(bare) -> return Reading(Reading.Kind.SMALL, ask = "Anything else?")
        }
        // stocks named, then "the first one" / "it" / "both"
        val groups = d.mentions(q, fixed)
        groups.firstOrNull { it.size > 1 }?.let { g ->
            return Reading(Reading.Kind.CLARIFY, ask = "Which one do you mean?", fixes = fixes,
                choices = g.sortedByDescending { it.mc ?: 0.0 }.take(4).map { p -> AskChoice("${p.c} · ${p.n}", q.replace(Regex("""(?i)\b${Regex.escape(sharedWords(g, q))}\b"""), p.c).let { if (it == q) "${p.c} $q" else it }) })
        }
        val named = groups.map { it.first().s }.toMutableList()
        ordinal(s, mem)?.let { if (it !in named) named += it }
        val refersIt = IT_WORDS.containsMatchIn(s)
        val listQ = (if (locked) LOCK_LIST_WORDS else LIST_WORDS).containsMatchIn(s)
        if (named.isEmpty() && refersIt && mem.focus != null) named += mem.focus
        // figures named ("roe", "debt to equity", "52 week high"): a level topic the figure word alone set is replaced by the figures
        val figKeys = AskMetrics.askedOf(s)
        val sNoFig = AskMetrics.mentions(s).fold(s) { acc, (_, r) -> acc.substring(0, r.first) + " ".repeat(r.last - r.first + 1) + acc.substring(r.last + 1) }
        var topics = TOPIC_WORDS.filter { (t, r) -> r.containsMatchIn(s) && (t !in FIGURE_SET || r.containsMatchIn(sNoFig)) }.map { it.first }
        if (EVERYTHING.containsMatchIn(s)) topics = listOf(Topic.BUSINESS, Topic.GOING, Topic.WHY, Topic.RISKS)
        if (Topic.GOING in topics && Regex("""\b(doing|going)\b""").containsMatchIn(s)) topics = topics - Topic.BUSINESS
        // filters from the words, without the named stocks' own names ("talbros auto" is a stock, not the auto industry)
        val nameWords = named.mapNotNull { d.bySym[it] }.flatMap { p -> listOf(p.c.lowercase()) + Regex("""[a-z]{3,}""").findAll(p.n.lowercase()).map { it.value } }
        val forSpec = if (nameWords.isEmpty()) fixed else Regex("""[A-Za-z][A-Za-z0-9&-]*""").replace(fixed) { m ->
            val w = m.value.lowercase()
            if (w.length >= 3 && w !in Typo.COMMON && nameWords.any { it.startsWith(w) }) " " else m.value
        }
        val spec = Ask.parse(forSpec, d.picks)
        if (figKeys.isNotEmpty()) topics = if (AskMetrics.keysIn(s).isNotEmpty()) listOf(Topic.FIGURES) + topics else topics + Topic.FIGURES
        // a figure filter or sort with no stock named ("roce above 20", "highest roe") asks for a list, even with a stock in focus
        val figList = named.isEmpty() && !refersIt && (spec.where.isNotEmpty() || AskMetrics.sortOf(spec.sort) != null)

        // terms: "what is deep value", "what does momentum mean", "explain outlook"
        // with a stock in focus, "what is the outlook" asks about that stock unless the words ask for a meaning
        val meaning = Regex("""\bmeans?\b|\bmeaning\b|\bexplain\b|\bdefine\b""").containsMatchIn(s)
        if (named.isEmpty() && EXPLAIN.containsMatchIn(s)) term(s)?.takeIf { meaning || mem.focus == null || listQ || '|' in it }?.let { return Reading(Reading.Kind.EXPLAIN, ask = it, fixes = fixes) }
        // "what is roce", "what does debt to equity mean": the figure's meaning
        if (named.isEmpty() && !figList && EXPLAIN.containsMatchIn(s) && (meaning || mem.focus == null || listQ))
            AskMetrics.keysIn(s).singleOrNull()?.let { return Reading(Reading.Kind.EXPLAIN, ask = "m:$it", fixes = fixes) }
        unsupported(s)?.let { return it.copy(fixes = fixes) }
        if (FORECAST.containsMatchIn(s)) return Reading(Reading.Kind.FORECAST, stocks = named.take(1), fixes = fixes)
        val both = Regex("""\bboth\b|\bthe two\b|\bthese two\b""").containsMatchIn(s) && mem.recent.size >= 2
        val figCompare = named.size >= 2 && figKeys.isNotEmpty() && Regex("""\b(higher|lower|more|less|better|bigger|smaller|or|vs)\b""").containsMatchIn(s)
        if (COMPARE.containsMatchIn(s) || both || figCompare || (named.size >= 2 && Regex("""\bor\b|\band\b""").containsMatchIn(s) && topics.isEmpty())) {
            val pair = when {
                named.size >= 2 -> named
                both && named.isEmpty() -> mem.recent
                refersIt || named.isEmpty() -> listOfNotNull(mem.focus) + named
                else -> named + listOfNotNull(mem.focus)
            }.distinct().take(2)
            if (pair.size == 2 && !PEERS.containsMatchIn(s)) return Reading(Reading.Kind.COMPARE, stocks = pair, fixes = fixes, metrics = figKeys)
            val one = pair.singleOrNull()?.let { d.bySym[it] }
            if (one != null && !PEERS.containsMatchIn(s)) return Reading(Reading.Kind.CLARIFY, ask = "Compare ${one.c} with which stock?", fixes = fixes,
                choices = (mem.recent + mem.list.take(3)).filter { it != one.s }.distinct().take(3).mapNotNull { d.bySym[it] }
                    .map { AskChoice(it.c, "compare ${one.c} with ${it.c}") } + AskChoice("Its industry peers", "${one.c} peers"))
        }
        val subject = named.firstOrNull() ?: mem.focus?.takeIf { !listQ }
        if (PEERS.containsMatchIn(s) && subject != null) return Reading(Reading.Kind.PEERS, stocks = listOf(subject), fixes = fixes)
        // a stock question: named stocks ("is reliance a buy": a decision word next to a stock asks about it)
        if (named.isNotEmpty() && (topics.isNotEmpty() || spec.isEmpty() || spec.copy(dc = null).isEmpty()))
            return Reading(Reading.Kind.STOCK, stocks = named.take(2), fixes = fixes, topics = trimTopics(topics.ifEmpty { listOf(Topic.BUSINESS, Topic.WHY) }), metrics = figKeys)
        // the stock in focus, when the question is not about the list ("why is the price falling", "should i sell")
        if (mem.focus != null && !listQ && !figList && (topics.isNotEmpty() || (spec.dc != null && spec.copy(dc = null).isEmpty())))
            return Reading(Reading.Kind.STOCK, stocks = listOf(mem.focus), topics = trimTopics(topics.ifEmpty { listOf(Topic.WHY) }), fixes = fixes, metrics = figKeys)
        CAPS.find(s)?.let { m -> if (spec.mcapMin == null && spec.mcapMax == null) return capSize(q, m.value, fixes) }
        // a level named without good or bad, in a list question ("stocks with momentum"): its good grades
        val implied = if (listQ) topics.mapNotNull { LEVEL_OF[it] }.filter { it !in spec.levels && Regex("""\b${LEVEL_SHORT[it].lowercase()}\b""").containsMatchIn(s) }
            .associateWith { 1 } else emptyMap()
        val spec2 = if (implied.isEmpty()) spec else spec.copy(levels = spec.levels + implied)
        if (!spec2.isEmpty() || spec2.sort != null) {
            // a sort alone ("smallest first", "sort by roe") reorders the list shown
            val refine = mem.list.isNotEmpty() && (REFINE.containsMatchIn(s) || (spec2.copy(sort = null, limit = null) == AskSpec() && spec2.sort != null))
            return Reading(Reading.Kind.FIND, spec = spec2, refine = refine, fixes = fixes)
        }
        if (topics.isNotEmpty()) {
            // one level word alone ("momentum"): what it means, with its stocks a tap away
            if (topics.size == 1 && LEVEL_OF[topics[0]] != null && bare.split(" ").size <= 2) return Reading(Reading.Kind.EXPLAIN, ask = LEVEL_SHORT[LEVEL_OF.getValue(topics[0])], fixes = fixes)
            return clarifyWhich(d, mem, fixed, fixes)
        }
        if (VAGUE.containsMatchIn(s)) {
            if (mem.clarified >= 2) return Reading(Reading.Kind.FIND, spec = AskSpec(dc = "Buy"), fixes = fixes,
                guess = "Showing Buys, best first. Say what kind of good you mean to narrow them.")
            return goodHow(fixes)
        }
        if (ordinalWord(s) && mem.list.isEmpty()) return Reading(Reading.Kind.HELP, fixes = fixes, ask = "There's no list yet. Ask for one first, like \"verified buys\".",
            choices = listOf(AskChoice("Verified Buys", "verified buys")))
        return Reading(Reading.Kind.HELP, fixes = fixes)
    }

    // level topics a figure word alone may set ("roce" -> Quality): replaced by the figures when only the figure word set them
    private val FIGURE_SET = setOf(Topic.VALUATION, Topic.QUALITY, Topic.STABILITY, Topic.PRICE, Topic.ANALYSTS, Topic.MOMENTUM,
        Topic.DISCOVERY, Topic.MANAGEMENT, Topic.GOING, Topic.PLANS)

    private val LEVEL_OF = mapOf(Topic.STABILITY to 0, Topic.QUALITY to 1, Topic.VALUATION to 2, Topic.MANAGEMENT to 3, Topic.MOMENTUM to 4,
        Topic.DISCOVERY to 5, Topic.OUTLOOK to 6)

    private fun ordinalWord(s: String) = ORDINALS.any { (w, _) -> Regex("""\b$w (one|stock)\b""").containsMatchIn(s) }

    /** The level or grade a "what is ..." question asks about: a level name ("Momentum") or a grade ("Deep value"). */
    private fun term(s: String): String? {
        DEFAULT_TIERS.forEach { (k, names) -> names.sortedByDescending { it.length }.firstOrNull { Regex("""\b${it.lowercase()}\b""").containsMatchIn(s) }
            ?.let { if (it.lowercase() !in setOf("strong", "good")) return "$it|${LEVELS.indexOf(k)}" } }
        val words = listOf("stability", "quality", "valuation|value", "management", "momentum", "discovery", "outlook")
        words.forEachIndexed { i, w -> if (Regex("""\b($w)\b""").containsMatchIn(s)) return LEVEL_SHORT[i] }
        return null
    }

    /** Questions the data cannot answer, answered plainly with what it can do instead. */
    private fun unsupported(s: String): Reading? = when {
        Regex("""\bpenny\b""").containsMatchIn(s) -> Reading(Reading.Kind.HELP, ask = "Narrativ doesn't sort stocks by share price. The smallest companies instead?",
            choices = listOf(AskChoice("Smallest companies", "stocks under 500 cr smallest first"), AskChoice("Smallest Buys", "buys smallest first")))
        Regex("""\bdividends?\b|(?<!fcf )(?<!flow )(?<!earnings )\byield\b""").containsMatchIn(s) -> Reading(Reading.Kind.HELP, ask = "Ask doesn't have dividend figures yet.",
            choices = listOf(AskChoice("Verified Buys", "verified buys"), AskChoice("Strong stability", "stocks with strong stability")))
        Regex("""\bmy (portfolio|stocks|holdings|shares)\b|\bportfolio\b|\bholdings\b""").containsMatchIn(s) ->
            Reading(Reading.Kind.HELP, ask = "Your holdings are on the Portfolio tab; Ask can't read them yet. Ask about any one of them by name.")
        else -> null
    }

    /** "small cap": the data has market caps, not a small / mid / large label, so ask which size is meant. */
    private fun capSize(q: String, phrase: String, fixes: List<Pair<String, String>>): Reading {
        val r = Regex("""(?i)\b${Regex.escape(phrase)}\b""")
        val opts = when {
            phrase.startsWith("small") -> listOf("Under ₹5,000 cr" to "under 5000 cr", "Under ₹1,000 cr" to "under 1000 cr")
            phrase.startsWith("mid") -> listOf("₹5,000–20,000 cr" to "over 5000 cr under 20000 cr", "₹2,000–10,000 cr" to "over 2000 cr under 10000 cr")
            else -> listOf("Over ₹20,000 cr" to "over 20000 cr", "Over ₹1,00,000 cr" to "over 100000 cr")
        }
        return Reading(Reading.Kind.CLARIFY, ask = "The data has market caps, not a ${phrase.lowercase()} label. Which size do you mean?", fixes = fixes,
            choices = opts.map { (l, w) -> AskChoice(l, r.replace(q, w)) })
    }

    /** The name words a group of stocks shares that the question used ("tata motors"). */
    private fun sharedWords(g: List<P>, q: String): String {
        val words = g.map { Regex("""[a-z]+""").findAll(it.n.lowercase()).map { m -> m.value }.toList() }
        val common = words.first().takeWhile { w -> words.all { it.contains(w) } }
        return (2 downTo 1).map { common.take(it).joinToString(" ") }.firstOrNull { it.isNotBlank() && q.lowercase().contains(it) } ?: common.firstOrNull().orEmpty()
    }

    /** Broad topics first, at most four per answer. */
    private fun trimTopics(t: List<Topic>): List<Topic> {
        var x = t.distinct()
        if (Topic.FIGURES in x && x.size > 4) x = (x - Topic.FIGURES).take(3) + Topic.FIGURES
        if (Topic.VALUATION in x) x = x - Topic.PRICE  // "is it cheap at this price" is one valuation question
        if (Topic.MOMENTUM in x && Topic.PRICE in x) x = x - Topic.PRICE
        return x.take(4)
    }

    private fun clarifyWhich(d: AskData, mem: AskMemory, fixed: String, fixes: List<Pair<String, String>>): Reading =
        Reading(Reading.Kind.CLARIFY, ask = "Which stock do you mean? Type its name or code.", fixes = fixes,
            choices = mem.list.take(3).mapNotNull { d.bySym[it] }.map { AskChoice(it.c, "${it.c} $fixed") })

    private fun goodHow(fixes: List<Pair<String, String>>) = Reading(Reading.Kind.CLARIFY, ask = "Good in which way?", fixes = fixes,
        choices = listOf(AskChoice("Strong business", "stocks with good quality"), AskChoice("Cheap", "cheap stocks"),
            AskChoice("Price rising", "stocks with strong momentum"), AskChoice("Strong outlook", "stocks with strong outlook"),
            AskChoice("Verified Buys", "verified buys")))

    // ---------------------------------------------------------------- answers

    private const val SHOWN = 8

    /** The answer to [r] from the data; [text] gives a stock's page data (null when it could not be loaded). */
    @Suppress("LongMethod")
    fun respond(r: Reading, d: AskData, mem: AskMemory, text: (String) -> StockText?): AskReply {
        val fixNote = r.fixes.takeIf { it.isNotEmpty() }?.joinToString(", ") { (a, b) -> "\"$a\" as $b" }?.let { "Read $it." }
        val clar = if (r.kind == Reading.Kind.CLARIFY) mem.clarified + 1 else 0
        val reply = when (r.kind) {
            Reading.Kind.FIND -> find(r, d, mem, fixNote)
            Reading.Kind.STOCK -> {
                val facts = mutableListOf<String>()
                val blocks = r.stocks.mapNotNull { d.bySym[it] }.flatMap { p ->
                    val t = text(p.s)
                    val figs = AskMetrics.lines(p, r.metrics, d.sheet)
                    facts += Ask.facts(p) + listOfNotNull(t?.what, t?.going) + t?.plans.orEmpty() + t?.risks.orEmpty() + figs
                    (if (r.stocks.size > 1) listOf(AskBlock.Text(p.c + " · " + p.n)) else emptyList()) +
                        r.topics.map { tp -> AskBlock.Text(if (tp == Topic.FIGURES) figs.joinToString(" ") else topic(tp, p, t, d), tp.label) }
                }
                AskReply(blocks, followUps(r, d), mem.copy(focus = r.stocks.first(), clarified = 0, recent = mem.talked(r.stocks)), facts, fixNote)
            }
            Reading.Kind.COMPARE -> compare(r, d, mem, fixNote)
            Reading.Kind.FORECAST -> {
                val p = r.stocks.firstOrNull()?.let { d.bySym[it] }
                val line = "Narrativ.ai doesn't forecast prices." + (p?.up?.let { u -> " For ${p.c}, the average analyst target is ${fmt(u, 1)}% above today's price" +
                    (p.na?.let { n -> " ($n analysts)." } ?: ".") } ?: "")
                AskReply(listOf(AskBlock.Text(line)), if (p != null) listOf(AskChoice("What could go wrong?", "${p.c} risks"),
                    AskChoice("Dates to watch", "${p.c} next dates")) else listOf(AskChoice("Biggest analyst upside among Buys", "buys sorted by analyst upside"),
                    AskChoice("Buys inside their entry zone", "buys inside their entry zone")), mem.copy(clarified = 0), note = fixNote)
            }
            Reading.Kind.CLARIFY -> AskReply(listOf(AskBlock.Text(r.ask.orEmpty())), r.choices, mem.copy(clarified = clar), note = fixNote)
            Reading.Kind.SMALL -> AskReply(listOf(AskBlock.Text(r.ask.orEmpty())), starters(d, mem), mem, note = fixNote)
            Reading.Kind.EXPLAIN -> explain(r.ask.orEmpty(), d, mem, fixNote)
            Reading.Kind.PEERS -> peers(r, d, mem, text, fixNote)
            Reading.Kind.SCOPE -> {
                val p = d.bySym[r.stocks.firstOrNull()]
                AskReply(listOf(AskBlock.Text("On this page I answer only about ${p?.c ?: "this stock"}. For other stocks or lists, ask from any other screen.")),
                    if (p != null) followUps(Reading(Reading.Kind.STOCK, stocks = listOf(p.s)), d) else emptyList(), mem.copy(clarified = 0), note = fixNote)
            }
            Reading.Kind.HELP -> if (r.ask != null) AskReply(listOf(AskBlock.Text(r.ask)), r.choices, mem, note = fixNote)
            else if (mem.lock != null) AskReply(listOf(AskBlock.Text("I didn't follow that. Ask about ${d.bySym[mem.lock]?.c ?: "this stock"}: what it does, " +
                "why it's rated the way it is, whether it's cheap, or what could go wrong.")), followUps(Reading(Reading.Kind.STOCK, stocks = listOf(mem.lock)), d),
                mem.copy(clarified = mem.clarified + 1), note = fixNote)
            else AskReply(listOf(AskBlock.Text(
                "I didn't follow that. I can find stocks (\"cheap Buys in pharma\", \"good outlook but weak momentum\"), explain a stock " +
                    "(\"what does CAPLIPOINT do?\", \"is it cheap?\", \"what could go wrong?\") or compare two (\"CAPLIPOINT vs SYRMA\").")),
                listOf(AskChoice("Verified Buys", "verified buys"), AskChoice("Cheap stocks", "cheap stocks")) +
                    listOfNotNull(mem.focus?.let { d.bySym[it] }?.let { AskChoice("About ${it.c}", "${it.c} business and rating") }),
                mem.copy(clarified = mem.clarified + 1), note = fixNote)
        }
        // on a stock's page, only choices that stay on it
        if (mem.lock == null) return reply
        val kept = reply.choices.filter { read(it.q, d, reply.memory).kind != Reading.Kind.SCOPE }
        return reply.copy(choices = kept.ifEmpty { followUps(Reading(Reading.Kind.STOCK, stocks = listOf(mem.lock)), d) })
    }

    private fun find(r: Reading, d: AskData, mem: AskMemory, fixNote: String?): AskReply {
        val spec = if (r.refine) r.spec.merge(mem.filters) else r.spec
        val all = Ask.apply(spec, d.picks, d.sheet)
        val chips = spec.chips(d.tiers)
        val words = chips.joinToString("; ").ifBlank { "all stocks" }
        val head = when {
            all.isEmpty() -> "No stock matches: $words."
            else -> "${all.size} ${if (all.size == 1) "stock matches" else "stocks match"}" + mix(all, spec) + "."
        } + coverage(spec, d)
        val choices = mutableListOf<AskChoice>()
        // "Without X" only when another filter stays (without the only one, the question would read as plain "stocks")
        if (all.isEmpty()) { if (chips.size > 1) chips.take(3).forEach { c -> choices += AskChoice("Without $c", withoutQ(spec, c)) } }
        else {
            if (spec.dc == null && all.any { it.dc == "Buy" }) choices += AskChoice("Buys only", "only buys")
            if (spec.dc == null && all.size > SHOWN && all.any { it.dc == "Hold" }) choices += AskChoice("Holds only", "only holds")
            if (1 !in spec.levels && all.size > SHOWN) choices += AskChoice("Good quality too", "good quality too")
            if (2 !in spec.levels && all.size > SHOWN) choices += AskChoice("Cheap ones", "only the cheap ones")
            if (spec.sort != "mc_asc" && all.size > 1) choices += AskChoice("Smallest first", "sort smallest first")
        }
        val shown = (spec.limit ?: SHOWN).coerceIn(1, 20)
        val blocks = listOf(AskBlock.Text(listOfNotNull(r.guess, head).joinToString(" ")), AskBlock.Stocks(all.take(shown).map { it.s }, all.size, chips))
        return AskReply(blocks, choices.take(4), mem.copy(list = all.map { it.s }, filters = spec, clarified = 0), note = fixNote)
    }

    /** " ROCE is known for 951 of 2,359 stocks; the others are left out." for the figures a list filters or sorts on. */
    private fun coverage(spec: AskSpec, d: AskData): String {
        val keys = (spec.where.map { it.key } + listOfNotNull(AskMetrics.sortOf(spec.sort)?.first?.key)).distinct()
            .filter { it !in setOf("mcap", "price", "upside", "day") }
        if (keys.isEmpty()) return ""
        if (!d.sheet.loaded) return " The figures haven't loaded yet; try again in a moment."
        val parts = keys.mapNotNull { k -> AskMetrics.byKey[k]?.let { m -> m to d.picks.count { d.sheet.value(it, k) != null } } }
            .filter { it.second < d.picks.size }
        if (parts.isEmpty()) return ""
        return " " + parts.joinToString("; ") { (m, n) -> "${m.label} is known for ${fmt(n.toDouble(), 0)} of ${fmt(d.picks.size.toDouble(), 0)} stocks" } +
            "; the others are left out."
    }

    /** Things to ask next, after small talk. */
    private fun starters(d: AskData, mem: AskMemory): List<AskChoice> = if (mem.lock != null) followUps(Reading(Reading.Kind.STOCK, stocks = listOf(mem.lock)), d) else
        listOfNotNull(mem.focus?.let { d.bySym[it] }?.let { AskChoice("What could go wrong with ${it.c}?", "${it.c} risks") },
            AskChoice("Verified Buys", "verified buys"), AskChoice("Cheap Buys", "cheap buys"))

    /** What a level or grade means: the level's full name and its five grades, best to worst. */
    private fun explain(term: String, d: AskData, mem: AskMemory, fixNote: String?): AskReply {
        if (term.startsWith("m:")) return explainFigure(term.removePrefix("m:"), d, mem, fixNote)
        val grade = term.substringBefore("|", "").ifBlank { null }
        val i = term.substringAfter("|", "").toIntOrNull() ?: LEVEL_SHORT.indexOf(term)
        if (i < 0) return AskReply(listOf(AskBlock.Text("I don't have a meaning for that.")), memory = mem, note = fixNote)
        val names = DEFAULT_TIERS.getValue(LEVELS[i])
        val pos = grade?.let { names.indexOf(it) }
        val line = (if (grade != null && pos != null && pos >= 0) "$grade is grade ${pos + 1} of 5 for ${LEVEL_SHORT[i]} (${LEVEL_TITLES[i]}). " else
            "${LEVEL_SHORT[i]} (${LEVEL_TITLES[i]}) is one of the seven levels every stock is graded on. ") +
            "Its grades, best to worst: ${names.joinToString(", ")}. Each grade comes from fixed rules over filed numbers, prices, exchange records or verified research."
        val own = mem.lock?.let { d.bySym[it] }
        if (own != null) return AskReply(listOf(AskBlock.Text(line)), listOf(AskChoice("${own.c}'s ${LEVEL_SHORT[i].lowercase()}",
            "${own.c} ${LEVEL_SHORT[i].lowercase()}")), mem, note = fixNote)
        return AskReply(listOf(AskBlock.Text(line)), listOf(AskChoice("Stocks with good ${LEVEL_SHORT[i].lowercase()}", "stocks with good ${LEVEL_SHORT[i].lowercase()}"),
            AskChoice("Stocks with weak ${LEVEL_SHORT[i].lowercase()}", "stocks with weak ${LEVEL_SHORT[i].lowercase()}")), mem, note = fixNote)
    }

    /** What a figure is: its label, the formula the stock pages state, and how many stocks have it. */
    private fun explainFigure(key: String, d: AskData, mem: AskMemory, fixNote: String?): AskReply {
        val m = AskMetrics.byKey[key] ?: return AskReply(listOf(AskBlock.Text("I don't have a meaning for that.")), memory = mem, note = fixNote)
        val n = d.picks.count { d.sheet.value(it, key) != null }
        val line = "${m.label}" + (d.sheet.def(key)?.let { ": $it." } ?: ".") +
            (if (d.sheet.loaded || key in setOf("mcap", "price", "upside", "day")) " Known for ${fmt(n.toDouble(), 0)} of ${fmt(d.picks.size.toDouble(), 0)} stocks." else "")
        val own = mem.lock?.let { d.bySym[it] }
        if (own != null) return AskReply(listOf(AskBlock.Text(line)), listOf(AskChoice("${own.c}'s ${m.label}", "${own.c} ${m.words.first()}")), mem, note = fixNote)
        val word = m.words.first()
        return AskReply(listOf(AskBlock.Text(line)), listOfNotNull(
            AskChoice("Highest ${m.label}", "stocks with highest $word"), AskChoice("Lowest ${m.label}", "stocks with lowest $word"),
            mem.focus?.let { d.bySym[it] }?.let { AskChoice("${it.c}'s ${m.label}", "${it.c} $word") }), mem, note = fixNote)
    }

    /** A stock against the others in its industry: its valuation, then the industry list by score. */
    private fun peers(r: Reading, d: AskData, mem: AskMemory, text: (String) -> StockText?, fixNote: String?): AskReply {
        val p = d.bySym[r.stocks.firstOrNull()] ?: return AskReply(listOf(AskBlock.Text("Which stock's peers?")), memory = mem, note = fixNote)
        val ind = p.i ?: return AskReply(listOf(AskBlock.Text("${p.c} has no industry in the data.")), memory = mem, note = fixNote)
        val all = Ask.apply(AskSpec(industries = listOf(ind)), d.picks, d.sheet)
        val rank = all.indexOfFirst { it.s == p.s } + 1
        val head = "${p.c} is ${rank} of ${all.size} in $ind by Narrativ's score. " + topic(Topic.VALUATION, p, text(p.s), d) +
            (d.sheet.value(p, "pe")?.let { " " + AskMetrics.lines(p, listOf("pe"), d.sheet).first() }.orEmpty())
        if (mem.lock != null) return AskReply(listOf(AskBlock.Text(head)), followUps(Reading(Reading.Kind.STOCK, stocks = listOf(p.s), topics = listOf(Topic.VALUATION)), d),
            mem.copy(focus = p.s, clarified = 0), note = fixNote)
        return AskReply(listOf(AskBlock.Text(head), AskBlock.Stocks(all.take(SHOWN).map { it.s }, all.size, listOf("Industry = $ind"))),
            listOf(AskChoice("Cheap ones in $ind", "cheap stocks in ${ind.lowercase()}"), AskChoice("Buys in $ind", "buys in ${ind.lowercase()}")),
            mem.copy(list = all.map { it.s }, filters = AskSpec(industries = listOf(ind)), focus = p.s, recent = mem.talked(listOf(p.s)), clarified = 0), note = fixNote)
    }

    /** ": 3 Buys, 29 Holds" when the list mixes decisions. */
    private fun mix(all: List<P>, spec: AskSpec): String {
        if (spec.dc != null) return ""
        val c = all.groupingBy { it.dc ?: "Not rated" }.eachCount()
        if (c.size < 2) return c.keys.firstOrNull()?.let { if (it == "Buy" || it == "Hold") ", all ${it}s" else "" }.orEmpty()
        return ": " + DECISIONS.mapNotNull { k -> c[k]?.let { "$it ${if (k == "Not rated") "not rated" else k + if (it == 1) "" else "s"}" } }.joinToString(", ")
    }

    private fun withoutQ(spec: AskSpec, chip: String): String {
        val lv = spec.levels.entries.firstOrNull { (i, _) -> chip.startsWith(LEVEL_SHORT[i] + " =") }
        val s2 = when {
            lv != null -> spec.copy(levels = spec.levels - lv.key)
            chip.startsWith("Decision") -> spec.copy(dc = null)
            chip.startsWith("Verified") -> spec.copy(verified = false)
            chip.startsWith("Verdict") -> spec.copy(verdict = null)
            chip.startsWith("Conviction") -> spec.copy(cv = null)
            chip.startsWith("Market cap >") -> spec.copy(mcapMin = null)
            chip.startsWith("Market cap <") -> spec.copy(mcapMax = null)
            chip.startsWith("Setup") -> spec.copy(setup = null)
            chip.startsWith("Industry") -> spec.copy(industries = emptyList())
            chip.startsWith("Sector") -> spec.copy(sector = null)
            chip.startsWith("Price inside") -> spec.copy(inZone = false)
            spec.where.any { it.words() == chip } -> spec.copy(where = spec.where.filter { it.words() != chip })
            chip == AskMetrics.sortWords(spec.sort) -> spec.copy(sort = null)
            else -> spec
        }
        return describe(s2)
    }

    /** A question the app reads back as [s]. */
    fun describe(s: AskSpec): String = listOfNotNull(
        if (s.verified) "verified" else null,
        s.dc?.let { it.lowercase() + "s" } ?: "stocks",
        s.verdict?.lowercase(),
        s.cv?.let { "with ${it.lowercase()} conviction" },
        s.setup?.let { "in a ${it.lowercase()} setup" },
        s.industries.firstOrNull()?.let { "in ${it.lowercase()}" }, s.sector?.let { "in ${it.lowercase()}" },
        s.levels.entries.takeIf { it.isNotEmpty() }?.joinToString(" and ", prefix = "with ") { (i, g) -> (if (g > 0) "good " else "bad ") + LEVEL_SHORT[i].lowercase() },
        s.mcapMin?.let { "over ${it.toLong()} cr" }, s.mcapMax?.let { "under ${it.toLong()} cr" },
        if (s.inZone) "inside their entry zone" else null,
        s.where.takeIf { it.isNotEmpty() }?.joinToString(" and ", prefix = "with ") { condWords(it) },
        AskMetrics.sortOf(s.sort)?.let { (m, desc) -> when (m.key) {
            "from_hi" -> if (desc) "near 52 week high" else "furthest from 52 week high"
            "from_lo" -> if (desc) "furthest from 52 week low" else "near 52 week low"
            else -> (if (desc) "highest " else "lowest ") + m.words.first()
        } }).joinToString(" ")

    /** A figure filter in words the app reads back the same way. */
    private fun condWords(c: Cond): String {
        val m = AskMetrics.byKey[c.key] ?: return ""
        val n = Reading.specKey(AskSpec(where = listOf(c.copy(value = kotlin.math.abs(c.value))))).substringAfter(c.op)
        return when (c.key) {
            "from_hi" -> if (c.op == ">") "within $n% of 52 week high" else "fallen $n% from 52 week high"
            "from_lo" -> if (c.op == "<") "within $n% of 52 week low" else "more than $n% above 52 week low"
            else -> "${m.words.first()} ${if (c.op == ">") "above" else "below"} ${if (c.value < 0) "-" else ""}$n"
        }
    }

    /** One topic about one stock, from its data. */
    @Suppress("CyclomaticComplexMethod")
    fun topic(tp: Topic, p: P, t: StockText?, d: AskData): String {
        fun level(i: Int): String {
            val name = d.tierName(p, i) ?: return "${LEVEL_SHORT[i]}: not enough data yet."
            val sc = p.sc.getOrNull(i)?.let { " (score $it of 100)" }.orEmpty()
            return "${LEVEL_SHORT[i]}: $name$sc." + (t?.levelWhy?.get(i)?.let { " ${Ask.plain(it)}." } ?: "")
        }
        return when (tp) {
            Topic.BUSINESS -> t?.what ?: t?.summary?.let { firstSentences(it, 2) } ?: "No business description for ${p.c} in the data yet." +
                (p.i?.let { " Industry: $it." } ?: "")
            Topic.GOING -> t?.going ?: "No results summary for ${p.c} in the data yet."
            Topic.WHY -> Ask.why(p).joinToString(" ")
            Topic.WEAK -> LEVEL_SHORT.indices.mapNotNull { i -> d.tierName(p, i)?.let { n -> p.sc.getOrNull(i)?.let { v -> Triple(i, n, v) } } }
                .sortedBy { it.third }.take(2).joinToString(" ") { (i, n, v) -> "${LEVEL_SHORT[i]}: $n ($v of 100)." }
                .ifBlank { "No scores for ${p.c} yet." } + if (p.tb == 1) " The price trend is broken." else ""
            Topic.RISKS -> listOfNotNull(t?.breaks?.let { "The story breaks if: $it." }).plus(t?.risks.orEmpty().filter { it != t?.breaks }.take(3).map { "$it." })
                .joinToString(" ").ifBlank { "No risks recorded for ${p.c} in the data." }
            Topic.PLANS -> t?.plans?.takeIf { it.isNotEmpty() }?.take(4)?.joinToString(" ") { "$it." } ?: "No dated plans recorded for ${p.c}."
            Topic.NEXT -> Ask.next(p).joinToString(" ")
            Topic.VALUATION -> level(2) + (p.vd.takeIf { it.isNotBlank() }?.let { " Verdict: $it." }.orEmpty()) +
                (p.up?.let { u -> " The average analyst target is ${fmt(u, 1)}% above today's price" + (p.na?.let { " ($it analysts)." } ?: ".") }.orEmpty())
            Topic.MOMENTUM -> level(4) + (if (p.tb == 1) " The price trend is broken." else "") + (p.su?.let { " Setup: $it." }.orEmpty())
            Topic.OUTLOOK -> level(6)
            Topic.QUALITY -> level(1)
            Topic.STABILITY -> level(0)
            Topic.MANAGEMENT -> level(3)
            Topic.DISCOVERY -> level(5)
            Topic.ANALYSTS -> p.up?.let { u -> "The average analyst target is ${fmt(u, 1)}% above today's price" + (p.na?.let { " ($it analysts)." } ?: ".") }
                ?: "No analyst target for ${p.c} in the data."
            Topic.FIGURES -> ""
            Topic.PRICE -> "Price ₹${fmt(p.p, 2)}" + (p.d1?.let { " (${pctStr(it)} today)" }.orEmpty()) + "." +
                (p.ez?.takeIf { it.size >= 2 }?.let { z -> " Entry zone ₹${fmt(z[0], 2)} to ₹${fmt(z[1], 2)}, price " +
                    when (Ask.inZone(p)) { 0 -> "inside it."; -1 -> "below it."; else -> "above it." } } ?: (p.su?.let { " Setup: $it." }.orEmpty())) +
                if (p.tb == 1) " The price trend is broken." else ""
        }
    }

    private fun firstSentences(t: String, n: Int): String = Regex("""(?<=[.!?])\s+""").split(t.trim()).take(n).joinToString(" ")

    /** Next questions worth tapping after a stock answer. */
    private fun followUps(r: Reading, d: AskData): List<AskChoice> {
        val p = d.bySym[r.stocks.first()] ?: return emptyList()
        val all = listOf(Topic.BUSINESS to AskChoice("What does it do?", "what does ${p.c} do"),
            Topic.WHY to AskChoice("Why ${p.dc ?: "this rating"}?", "why is ${p.c} rated ${(p.dc ?: "this way").lowercase()}"),
            Topic.VALUATION to AskChoice("Is it cheap?", "is ${p.c} cheap"),
            Topic.RISKS to AskChoice("What could go wrong?", "${p.c} risks"),
            Topic.NEXT to AskChoice("What's next?", "${p.c} next dates"))
        return all.filter { it.first !in r.topics }.take(3).map { it.second }
    }

    private fun compare(r: Reading, d: AskData, mem: AskMemory, fixNote: String?): AskReply {
        val a = d.bySym[r.stocks.getOrNull(0)]; val b = d.bySym[r.stocks.getOrNull(1)]
        if (a == null || b == null) return AskReply(listOf(AskBlock.Text("I couldn't find both stocks in today's data. Which two should I compare?")),
            memory = mem.copy(clarified = mem.clarified + 1), note = fixNote)
        val better = mutableSetOf<Pair<Int, Int>>()
        val rows = mutableListOf(listOf("Decision", a.dc ?: "–", b.dc ?: "–"), listOf("Verdict", a.vd.ifBlank { "–" }, b.vd.ifBlank { "–" }))
        val wins = mutableMapOf(0 to mutableListOf<String>(), 1 to mutableListOf<String>())
        LEVEL_SHORT.indices.forEach { i ->
            val ta = a.tier(i); val tb = b.tier(i)
            rows += listOf(LEVEL_SHORT[i], d.tierName(a, i) ?: "–", d.tierName(b, i) ?: "–")
            if (ta > 0 && tb > 0 && ta != tb) {
                val w = if (ta < tb) 0 else 1
                better += rows.lastIndex to (w + 1); wins.getValue(w) += LEVEL_SHORT[i].lowercase()
            }
        }
        rows += listOf("Analysts", a.up?.let { "+${fmt(it, 1)}%" + (a.na?.let { n -> " ($n)" }.orEmpty()) } ?: "–",
            b.up?.let { "+${fmt(it, 1)}%" + (b.na?.let { n -> " ($n)" }.orEmpty()) } ?: "–")
        // figures: the ones asked about, else a few key ones when the numbers sheet is there; the better value is marked
        val figWins = mutableMapOf(0 to mutableListOf<String>(), 1 to mutableListOf<String>())
        r.metrics.ifEmpty { if (d.sheet.loaded) AskMetrics.COMPARE_DEFAULT else emptyList() }.mapNotNull { AskMetrics.byKey[it] }.forEach { m ->
            val va = d.sheet.value(a, m.key); val vb = d.sheet.value(b, m.key)
            if (va == null && vb == null) return@forEach
            rows += listOf(m.label, AskMetrics.show(m, va), AskMetrics.show(m, vb))
            if (va != null && vb != null && va != vb && m.higherBetter != null) {
                val w = if ((va > vb) == m.higherBetter) 0 else 1
                better += rows.lastIndex to (w + 1)
                if (r.metrics.isNotEmpty()) figWins.getValue(w) += m.label
            }
        }
        val summary = listOfNotNull(
            if (a.dc == b.dc && a.dc != null) "Both are ${a.dc}s." else "${a.c} is ${a.dc ?: "not rated"}; ${b.c} is ${b.dc ?: "not rated"}.",
            wins.getValue(0).takeIf { it.isNotEmpty() }?.let { "${a.c} is stronger on ${it.joinToString(", ")}." },
            wins.getValue(1).takeIf { it.isNotEmpty() }?.let { "${b.c} is stronger on ${it.joinToString(", ")}." },
            figWins.getValue(0).takeIf { it.isNotEmpty() }?.let { "${a.c} has the better ${it.joinToString(", ")}." },
            figWins.getValue(1).takeIf { it.isNotEmpty() }?.let { "${b.c} has the better ${it.joinToString(", ")}." }).joinToString(" ")
        return AskReply(listOf(AskBlock.Table(listOf("", a.c, b.c), rows, better), AskBlock.Text(summary)),
            listOf(AskChoice("What does ${b.c} do?", "${b.c} what does it do"), AskChoice("Risks of ${a.c}", "${a.c} risks")),
            mem.copy(focus = a.s, list = listOf(a.s, b.s), clarified = 0, recent = mem.talked(listOf(a.s, b.s))), note = fixNote)
    }
}

/** The question set (owner, 1 Dec 2026): how each question should be read, with the conversation it is asked in. Run by the
 *  unit tests on every build and, with the phone's model, by Settings › Advanced › Ask test. Real stock codes of 30 Nov 2026. */
object AskCases {
    data class Case(val q: String, val want: String, val focus: String? = null, val list: List<String> = emptyList(), val lock: String? = null) {
        /** The conversation the case is asked in: on a stock's page ([lock]) that stock is also in focus. */
        fun memory() = AskMemory(focus = lock ?: focus, list = list, lock = lock)
    }
    private val LIST = listOf("IOC.NS", "HINDZINC.NS", "SYRMA.NS")
    val ALL = listOf(
        Case("show me stocks with good outlook but bad momentum", "find mom- out+"),
        Case("stocks with good outlok but bad momemtum", "find mom- out+"),
        Case("good outlook, weak momentum", "find mom- out+"),
        Case("what does caplipoint do", "stock CAPLIPOINT.NS business"),
        Case("wat dose caplin point do", "stock CAPLIPOINT.NS business"),
        Case("what does it do", "stock CAPLIPOINT.NS business", focus = "CAPLIPOINT.NS"),
        Case("is it cheap", "stock CAPLIPOINT.NS valuation", focus = "CAPLIPOINT.NS"),
        Case("what does it do and is it cheap?", "stock CAPLIPOINT.NS business,valuation", focus = "CAPLIPOINT.NS"),
        Case("what could go wrong", "stock CAPLIPOINT.NS risks", focus = "CAPLIPOINT.NS"),
        Case("what could go wrong with syrma", "stock SYRMA.NS risks"),
        Case("compare caplipoint vs syrma", "compare CAPLIPOINT.NS,SYRMA.NS"),
        Case("which is better caplipoint or syrma", "compare CAPLIPOINT.NS,SYRMA.NS"),
        Case("compare it with syrma", "compare CAPLIPOINT.NS,SYRMA.NS", focus = "CAPLIPOINT.NS"),
        Case("will it double", "forecast CAPLIPOINT.NS", focus = "CAPLIPOINT.NS"),
        Case("which one will double next year", "forecast"),
        Case("good stocks?", "clarify"),
        Case("suggest me something", "clarify"),
        Case("tata motors", "clarify"),
        Case("risks", "clarify"),
        Case("cheap buys", "find dc=Buy val+"),
        Case("high conviction buys", "find dc=Buy cv=High"),
        Case("verified buys", "find dc=Buy verified"),
        Case("pharma buys under 20000 cr", "find dc=Buy mc<20000 ind=Pharmaceuticals & Biotechnology"),
        Case("IT stocks", "find ind=IT - Hardware|IT - Services|IT - Software"),
        Case("is reliance a buy", "stock RELIANCE.NS why"),
        Case("debt free stocks under 1000 cr", "find mc<1000 surv+"),
        Case("debt free stocks with strong quality", "find surv+ qual+"),
        Case("stocks with good business that are beaten down", "find qual+ mom-"),
        Case("only buys", "find+ dc=Buy", list = LIST),
        Case("good quality too", "find+ qual+", list = LIST),
        Case("smallest first", "find+ sort=mc_asc", list = LIST),
        Case("why is the first one a hold", "stock IOC.NS why", list = LIST),
        Case("what does the second one do", "stock HINDZINC.NS business", list = LIST),
        Case("hindzink outlook", "stock HINDZINC.NS outlook"),
        Case("what are the next dates for talbroauto", "stock TALBROAUTO.NS next"),
        Case("tell me about syrma", "stock SYRMA.NS business"),
        Case("syrma", "stock SYRMA.NS business,why"),
        Case("asdfgh", "help"),
        // the way people actually type (1 Dec 2026)
        Case("which stock shud i buy today", "find dc=Buy"),
        Case("best stock", "clarify"),
        Case("cheap stocks with no debt pls", "find surv+ val+"),
        Case("i want small cap stocks which are going up", "clarify"),
        Case("stocks thats crashed but business is good", "find qual+ mom-"),
        Case("any stock with strong futur", "find out+"),
        Case("hdfc", "clarify"),
        Case("compare reliance and tcs", "compare RELIANCE.NS,TCS.NS"),
        Case("top 5 buys", "find dc=Buy top=5"),
        Case("stocks with momentum", "find mom+"),
        Case("stocks with promoter buying", "find prom_chg>0"),
        Case("penny stocks", "help"),
        Case("dividend stocks", "help"),
        Case("multibagger stocks", "forecast"),
        Case("which stock will go up tomorrow", "forecast"),
        Case("what is deep value", "explain Deep value|2", focus = "CAPLIPOINT.NS"),
        Case("what does momentum mean here", "explain Momentum"),
        Case("thanks", "small"),
        Case("hmm", "small"),
        Case("whats this company do", "stock CAPLIPOINT.NS business", focus = "CAPLIPOINT.NS"),
        Case("is it good", "stock CAPLIPOINT.NS why", focus = "CAPLIPOINT.NS"),
        Case("why is price falling", "stock CAPLIPOINT.NS momentum", focus = "CAPLIPOINT.NS"),
        Case("should i sell", "stock CAPLIPOINT.NS why", focus = "CAPLIPOINT.NS"),
        Case("is the managment honest", "stock CAPLIPOINT.NS management", focus = "CAPLIPOINT.NS"),
        Case("any red flags", "stock CAPLIPOINT.NS risks", focus = "CAPLIPOINT.NS"),
        Case("tell me everything", "stock CAPLIPOINT.NS business,going,why,risks", focus = "CAPLIPOINT.NS"),
        Case("is it expensive vs peers", "peers CAPLIPOINT.NS", focus = "CAPLIPOINT.NS"),
        Case("debt?", "stock CAPLIPOINT.NS stability,figures m=de,nde,icov", focus = "CAPLIPOINT.NS"),
        Case("the second one", "help"),
        Case("talbros auto", "stock TALBROAUTO.NS business,why"),
        Case("why did the app rate caplipoint buy", "stock CAPLIPOINT.NS why"),
        // on a stock's page: that stock only
        Case("is it cheap", "stock CAPLIPOINT.NS valuation", lock = "CAPLIPOINT.NS"),
        Case("show me the risks", "stock CAPLIPOINT.NS risks", lock = "CAPLIPOINT.NS"),
        Case("good outlook but bad momentum", "stock CAPLIPOINT.NS momentum,outlook", lock = "CAPLIPOINT.NS"),
        Case("what is deep value", "explain Deep value|2", lock = "CAPLIPOINT.NS"),
        Case("will it double", "forecast CAPLIPOINT.NS", lock = "CAPLIPOINT.NS"),
        Case("how does it compare with peers", "peers CAPLIPOINT.NS", lock = "CAPLIPOINT.NS"),
        Case("wat dose caplin point do", "stock CAPLIPOINT.NS business", lock = "CAPLIPOINT.NS"),
        Case("show me cheap stocks", "scope", lock = "CAPLIPOINT.NS"),
        Case("compare it with syrma", "scope", lock = "CAPLIPOINT.NS"),
        Case("what does syrma do", "scope", lock = "CAPLIPOINT.NS"),
        Case("small cap stocks", "scope", lock = "CAPLIPOINT.NS"),
        Case("best stocks to buy", "scope", lock = "CAPLIPOINT.NS"),
        Case("the first one", "scope", lock = "CAPLIPOINT.NS"),
        Case("why is price falling", "stock CAPLIPOINT.NS momentum", lock = "CAPLIPOINT.NS"),
        Case("thanks", "small", lock = "CAPLIPOINT.NS"),
        Case("is tata motors cheap", "stock TMCV.NS valuation", lock = "TMCV.NS"),
        // the same words elsewhere, with the stock in focus: anything
        Case("show me cheap stocks", "find val+", focus = "CAPLIPOINT.NS"),
        Case("what does syrma do", "stock SYRMA.NS business", focus = "CAPLIPOINT.NS"),
    ) + AskQuestionSet.ALL
}

/**
 * Gemini Nano's part (AskUi.kt calls it): reading a question the app's rules could not, and writing a typed stock answer in
 * plain words from the answer the data gave. Nano fills a short form whose every value is listed; [fromModel] keeps only
 * values that exist, so it cannot name a stock, level or verdict the data does not have.
 */
object AskModel {
    /** The fixed part of the reading prompt (the same every time, so the phone can cache it). */
    val PREFIX: String = """
        You read questions about Indian stocks for the Narrativ app and reply with one JSON object only, no other text.
        Keys (leave out what the question does not ask):
        "type": "find" (a list of stocks), "stock" (about one or two stocks), "compare" (two stocks), "forecast" (a price prediction), or "unclear"
        "stocks": stock codes or company names the question names; "it" or "this" means the stock in focus
        "topics" (for "stock"): any of business, going, why, weak, risks, plans, next, valuation, momentum, outlook, quality, stability, management, discovery, analysts, price
        "decision": Buy, Hold, Sell, Strong Sell or Not rated
        "good" / "bad": levels asked to be strong / weak, from Stability, Quality, Valuation, Management, Momentum, Discovery, Outlook (cheap = good Valuation)
        "industry": an industry word the question names
        "mcap_max_cr" / "mcap_min_cr": market cap in crore rupees
        "refine": true when the question narrows the list already shown
        "where" (for "find"): figure filters, each {"metric": a figure key, "op": ">" or "<", "value": a number}
        "sort_by" and "order" (for "find"): a figure key and "high" or "low", when the question asks for the highest, lowest or nearest
        "metrics" (for "stock" or "compare"): figure keys the question asks about
        Figure keys: FIGURES
        Examples:
        Q: shw me stocks wiht good outlook but bad momentum -> {"type":"find","good":["Outlook"],"bad":["Momentum"]}
        Q: wat dose caplin point do -> {"type":"stock","stocks":["caplin point"],"topics":["business"]}
        Q: is it cheap or no -> {"type":"stock","stocks":["it"],"topics":["valuation"]}
        Q: anything bad i should knw about syrma -> {"type":"stock","stocks":["syrma"],"topics":["risks","weak"]}
        Q: pharma names under 5k crore that are buys -> {"type":"find","decision":"Buy","industry":"pharma","mcap_max_cr":5000}
        Q: which of these have strong biz -> {"type":"find","good":["Quality"],"refine":true}
        Q: hindzinc or ioc which one better -> {"type":"compare","stocks":["hindzinc","ioc"]}
        Q: will tcs go to 5000 -> {"type":"forecast","stocks":["tcs"]}
        Q: hmm -> {"type":"unclear"}
        Q: companys with return on capital more than 20 and pe below 15 -> {"type":"find","where":[{"metric":"roce","op":">","value":20},{"metric":"pe","op":"<","value":15}]}
        Q: which shares are closest to there 52 week low -> {"type":"find","sort_by":"from_lo","order":"low"}
        Q: whats syrma's return on equity -> {"type":"stock","stocks":["syrma"],"metrics":["roe"]}
        Q: is ioc more indebted than hindzinc -> {"type":"compare","stocks":["ioc","hindzinc"],"metrics":["de","nde"]}
    """.trimIndent().replace("FIGURES", AskMetrics.promptList())

    fun readPrompt(q: String, d: AskData, mem: AskMemory): String = PREFIX + "\n" +
        (mem.focus?.let { d.bySym[it] }?.let { "Stock in focus: ${it.c} (${it.n})\n" }.orEmpty()) +
        (if (mem.list.isNotEmpty()) "A list of ${mem.list.size} stocks is shown.\n" else "") + "Q: $q ->"

    @kotlinx.serialization.Serializable
    private data class FormCond(val metric: String? = null, val op: String? = null, val value: Double? = null)

    @kotlinx.serialization.Serializable
    private data class Form(val type: String? = null, val stocks: List<String> = emptyList(), val topics: List<String> = emptyList(),
                            val decision: String? = null, val good: List<String> = emptyList(), val bad: List<String> = emptyList(),
                            val industry: String? = null, val refine: Boolean = false,
                            @kotlinx.serialization.SerialName("mcap_max_cr") val mcapMax: Double? = null,
                            @kotlinx.serialization.SerialName("mcap_min_cr") val mcapMin: Double? = null,
                            val where: List<FormCond> = emptyList(),
                            @kotlinx.serialization.SerialName("sort_by") val sortBy: String? = null, val order: String? = null,
                            val metrics: List<String> = emptyList())

    /** The model's form as a [Reading], or null when it is not valid JSON or names nothing the data has. */
    fun fromModel(reply: String?, d: AskData, mem: AskMemory): Reading? {
        val obj = reply?.let { Regex("""\{[\s\S]*\}""").find(it)?.value } ?: return null
        val f = runCatching { json.decodeFromString<Form>(obj) }.getOrNull() ?: return null
        val stocks = f.stocks.flatMap { name ->
            if (name.trim().lowercase() in setOf("it", "this", "this stock", "that")) listOfNotNull(mem.focus)
            else d.mentions(name, Typo.fix(name, d.vocab).first).filter { it.size == 1 }.map { it.first().s }
        }.distinct()
        fun lv(names: List<String>, g: Int) = names.mapNotNull { n -> LEVEL_SHORT.indexOfFirst { it.equals(n.trim(), true) }.takeIf { it >= 0 }?.let { it to g } }
        // figures: only keys the catalogue has, ops > or <, a number
        val where = f.where.mapNotNull { c -> val k = c.metric?.trim()?.lowercase(); val v = c.value
            if (k != null && v != null && AskMetrics.byKey[k] != null && (c.op == ">" || c.op == "<")) Cond(k, c.op, v) else null }
        val sort = f.sortBy?.trim()?.lowercase()?.takeIf { AskMetrics.byKey[it] != null && it != "mcap" }?.let { k ->
            "m:$k:" + when (f.order?.trim()?.lowercase()) { "low" -> "a"; "high" -> "d"; else -> if (AskMetrics.byKey.getValue(k).higherBetter == false) "a" else "d" } }
        val metrics = f.metrics.map { it.trim().lowercase() }.filter { AskMetrics.byKey[it] != null }.distinct().take(6)
        return when (f.type) {
            "find" -> {
                val spec = AskSpec(dc = DECISIONS.firstOrNull { it.equals(f.decision?.trim(), true) }, mcapMin = f.mcapMin?.takeIf { it > 0 },
                    mcapMax = f.mcapMax?.takeIf { it > 0 },
                    industries = f.industry?.let { w -> Ask.industriesIn(w, " ${w.lowercase()} ", d.picks) }.orEmpty(),
                    levels = (lv(f.good, 1) + lv(f.bad, -1)).toMap(), sort = sort,
                    where = where.filter { it.key != "mcap" }).let { sp ->
                        where.filter { it.key == "mcap" }.fold(sp) { acc, c -> if (c.op == ">") acc.copy(mcapMin = c.value) else acc.copy(mcapMax = c.value) } }
                if (spec.isEmpty()) null else Reading(Reading.Kind.FIND, spec = spec, refine = f.refine && mem.list.isNotEmpty())
            }
            "stock" -> {
                val tps = f.topics.mapNotNull { t -> Topic.entries.firstOrNull { it.name.equals(t.trim(), true) } }
                val tps2 = if (metrics.isNotEmpty()) (listOf(Topic.FIGURES) + tps).take(4) else tps.ifEmpty { listOf(Topic.BUSINESS, Topic.WHY) }.take(4)
                if (stocks.isEmpty()) null else Reading(Reading.Kind.STOCK, stocks = stocks.take(2), topics = tps2, metrics = metrics)
            }
            "compare" -> (stocks + listOfNotNull(mem.focus)).distinct().take(2).takeIf { it.size == 2 }?.let { Reading(Reading.Kind.COMPARE, stocks = it, metrics = metrics) }
            "forecast" -> Reading(Reading.Kind.FORECAST, stocks = stocks.take(1))
            else -> null
        }
    }

    /** The prompt for writing a typed stock question's answer in plain words from what the data said. */
    fun answerPrompt(q: String, facts: List<String>): String = """
        Answer the question in at most 3 short sentences, using only the facts below. Use numbers exactly as they appear in the
        facts. Do not predict prices and do not give advice. If the facts do not answer it, reply exactly: NO_ANSWER
        Facts:
        ${facts.joinToString("\n")}
        Question: $q
    """.trimIndent()
}
