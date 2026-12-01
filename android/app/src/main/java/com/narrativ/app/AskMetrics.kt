package com.narrativ.app

import kotlinx.serialization.Serializable

/**
 * Ask Narrativ.ai's figures (owner, 1 Dec 2026: "lets add more questions to nano only"; "build 1-4"): the numbers sheet
 * (data/ask_sheet.json, narrativ/asksheet.py) and the catalogue of its figures, so one mechanism answers every
 * "ROCE above 20", "P/E under 15", "near the 52-week low", "highest ROE", "what is its debt to equity" without a rule per
 * question. Each figure has a key (the sheet's column), a label, a unit and the everyday words people use for it; the words
 * feed the typo fixer, the rules ([parse]) and Gemini Nano's form (AskModel), so a new figure joins all three at once.
 *
 * A number with a figure word is a filter ("roce above 20"); a figure with "high / low / best / near" and no number is a sort
 * ("highest roe", "near 52 week low"), never an invented cut-off. A stock without the figure is left out and the answer says
 * how many stocks have it. No Android dependency: unit-tested (AskMetricsTest).
 */
@Serializable
data class AskSheetFile(val v: Int = 0, val date: String = "", val cols: List<String> = emptyList(),
                        val defs: Map<String, String> = emptyMap(), val rows: Map<String, List<Double?>> = emptyMap())

/** The sheet's figures by stock, plus the figures picks.json itself holds (market cap, price, analyst upside, today's move). */
class AskSheet(private val file: AskSheetFile? = null) {
    private val col: Map<String, Int> = file?.cols?.withIndex()?.associate { (i, k) -> k to i }.orEmpty()
    val date: String? get() = file?.date?.ifBlank { null }
    fun def(key: String): String? = file?.defs?.get(key)
    val loaded: Boolean get() = file != null && file.rows.isNotEmpty()

    /** [key] for stock [p]: from picks.json for its own figures, else from the sheet; null when the data has none. */
    fun value(p: P, key: String): Double? = when (key) {
        "mcap" -> p.mc
        "price" -> p.p
        "upside" -> p.up
        "day" -> p.d1
        else -> col[key]?.let { i -> file?.rows?.get(p.s)?.getOrNull(i) }
    }

    companion object { val EMPTY = AskSheet(null) }
}

/** One figure: sheet key, label, unit ("%", "x", "days", "cr", "₹" or ""), the words for it (longest first when read),
 *  whether a higher value is the better one (null: neither), and its level (index in LEVELS) when it belongs to one. */
data class Figure(val key: String, val label: String, val unit: String, val words: List<String>, val higherBetter: Boolean? = null)

/** A figure filter: [key] [op] [value], op ">" or "<". */
@Serializable
data class Cond(val key: String, val op: String, val value: Double) {
    fun holds(v: Double?): Boolean = v != null && if (op == ">") v > value else v < value
    fun words(): String {
        val m = AskMetrics.byKey[key] ?: return "$key $op $value"
        return "${m.label} ${if (op == ">") ">" else "<"} ${AskMetrics.show(m, value)}"
    }
}

object AskMetrics {
    val ALL: List<Figure> = listOf(
        Figure("pe", "P/E", "x", listOf("price to earnings ratio", "price to earnings", "price earnings ratio", "earnings multiple", "pe ratio", "p/e ratio", "p/e", "pe", "p e"), false),
        Figure("pb", "P/B", "x", listOf("price to book value", "price to book", "p/b ratio", "pb ratio", "p/b", "pb"), false),
        Figure("ev_ebitda", "EV/EBITDA", "x", listOf("ev to ebitda", "ev/ebitda", "ev ebitda", "enterprise value to ebitda"), false),
        Figure("peg", "PEG", "x", listOf("peg ratio", "peg"), false),
        Figure("ind_pe", "Industry P/E", "x", listOf("industry p/e", "industry pe", "sector p/e", "sector pe", "peer pe", "peer p/e")),
        Figure("roe", "ROE", "%", listOf("return on equity", "roe"), true),
        Figure("roce3y", "ROCE, 3-year average", "%", listOf("3 year average roce", "3 year roce", "3y roce", "average roce", "roce 3 years", "roce over 3 years"), true),
        Figure("roce", "ROCE", "%", listOf("return on capital employed", "return on capital", "roce"), true),
        Figure("de", "Debt to equity", "x", listOf("debt to equity ratio", "debt to equity", "debt equity ratio", "debt/equity", "debt equity", "d/e", "de ratio", "leverage", "gearing"), false),
        Figure("nde", "Net debt / EBITDA", "x", listOf("net debt to ebitda", "net debt/ebitda", "net debt ebitda", "net debt"), false),
        Figure("icov", "Interest cover", "x", listOf("interest coverage ratio", "interest coverage", "interest cover"), true),
        Figure("cur", "Current ratio", "x", listOf("current ratio", "liquidity ratio"), true),
        Figure("netcash", "Net cash, % of market cap", "%", listOf("net cash", "cash rich", "cash pile"), true),
        Figure("margin_q", "EBITDA margin, latest quarter", "%", listOf("latest quarter margin", "quarterly margin", "quarter margin", "margin this quarter", "q margin"), true),
        Figure("margin", "EBITDA margin", "%", listOf("operating profit margin", "operating margins", "operating margin", "ebitda margins", "ebitda margin", "margins", "margin", "opm"), true),
        Figure("rev_3y", "Revenue growth a year, 3 years", "%", listOf("3 year revenue growth", "3 year sales growth", "3y revenue growth", "3y sales growth", "revenue cagr", "sales cagr", "topline cagr"), true),
        Figure("pat_3y", "Profit growth a year, 3 years", "%", listOf("3 year profit growth", "3y profit growth", "profit cagr", "pat cagr", "earnings cagr"), true),
        Figure("eps_3y", "EPS growth a year, 3 years", "%", listOf("eps growth", "eps cagr"), true),
        Figure("rev_ttm_g", "Revenue growth, last 4 quarters", "%", listOf("annual revenue growth", "yearly revenue growth", "ttm revenue growth", "annual sales growth", "ttm sales growth"), true),
        Figure("pat_ttm_g", "Profit growth, last 4 quarters", "%", listOf("annual profit growth", "yearly profit growth", "ttm profit growth", "annual earnings growth"), true),
        Figure("rev_yoy", "Revenue growth, latest quarter vs a year ago", "%", listOf("revenue growth", "sales growth", "topline growth", "revenue yoy", "sales yoy", "revenue grew", "sales grew"), true),
        Figure("pat_yoy", "Profit growth, latest quarter vs a year ago", "%", listOf("net profit growth", "profit growth", "earnings growth", "pat growth", "bottomline growth", "profit yoy", "profit grew", "earnings grew"), true),
        Figure("cfo", "Cash from operations, % of EBITDA", "%", listOf("cash from operations", "operating cash flow", "cash conversion", "cfo"), true),
        Figure("fcfy", "Free cash flow yield", "%", listOf("free cash flow yield", "fcf yield", "free cash flow", "fcf"), true),
        Figure("capex", "Capex, % of revenue", "%", listOf("capex to revenue", "capex to sales", "capex intensity", "capex % of revenue")),
        Figure("recv", "Receivable days", "days", listOf("receivable days", "receivables days", "debtor days", "debtors days", "receivables"), false),
        Figure("invd", "Inventory days", "days", listOf("inventory days", "inventory"), false),
        Figure("oi", "Other income, % of profit before tax", "%", listOf("other income"), false),
        Figure("dil", "Share dilution over 3 years", "%", listOf("equity dilution", "share dilution", "dilution"), false),
        Figure("cwip", "Capital work in progress, % of fixed assets", "%", listOf("capital work in progress", "cwip")),
        Figure("rev_cr", "Revenue, last 4 quarters", "cr", listOf("annual revenue", "annual sales", "revenue", "sales", "turnover", "topline"), true),
        Figure("pat_cr", "Profit, last 4 quarters", "cr", listOf("annual profit", "net profit", "profit", "pat", "earnings", "bottomline"), true),
        Figure("from_hi", "From the 52-week high", "%", listOf("from 52 week high", "from the 52 week high", "from its 52 week high", "from their 52 week high", "below 52 week high", "below the 52 week high", "off 52 week high", "from the high", "from high", "off highs", "off the high"), true),
        Figure("from_lo", "Above the 52-week low", "%", listOf("above 52 week low", "above the 52 week low", "from 52 week low", "from the 52 week low", "off the low", "from the low"), false),
        Figure("hi52", "52-week high", "₹", listOf("52 week high", "52wk high", "52 wk high", "1 year high", "one year high", "yearly high", "year high")),
        Figure("lo52", "52-week low", "₹", listOf("52 week low", "52wk low", "52 wk low", "1 year low", "one year low", "yearly low", "year low")),
        Figure("ret3m", "Return over 3 months", "%", listOf("3 month return", "3 months return", "3m return", "return in 3 months", "returns in 3 months", "last 3 months return", "3 month returns", "3 month performance"), true),
        Figure("ret6m", "Return over 6 months", "%", listOf("6 month return", "6 months return", "6m return", "return in 6 months", "returns in 6 months", "last 6 months return", "6 month returns", "6 month performance"), true),
        Figure("d200", "From the 200-day average", "%", listOf("200 day moving average", "200 day average", "200 dma", "200dma", "200 day ma", "200 day"), true),
        Figure("rs", "Relative strength percentile", "", listOf("relative strength", "rs rating", "rs rank"), true),
        Figure("inst", "Institutional holding", "%", listOf("institutional holding", "institutional stake", "institutional ownership", "institution holding", "fii holding", "dii holding", "fii stake", "dii stake", "mutual fund holding"), true),
        Figure("prom_chg", "Promoter holding change, last quarter", "%", listOf("promoter holding changing", "promoter holding changed", "promoter stake changing", "promoter holding change", "promoter stake change", "change in promoter holding", "promoter change")),
        Figure("prom", "Promoter holding", "%", listOf("promoter holding", "promoter stake", "promoter shareholding", "promoters holding", "promoters stake", "promoter share"), true),
        Figure("deliv", "Delivery, % of volume (1 month)", "%", listOf("delivery percentage", "delivery volume", "delivery %", "delivery")),
        Figure("mcap", "Market cap", "cr", listOf("market capitalisation", "market capitalization", "market cap", "mcap", "m cap"), null),
        Figure("upside", "Analysts' average target above today's price", "%", listOf("analyst upside", "upside to target", "target upside", "upside"), true),
        Figure("price", "Price", "₹", listOf("share price", "stock price", "current price", "cmp", "ltp"), null),
        Figure("day", "Today's move", "%", listOf("today's move", "todays move", "move today", "change today"), null),
    )
    val byKey: Map<String, Figure> = ALL.associateBy { it.key }

    /** Every figure word, longest first: "net debt to ebitda" is read before "net debt" and "pe ratio" before "pe". */
    private val WORDS: List<Pair<String, Figure>> = ALL.flatMap { m -> m.words.map { it to m } }.sortedByDescending { it.first.length }

    /** Words the figure reader ([read], [GROUPS]) relies on: never "corrected" into another word ("near" is not "year"). */
    private val READ_WORDS = listOf("near nearest close closest around hitting touching within fallen dropped crashed corrected",
        "between least atleast exceeding exceeds greater lower higher having filter gainers losers losing making profitable",
        "increasing increased reducing reduced adding raising cutting trimming buying selling stake beat beats sorted ordered ranked",
        "ratios financials fundamentals multiples numbers figures metrics stats shareholding ownership owns changing changed",
        "lowest highest largest smallest strongest weakest cheapest positive negative indebted")

    /** The single words of all figure words, for the typo fixer and so they are never read as a stock code. */
    val TERMS: Set<String> = (ALL.flatMap { it.words + it.label.lowercase() } + READ_WORDS)
        .flatMap { Regex("""[a-z]{2,}""").findAll(it).map { m -> m.value }.toList() }.toSet()

    // each word quoted on its own: Regex.escape quotes the whole string (\Q...\E), so a space pattern put inside it is literal
    private fun pat(w: String): Regex = Regex("""(?<![a-z0-9/])${w.split(" ").joinToString("[- ]?") { Regex.escape(it) }}(?![a-z0-9/])""")
    private val PATS: List<Triple<String, Figure, Regex>> = WORDS.map { (w, m) -> Triple(w, m, pat(w)) }

    /** The figures [s] names, in order, each once, with where it was found; overlapping words keep the longest. */
    fun mentions(s: String): List<Pair<Figure, IntRange>> {
        val taken = mutableListOf<IntRange>()
        val out = mutableListOf<Pair<Figure, IntRange>>()
        for ((_, m, r) in PATS) for (hit in r.findAll(s)) {
            if (taken.any { it.first <= hit.range.last && hit.range.first <= it.last }) continue
            taken += hit.range; out += m to hit.range
        }
        return out.sortedBy { it.second.first }.distinctBy { it.first.key }
    }

    fun keysIn(s: String): List<String> = mentions(s).map { it.first.key }

    /** A value with its unit: "22.6x", "19.1%", "136 days", "₹2,383 cr", "₹2,990". */
    fun show(m: Figure, v: Double?): String {
        v ?: return "–"
        return when (m.unit) {
            "%" -> fmt(v, 1) + "%"
            "x" -> fmt(v, if (kotlin.math.abs(v) >= 100) 0 else 2).let { if ('.' in it) it.trimEnd('0').trimEnd('.') else it } + "x"
            "days" -> fmt(v, 0) + " days"
            "cr" -> "₹" + fmt(v, 0) + " cr"
            "₹" -> "₹" + fmt(v, 2)
            else -> fmt(v, 1)
        }
    }

    // ------------------------------------------------------------ reading figure filters and sorts

    private const val NUMBER = """(-?\d[\d,]*(?:\.\d+)?)\s*(%|x|times|days|lakh crore|lakh cr|k crore|k cr|crores?|cr|k)?"""
    private const val ABOVE = """above|over|more than|greater than|higher than|at least|atleast|minimum|min|exceeding|exceeds|>=|>|\+|plus"""
    private const val BELOW = """below|under|less than|lower than|at most|atmost|maximum|max|upto|up to|within|<=|<|not more than"""
    private const val HIGH = """highest|high|best|top|strong|strongest|good|great|excellent|most|max|maximum|largest|biggest|rising|positive"""
    private const val LOW = """lowest|low|least|cheapest|weakest|weak|minimum|smallest|falling|negative|poor"""

    /** The figure filters and figure sort [s] names, and [s] with those words blanked (so "revenue above 1000 cr" is not also
     *  read as a market cap). Market cap stays with the market-cap reader ([Ask.parse]) except when written "market cap". */
    data class Read(val where: List<Cond>, val sort: String?, val rest: String)

    @Suppress("CyclomaticComplexMethod", "LongMethod")
    fun read(s0: String): Read {
        var s = s0
        val where = mutableListOf<Cond>()
        var sort: String? = null
        fun blank(r: IntRange) { s = s.substring(0, r.first) + " ".repeat(r.last - r.first + 1) + s.substring(r.last + 1) }
        fun num(n: String, unit: String?): Double? {
            val v = n.replace(",", "").toDoubleOrNull() ?: return null
            return when {
                unit == null -> v
                unit.startsWith("lakh") -> v * 100_000
                unit == "k" || unit.startsWith("k ") -> v * 1_000
                else -> v
            }
        }
        // special phrases first: "near / close to the 52 week low", "within 10% of 52 week high", "fallen 30% from highs"
        Regex("""(?:within|less than|under)\s+(\d+(?:\.\d+)?)\s*%?\s*(?:of|from)\s+(?:the|its|their)?\s*(52[- ]?week|52wk|1 year|one year|yearly)?\s*(highs?|lows?)""")
            .findAll(s).toList().forEach { m ->
                val n = m.groupValues[1].toDouble()
                if (m.groupValues[3].startsWith("high")) where += Cond("from_hi", ">", -n) else where += Cond("from_lo", "<", n)
                blank(m.range)
            }
        Regex("""(?:fallen|fell|falls|fall|down|dropped|drop|crashed|crash|corrected|lost|declined|off|below)\s+(?:more than|over|at least|by)?\s*(\d+(?:\.\d+)?)\s*%?\s*(?:or more\s+)?(?:from|below|off)\s+(?:the|its|their)?\s*(?:52[- ]?week|52wk|1 year|one year|yearly|all[- ]time)?\s*highs?""")
            .findAll(s).toList().forEach { m -> where += Cond("from_hi", "<", -m.groupValues[1].toDouble()); blank(m.range) }
        Regex("""(?:near|close to|at|around|nearest|closest to|hitting|touching)\s+(?:the|its|their)?\s*(?:52[- ]?week|52wk|1 year|one year|yearly|year)\s*(highs?|lows?)|(?:near|close to|at)\s+(?:the|their|its)?\s*(highs|lows)\b""")
            .findAll(s).toList().forEach { m ->
                val hi = (m.groupValues[1] + m.groupValues[2]).startsWith("high")
                if (sort == null) sort = if (hi) "m:from_hi:d" else "m:from_lo:a"
                blank(m.range)
            }
        // sign words: "loss making", "profitable", "positive free cash flow", "promoters buying / selling"
        listOf(
            Regex("""\b(loss[- ]making|making losses|in losses|loss making companies)\b""") to Cond("pat_cr", "<", 0.0),
            Regex("""\b(profitable|profit making|making profits?)\b""") to Cond("pat_cr", ">", 0.0),
            Regex("""\b(promoters? (?:are |is )?(?:buying|increas\w*|adding|raising)|promoter buying|promoters? increased (?:their )?(?:stake|holding)|insider buying)\b""") to Cond("prom_chg", ">", 0.0),
            Regex("""\b(promoters? (?:are |is )?(?:selling|reduc\w*|cutting|trimming)|promoter selling|promoters? reduced (?:their )?(?:stake|holding))\b""") to Cond("prom_chg", "<", 0.0),
            Regex("""\b(positive (?:free cash flow|fcf)|fcf positive|free cash flow positive)\b""") to Cond("fcfy", ">", 0.0),
            Regex("""\b(negative (?:free cash flow|fcf)|fcf negative|burning cash)\b""") to Cond("fcfy", "<", 0.0),
            Regex("""\b(above (?:the |their )?200 ?(?:day|dma)(?: average| moving average)?)\b""") to Cond("d200", ">", 0.0),
            Regex("""\b(cash rich|net cash positive|more cash than debt)\b""") to Cond("netcash", ">", 0.0),
            Regex("""\b(below (?:the |their )?200 ?(?:day|dma)(?: average| moving average)?)\b""") to Cond("d200", "<", 0.0),
        ).forEach { (r, c) -> r.find(s)?.let { m -> if (where.none { it.key == c.key }) where += c; blank(m.range) } }
        // "<figure> above 20", "roce > 20%", "pe of less than 15", "debt to equity under 0.5", "roe between 15 and 25"
        for ((m, range) in mentions(s)) {
            if (m.key == "mcap" && !Regex("""market cap|mcap|m cap""").containsMatchIn(s.substring(range))) continue
            val after = s.substring(range.last + 1)
            val between = Regex("""^\s*(?:is|of|are|was)?\s*between\s+$NUMBER\s*(?:and|to|-)\s*$NUMBER""").find(after)
            val cmp = Regex("""^\s*(?:is|of|are|was|ratio|should be|that is|which is)?\s*(?:$ABOVE|$BELOW)\s*$NUMBER""").find(after)
            val sym = Regex("""^\s*(>=|<=|>|<)\s*$NUMBER""").find(after)
            val before = s.substring(0, range.first)
            val pre = Regex("""(?:(?:$ABOVE|$BELOW)\s+)?$NUMBER\s*\+?\s*(?:%\s*)?(?:or more\s+|and above\s+|plus\s+)?$""").find(before)
            when {
                between != null -> {
                    num(between.groupValues[1], between.groupValues[2].ifBlank { null })?.let { where += Cond(m.key, ">", it) }
                    num(between.groupValues[3], between.groupValues[4].ifBlank { null })?.let { where += Cond(m.key, "<", it) }
                    blank(range); blank(IntRange(range.last + 1, range.last + between.range.last + 1))
                }
                cmp != null || sym != null -> {
                    val g = cmp ?: sym ?: continue
                    val word = g.value.trim()
                    val n = num(g.groupValues[1], g.groupValues[2].ifBlank { null }) ?: continue
                    val above = Regex("""^(?:is |of |are |was |ratio |should be |that is |which is )?($ABOVE)""").containsMatchIn(word) || word.startsWith(">")
                    where += Cond(m.key, if (above) ">" else "<", n)
                    blank(range); blank(IntRange(range.last + 1, range.last + g.range.last + 1))
                }
                pre != null && pre.value.isNotBlank() && Regex("""\d""").containsMatchIn(pre.value) &&
                    !Regex("""\b(top|first|last|best|highest)\s+\d+\s*$""").containsMatchIn(before) &&
                    // "under 5000 cr pe ..." is a market cap before the figure, not the figure's own number
                    (m.unit == "cr" || pre.groupValues[2].isBlank() || !Regex("""cr|crore|lakh|^k""").containsMatchIn(pre.groupValues[2])) -> {
                    // "20%+ roce", "above 20% roce", "15 or more roe"
                    val n = num(pre.groupValues[1], pre.groupValues[2].ifBlank { null }) ?: continue
                    val below = Regex("""^\s*($BELOW)""").containsMatchIn(pre.value)
                    where += Cond(m.key, if (below) "<" else ">", n)
                    blank(IntRange(range.first - pre.value.length, range.first - 1)); blank(range)
                }
                else -> {
                    // "highest roe", "low pe", "roe is high", "best margins", "top 5 roe": a sort, not a cut-off. The adjective is
                    // blanked with the figure, so "high roe companies" is not also read as "good quality".
                    val hiB = Regex("""\b($HIGH)\s+(?:\d+\s+)?(?:[a-z]+\s+)?$""").find(before)
                    val loB = Regex("""\b($LOW)\s+(?:\d+\s+)?(?:[a-z]+\s+)?$""").find(before)
                    val hiA = Regex("""^\s*(?:is|are)?\s*($HIGH)\b""").find(after)
                    val loA = Regex("""^\s*(?:is|are)?\s*($LOW)\b""").find(after)
                    // "sort by roe", "ranked by roce", "top 10 stocks by roe", "cheapest buys by pe" (the adjective sets the order)
                    val sorted = Regex("""\b(sort(?:ed)?|order(?:ed)?|rank(?:ed)?|stocks|companies|shares|names|buys|holds|sells|ones)\s+by\s+(?:the\s+)?$""").find(before)
                    val byAdj = if (sorted == null) null else Regex("""\b(cheapest|lowest|highest|best|top|biggest|smallest)\b(?=[a-z0-9\s]*$)""").find(before.substring(0, sorted.range.first))
                    val dir = when {
                        m.key == "mcap" -> null
                        sort != null && !Regex("""^\s*(?:is|are)?\s*(positive|negative)\b|\b(positive|negative)\s+$""").let { it.containsMatchIn(after) || it.containsMatchIn(before) } -> null
                        hiB != null -> "d" to hiB.range.first..(hiB.range.first + hiB.groupValues[1].length - 1)
                        loB != null -> "a" to loB.range.first..(loB.range.first + loB.groupValues[1].length - 1)
                        hiA != null -> "d" to (range.last + 1 + hiA.range.first)..(range.last + 1 + hiA.range.last)
                        loA != null -> "a" to (range.last + 1 + loA.range.first)..(range.last + 1 + loA.range.last)
                        sorted != null && byAdj != null -> (if (byAdj.value in setOf("cheapest", "lowest", "smallest")) "a" else "d") to
                            (if (byAdj.value == "top") sorted.range else byAdj.range)
                        sorted != null -> (if (m.higherBetter == false) "a" else "d") to sorted.range
                        else -> null
                    }
                    val word = dir?.let { s.substring(it.second.first, it.second.last + 1).trim() }
                    when {
                        dir == null -> {}
                        // "positive / negative profit growth" is a sign, not an order
                        word == "positive" || word == "negative" -> { where += Cond(m.key, if (word == "positive") ">" else "<", 0.0); blank(range); blank(dir.second) }
                        // "top 5 roe": the sort; "top 5" stays for the count
                        word == "top" -> { sort = "m:${m.key}:${dir.first}"; blank(range) }
                        else -> { sort = "m:${m.key}:${dir.first}"; blank(range); blank(dir.second) }
                    }
                }
            }
        }
        return Read(where.distinctBy { it.key + it.op }, sort, s)
    }

    /** Whether [sort] is a figure sort ("m:roe:d"), and its key and direction. */
    fun sortOf(sort: String?): Pair<Figure, Boolean>? {
        val parts = sort?.split(":") ?: return null
        if (parts.size != 3 || parts[0] != "m") return null
        val m = byKey[parts[1]] ?: return null
        return m to (parts[2] == "d")
    }

    fun sortWords(sort: String?): String? = sortOf(sort)?.let { (m, desc) ->
        when {
            m.key == "from_hi" -> if (desc) "Closest to the 52-week high first" else "Furthest below the 52-week high first"
            m.key == "from_lo" -> if (desc) "Furthest above the 52-week low first" else "Closest to the 52-week low first"
            else -> "Sorted by ${m.label}, ${if (desc) "highest" else "lowest"} first"
        }
    }

    /** The figure lines for one stock: "ROCE: 19.1%". A figure the data does not have says so. */
    fun lines(p: P, keys: List<String>, sheet: AskSheet): List<String> = keys.mapNotNull { byKey[it] }.map { m ->
        val v = sheet.value(p, m.key)
        val extra = when (m.key) {
            "pe" -> sheet.value(p, "ind_pe")?.let { " (industry P/E ${show(byKey.getValue("ind_pe"), it)})" }.orEmpty()
            "roce" -> sheet.value(p, "roce3y")?.let { " (3-year average ${show(byKey.getValue("roce3y"), it)})" }.orEmpty()
            "hi52" -> sheet.value(p, "from_hi")?.let { " (price ${show(byKey.getValue("from_hi"), it)} from it)" }.orEmpty()
            "lo52" -> sheet.value(p, "from_lo")?.let { " (price ${show(byKey.getValue("from_lo"), it)} above it)" }.orEmpty()
            "prom" -> sheet.value(p, "prom_chg")?.let { " (${pctStr(it)} last quarter)" }.orEmpty()
            else -> ""
        }
        when {
            v != null -> "${m.label}: ${show(m, v)}$extra."
            !sheet.loaded && m.key !in NATIVE -> "${m.label}: the figures haven't loaded yet; ask again in a moment."
            else -> "${m.label}: not in the data for ${p.c}."
        }
    }

    /** The figures a broad word asks about on a stock: "debt" -> debt to equity, net debt / EBITDA, interest cover. */
    val GROUPS: List<Pair<Regex, List<String>>> = listOf(
        Regex("""\bdebt\b|\bborrowings?\b|\bleverage\b""") to listOf("de", "nde", "icov"),
        Regex("""\bvaluation (numbers|multiples|ratios)\b|\bmultiples\b|\bvaluation metrics\b""") to listOf("pe", "pb", "ev_ebitda", "ind_pe"),
        Regex("""\breturns? ratios?\b|\breturn on\b""") to listOf("roe", "roce", "roce3y"),
        Regex("""\bgrowth (numbers|rates?)\b|\bhow fast (is it|are they) growing\b""") to listOf("rev_yoy", "pat_yoy", "rev_3y", "pat_3y"),
        Regex("""\bcash flows?\b""") to listOf("cfo", "fcfy"),
        Regex("""\bworking capital\b""") to listOf("recv", "invd"),
        Regex("""\b52[- ]?week (range|high and low|high low|low and high)\b|\b52[- ]?week\b""") to listOf("hi52", "lo52"),
        Regex("""\bshareholding\b|\bwho owns\b|\bownership\b""") to listOf("prom", "inst"),
        Regex("""\bkey (numbers|figures|ratios|metrics|stats)\b|\bfundamentals\b|\bfinancials\b|\bratios\b|\bnumbers\b""") to listOf("pe", "roe", "roce", "de", "rev_yoy", "pat_yoy", "margin"),
    )

    /** The figure keys a stock question asks about: figure words, then the broad words above. */
    fun askedOf(s: String): List<String> {
        if (Regex("""\b(52[- ]?week|52wk|yearly|1 year|one year)\s+(high\s+(and|&|n|or)\s+low|low\s+(and|&|n|or)\s+high)\b""").containsMatchIn(s)) return listOf("hi52", "lo52")
        // a figure named ("debt to equity", "52 week high") is answered as asked; the broad words only when none is named
        val direct = keysIn(s)
        if (direct.isNotEmpty()) return direct.take(6)
        return GROUPS.firstOrNull { (r, _) -> r.containsMatchIn(s) }?.second.orEmpty()
    }

    /** Figures picks.json itself holds (always there, sheet or not). */
    val NATIVE = setOf("mcap", "price", "upside", "day")

    /** The figures compared when two stocks are compared and none is named. */
    val COMPARE_DEFAULT = listOf("pe", "roce", "de", "rev_yoy", "pat_yoy", "from_hi")

    /** The prompt part that lists the figures for Gemini Nano: "key (label)". */
    fun promptList(): String = ALL.joinToString(", ") { "${it.key} (${it.label})" }
}
