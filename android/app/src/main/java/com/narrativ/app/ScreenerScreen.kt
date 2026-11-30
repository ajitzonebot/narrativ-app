@file:OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)

package com.narrativ.app

import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Sort
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer

/**
 * Screener filter. minTier[i] = 0 means any; otherwise the stock's tier must be 1..minTier[i]. A stock not checked at a level
 * the filter sets is left out unless includeGrey is on (feedback #171: Discovery top + Outlook top showed 880 stocks, 879 of
 * them never checked at Outlook).
 * research: "Any" / "Researched" (in research.json or with a verification state) / "Verified" (verification passed).
 */
/** A filter as JSON in the screen's saved state. */
val FiltSaver = androidx.compose.runtime.saveable.Saver<Filt, String>(
    save = { json.encodeToString(Filt.serializer(), it) },
    restore = { runCatching { json.decodeFromString(Filt.serializer(), it) }.getOrNull() })
val StringSetSaver = androidx.compose.runtime.saveable.Saver<Set<String>, ArrayList<String>>(
    save = { ArrayList(it) }, restore = { it.toSet() })

@Serializable
data class Filt(
    val name: String = "", val minTier: List<Int> = List(7) { 0 }, val disc: List<Int> = emptyList(), val setup: String = "Any",
    val mcap: String = "Any", val industry: String = "", val includeGrey: Boolean = false, val showRemoved: Boolean = false,
    val verdict: String? = null, val turnaround: Boolean = false, val sort: String = "Score", val q: String = "", val bq: Boolean = false,
    val dc: String? = null, val syms: List<String> = emptyList(), val research: String = "Any",
    /** true for an industry opened from a list (ind: preset): exact name, so the count matches the list; the typed "Industry contains" field stays a substring. */
    val industryExact: Boolean = false,
    /** 50-day vs 200-day average (feedback #170): one of [CROSSES]. */
    val cross: String = "Any",
    /** Conviction of Buys (feedback #205): one of [CONVICTIONS]; anything but Any keeps Buys only. */
    val cv: String = "Any",
    /** The filter sentence's decision blank: one of [CALLS] (verified Buys, all Buys, Buys with research pending, Holds, any). */
    val call: String = "Any",
    /** Today's price against the entry zone (P.ez): one of [ZONES]. */
    val zone: String = "Any",
) {
    /** How many filters beyond the category are set (shown on the Filters button). */
    fun active(): Int = minTier.count { it != 0 } + (if (disc.isNotEmpty()) 1 else 0) + (if (setup != "Any") 1 else 0) + (if (mcap != "Any") 1 else 0) +
        (if (industry.isNotBlank()) 1 else 0) + (if (includeGrey) 1 else 0) + (if (showRemoved) 1 else 0) + (if (turnaround) 1 else 0) +
        (if (cross != "Any") 1 else 0) + (if (cv != "Any") 1 else 0) + (if (call != "Any") 1 else 0) + (if (zone != "Any") 1 else 0)

    /** Same filter as [o] apart from name, sort, search text and the chips outside the sheet (preset highlight). */
    fun sameAs(o: Filt): Boolean = copy(name = "", sort = "Score", q = "", research = "Any", dc = null, syms = emptyList(), cv = "Any", call = "Any", zone = "Any") ==
        o.copy(name = "", sort = "Score", q = "", research = "Any", dc = null, syms = emptyList(), cv = "Any", call = "Any", zone = "Any")

    /** Same sentence as [o] (a saved card is highlighted while it is on screen): everything but name, sort and search text. */
    fun sameSentence(o: Filt): Boolean = copy(name = "", sort = "Score", q = "") == o.copy(name = "", sort = "Score", q = "")
}

val PRESETS = listOf(
    Filt("Top tiers", verdict = "Prime candidate"),
    Filt("Quality + cheap", minTier = listOf(0, 2, 2, 0, 0, 0, 0), includeGrey = false),
    Filt("Under-owned quality", minTier = listOf(0, 3, 0, 0, 0, 0, 0), disc = listOf(1, 2), includeGrey = false),
    Filt("Turnaround", turnaround = true),
    Filt("Beaten-up quality", bq = true),
)
val MCAP = listOf("Any", "< 1k cr", "1k–5k cr", "5k–20k cr", "> 20k cr")
val SETUPS = listOf("Any", "Breakout", "Pullback", "Base", "No setup")
val SORTS = listOf("Score", "Quality", "Momentum", "Change today", "Market cap")
private val RESEARCH = listOf("Any", "Researched", "Verified")
/** feedback #170: month = 21 trading days, 3 months = 63; golden = the 50-day rose above the 200-day, death = fell below */
val CROSSES = listOf("Any", "Golden cross, last month", "Golden cross, last 3 months", "50-day above 200-day", "Death cross, last 3 months")
fun crossMatch(p: P, c: String): Boolean = when (c) {
    "Golden cross, last month" -> p.ma == 1 && (p.gx ?: 999) <= 21
    "Golden cross, last 3 months" -> p.ma == 1 && (p.gx ?: 999) <= 63
    "50-day above 200-day" -> p.ma == 1
    "Death cross, last 3 months" -> p.ma == 0 && (p.gx ?: 999) <= 63
    else -> true
}
/** Row note while a cross filter is on: "Golden cross today" / "… 3 trading days ago". */
fun crossNote(p: P, c: String): String? {
    if (c == "Any" || c == "50-day above 200-day") return null
    val g = p.gx ?: return null
    return (if (p.ma == 1) "Golden cross " else "Death cross ") + when (g) { 0 -> "today"; 1 -> "1 trading day ago"; else -> "$g trading days ago" }
}

/** "Show me all stocks" (feedback #331, 30 Nov 2026: "this screen doesn't show full list of stocks"): the default sentence,
 *  with or without search text, narrows nothing, so it lists every stock in the file, the ones the rules removed too (last),
 *  and its count matches Search's "All N results" and the export. Any other sentence hides removed stocks unless "Show
 *  removed stocks" is on, as before. */
fun Filt.allStocks(): Boolean = copy(name = "", sort = "Score", q = "", showRemoved = false, includeGrey = false) == DEFAULT_SENTENCE

/** [researched] tells whether Claude has research on a stock (AppState.researched); only the "Researched" filter uses it. */
fun Filt.match(p: P, researched: (P) -> Boolean = { it.vf in setOf("pass", "caution", "fail") }): Boolean {
    if (p.out != null && !showRemoved && !allStocks()) return false
    if (q.isNotBlank() && !"${p.c} ${p.n} ${p.i ?: ""}".contains(q.trim(), true)) return false
    if (research == "Verified" && !p.verified()) return false
    if (research == "Researched" && !researched(p)) return false
    if (!callMatch(p, call)) return false
    if (verdict != null && p.vd != verdict) return false
    if (turnaround && !p.turn) return false
    if (bq && p.bq == null) return false
    if (syms.isNotEmpty() && p.s !in syms) return false
    if (dc != null && (p.dc ?: "Not rated") != dc) return false
    minTier.forEachIndexed { i, m ->
        if (m == 0 || i == 5) return@forEachIndexed
        val t = p.tier(i)
        if (t == 0) { if (!includeGrey) return false } else if (t > m) return false
    }
    if (disc.isNotEmpty() && p.tier(5) !in disc) return false
    if (setup != "Any" && p.su != setup) return false
    if (!crossMatch(p, cross)) return false
    if (!cvMatch(p, cv)) return false
    if (!zoneMatch(p, zone)) return false
    val mc = p.mc
    if (mcap != "Any") {
        if (mc == null) return false
        val ok = when (mcap) { "< 1k cr" -> mc < 1000; "1k–5k cr" -> mc in 1000.0..5000.0; "5k–20k cr" -> mc in 5000.0..20000.0; else -> mc > 20000 }
        if (!ok) return false
    }
    if (industry.isNotBlank() && !(if (industryExact) (p.i ?: "").equals(industry.trim(), true) else (p.i ?: "").contains(industry.trim(), true))) return false
    return true
}

private fun Filt.sorted(l: List<P>): List<P> = when (sort) {
    "Quality" -> l.sortedByDescending { it.sc.getOrNull(1) ?: -1 }
    "Momentum" -> l.sortedByDescending { it.sc.getOrNull(4) ?: -1 }
    "Change today" -> l.sortedByDescending { it.d1 ?: -99.0 }
    "Market cap" -> l.sortedByDescending { it.mc ?: -1.0 }
    else -> l.sortedByDescending { it.pr }
}

/** The Stocks list for this filter: the stocks it matches, in the order of its sort (what the screen shows and exports). */
fun Filt.results(picks: List<P>, researched: (P) -> Boolean): List<P> =
    sorted(picks.filter { match(it, researched) }).let { l -> if (allStocks()) l.sortedBy { it.out != null } else l }  // all stocks: removed ones last

/** The second line of a removed stock's row, under its grey "Not rated" tag: "Removed · Valuation failed: overvalued ...". */
fun removedRowLine(p: P): String? = removalReason(p)?.replace("Removed by the rules", "Removed")?.replaceFirst(": ", " · ")

/** The note under a row while a cross or price filter is on: "Golden cross 3 trading days ago · In the entry zone"; null otherwise. */
fun stockRowNote(p: P, f: Filt): String? =
    listOfNotNull(crossNote(p, f.cross), if (f.zone != "Any") zoneWhere(p) else null).joinToString(" · ").ifBlank { null }

/** The level a removed stock failed, as the Stocks rows name it ("Stability" .. "Outlook"). Out.l counts levels from 1
 *  (1 = Stability, the order of P.t and LEVEL_SHORT); empty for a number outside them. */
fun removedLevel(o: Out): String = LEVEL_SHORT.getOrElse(o.l - 1) { "" }

/**
 * Why the rules removed a stock, in plain words, for the stock page's decision box under "Not rated" (owner, 29 Nov 2026):
 * "Removed by the rules: Valuation failed: overvalued on all 3 anchors (P/B)". Only what the row holds: the level or the
 * rule's words drop out when missing. Null for a stock not removed.
 */
fun removalReason(p: P): String? {
    val o = p.out ?: return null
    val failed = removedLevel(o).takeIf { it.isNotBlank() }?.let { "$it failed" }
    val what = o.w?.trim()?.trimEnd('.')?.takeIf { it.isNotBlank() }
    return (listOf("Removed by the rules") + listOfNotNull(failed, what)).joinToString(": ")
}

/** Filter a preset string opens with (Home Explore chips, Market, Search, quadrant list). Plain Stocks tab: the default
 *  sentence, "Show me all stocks" (feedback #317). */
fun presetFilt(preset: String?, pf: PicksFile): Filt = when {
    preset == null -> DEFAULT_SENTENCE
    preset.startsWith("v:") -> Filt(verdict = preset.removePrefix("v:"))
    preset.startsWith("ind:") -> Filt(industry = preset.removePrefix("ind:"), industryExact = true)
    // Search's "All N results" (owner, 29 Nov 2026): Search lists removed stocks too, so Stocks opens with them shown
    preset.startsWith("q:") -> Filt(q = preset.removePrefix("q:"), showRemoved = true)
    preset == "bq" -> Filt(bq = true)
    // feedback #213: Home's quick-filter chips open Stocks with the same chip on
    preset == "vf" -> Filt(research = "Verified")
    preset == "hcb" -> Filt(cv = "High")
    // the funnel's tip (FunnelScreen.kt): every verified Buy, any conviction, anywhere against the entry price
    preset == "vb" -> Filt(call = "Verified Buys")
    // Watchlist (Settings): every saved stock, removed ones too, so the list matches the count (review 26 Nov 2026)
    preset.startsWith("wl:") -> Filt(name = "Watchlist", syms = preset.removePrefix("wl:").split(",").filter { it.isNotBlank() }.ifEmpty { listOf("-") }, showRemoved = true)
    preset.startsWith("syms:") -> preset.removePrefix("syms:").let { s ->  // "syms:Title|A,B" or "syms:A,B"
        val title = s.substringBefore("|", "").ifBlank { "Selected stocks" }
        Filt(name = title, syms = s.substringAfter("|").split(",").filter { it.isNotBlank() }.ifEmpty { listOf("-") })
    }
    preset.startsWith("d:") -> Filt(dc = preset.removePrefix("d:"), showRemoved = preset.endsWith("Sell"))
    preset.startsWith("sec:") -> preset.removePrefix("sec:").let { sec ->  // feedback #68: a sector opens its stocks
        Filt(name = "$sec sector", syms = pf.picks.filter { p -> p.i?.let { SECTOR_OF[it] } == sec }.map { it.s }.ifEmpty { listOf("-") }) }
    else -> Filt()
}

/**
 * Stocks: search, saved sentences (name, sentence, today's count), the filter sentence (owner, 28 Nov 2026, "say it as a
 * sentence": tap a blank for its choices with counts, "+" to add more), count with Sort and More filters (sheet, h07), rows
 * (code, seal, decision, setup · industry, seven level dots, sparkline, price, day move), then near misses when few match.
 * No funnel chart here (feedback #162: it stays on Home).
 */
@Composable
fun ScreenerScreen(st: AppState, preset: String?) {
    val pf = st.picks ?: return
    val ctx = LocalContext.current
    val prefs = remember { ctx.getSharedPreferences("narrativ", Context.MODE_PRIVATE) }
    var saved by remember { mutableStateOf(runCatching { json.decodeFromString(ListSerializer(Filt.serializer()), prefs.getString("filters", "[]")!!) }.getOrDefault(emptyList())) }
    val store: (List<Filt>) -> Unit = { l -> saved = l; prefs.edit().putString("filters", json.encodeToString(ListSerializer(Filt.serializer()), l)).apply() }
    // filters survive opening a stock and coming back (owner, 30 Nov 2026): kept in the screen's saved state (MainActivity NavEntry)
    var f by rememberSaveable(preset, stateSaver = FiltSaver) { mutableStateOf(presetFilt(preset, pf)) }
    var open by rememberSaveable(preset) { mutableStateOf<String?>(null) }
    var extra by rememberSaveable(preset, stateSaver = StringSetSaver) { mutableStateOf(setOf<String>()) }
    var sheet by remember { mutableStateOf(false) }
    var sortMenu by remember { mutableStateOf(false) }
    val researched: (P) -> Boolean = { st.researched(it) }
    val names: (Int) -> List<String> = { i -> (1..5).map { tierName(st, i, it) } }
    val res = remember(f, pf, st.research) { f.results(pf.picks, researched) }
    // when few match: stocks that miss exactly one blank, with what they miss
    val misses = remember(f, pf, st.research) { if (res.size >= 3) emptyList() else nearMisses(st, f, pf.picks, researched, names) }
    // a search finds nothing in this sentence: how many stocks it finds outside it
    val outside = remember(f, pf, st.research) { if (f.q.isBlank() || res.isNotEmpty()) 0 else pf.picks.count { Filt(q = f.q).match(it, researched) } }
    val load: (Filt) -> Unit = { g -> f = g; extra = emptySet(); open = null }
    // owner, 29 Nov 2026: the share icon exports this list (every matching stock, in this order) as CSV or PDF
    var exportOpen by remember { mutableStateOf(false) }
    val exported = remember(res, f) { exportRows(res) { stockRowNote(it, f) } }
    val exporter = rememberStocksExporter(st, exported, PdfHead(sentenceLine(f, extra, names), exportAlsoLine(f), pdfCountLine(res.size, pf.date)))
    LazyColumn(Modifier.fillMaxSize().pageBackground(), contentPadding = PaddingValues(bottom = 110.dp)) {
        item {
            TopBar(st, "Stocks", back = st.stack.size > 1, big = st.stack.size == 1) {
                if (res.isNotEmpty()) StocksExportIcon(onClick = { exportOpen = true })
            }
        }
        item {
            Row(Modifier.padding(horizontal = 16.dp, vertical = 6.dp).fillMaxWidth().clip(rr(14.dp)).background(C.hi.copy(alpha = 0.07f))
                .padding(horizontal = 12.dp, vertical = 11.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Search, null, tint = C.dim, modifier = Modifier.size(20.dp)); Spacer(Modifier.width(8.dp))
                BasicTextField(f.q, { f = f.copy(q = it) }, singleLine = true, textStyle = TextStyle(color = C.white, fontSize = 15.sp), cursorBrush = SolidColor(C.blue),
                    modifier = Modifier.weight(1f),
                    decorationBox = { inner -> if (f.q.isEmpty()) T("Search ${fmt(pf.picks.size.toDouble(), 0)} stocks", 15.sp, C.dim); inner() })
                if (f.q.isNotEmpty()) Icon(Icons.Rounded.Close, "Clear", tint = C.dim, modifier = Modifier.clickable { f = f.copy(q = "") }.size(20.dp))
            }
        }
        if (saved.isNotEmpty()) item {
            SavedSentences(st, saved, f, researched, onOpen = { s -> load(s.copy(q = f.q)) }, onDelete = { s ->
                store(saved.filter { it !== s }); st.toast = "Removed ${s.name}"
            }, onNew = { load(DEFAULT_SENTENCE.copy(sort = f.sort)) })
        }
        item {
            SentenceBlock(st, f, open, extra, researched, savedAlready = saved.any { it.sameSentence(f) },
                onFilt = { f = it }, onOpen = { open = it }, onExtra = { extra = it }) { name ->
                val nf = f.copy(name = name, q = "")
                store(saved + nf)
                st.toast = "Saved as ${nf.name}"
            }
        }
        item {
            // what narrows the list besides the sentence: a list that opened Stocks, a verdict, Beaten-up quality (tap to clear)
            val tags = listOfNotNull(
                f.syms.takeIf { it.isNotEmpty() }?.let { (f.name.ifBlank { "Selected stocks" }) to { f = f.copy(syms = emptyList(), name = "") } },
                f.verdict?.let { it to { f = f.copy(verdict = null) } },
                f.bq.takeIf { it }?.let { "Beaten-up quality" to { f = f.copy(bq = false) } })
            if (tags.isNotEmpty()) Row(Modifier.horizontalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, top = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                tags.forEach { (label, clear) -> ToggleChip(label, true, clear, icon = Icons.Rounded.Close) }
            }
        }
        item {
            Row(Modifier.padding(start = 18.dp, end = 16.dp, top = 12.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                T("${fmt(res.size.toDouble(), 0)} stock${if (res.size == 1) "" else "s"}", 17.sp, weight = FontWeight.SemiBold, modifier = Modifier.weight(1f), maxLines = 1)
                Box {
                    CtlButton(Icons.AutoMirrored.Rounded.Sort, f.sort) { sortMenu = true }
                    DropdownMenu(sortMenu, { sortMenu = false }, containerColor = C.chip) {
                        SORTS.forEach { s -> DropdownMenuItem(text = { Text(s, color = if (s == f.sort) C.blue else C.white, fontSize = 14.sp) }, onClick = { f = f.copy(sort = s); sortMenu = false }) }
                    }
                }
                CtlButton(Icons.Rounded.Tune, "More filters", f.includeGrey || f.showRemoved || (f.industry.isNotBlank() && !f.industryExact)) { sheet = true }
            }
        }
        if (res.isEmpty()) item {
            if (outside > 0) Column {
                Empty("No stock in this sentence matches “${f.q.trim()}”.")
                MoreLink("Search all stocks ($outside)", Modifier.padding(horizontal = 18.dp, vertical = 4.dp)) { load(Filt(q = f.q, sort = f.sort)) }
            } else Empty(if (misses.isEmpty()) "No stock matches this sentence today. Tap a blank to change it." else "No stock matches this sentence today.")
        }
        // feedback #331: every row, no "Show more" (the list is lazy, so 2,000+ rows cost no more than the ones on screen)
        val shown = res
        itemsIndexed(shown, key = { _, p -> p.s }) { k, p ->
            val zoneNote = if (f.zone != "Any") zoneWhere(p) else null
            val cross = crossNote(p, f.cross)
            StockListRow(st, p, k, shown.lastIndex, stockRowNote(p, f),
                if (cross == null && zoneNote != null) (if (zoneNote.startsWith("In ")) TierC.darkGreen else C.dim) else null)
        }
        if (misses.isNotEmpty()) {
            item {
                Box(Modifier.padding(start = 18.dp, end = 16.dp, top = 16.dp, bottom = 6.dp)) {
                    if (Look.paper) PaperLabel("Close: one blank off", C.dim, 10.sp) else T("Close: one blank off", 13.sp, C.dim, FontWeight.SemiBold)
                }
            }
            itemsIndexed(misses, key = { _, m -> "miss:" + m.first.s }) { k, (p, miss) -> StockListRow(st, p, k, misses.lastIndex, miss, null) }
        }
    }
    if (exportOpen && res.isNotEmpty()) StocksExportSheet(res.size, onCsv = { exportOpen = false; exporter.csv() },
        onPdf = { exportOpen = false; exporter.pdf() }, onDismiss = { exportOpen = false })
    if (sheet) FilterSheet(st, f, saved, onDismiss = { sheet = false }, onApply = { f = it; sheet = false }) { nf ->
        store(saved + nf)
        st.toast = "Saved as ${nf.name}"
    }
}

/** A row of the Stocks list in its panel (Classic) or on the paper under a rule (Paper). */
@Composable
private fun StockListRow(st: AppState, p: P, k: Int, last: Int, note: String?, noteColor: Color?) {
    val r = 20.dp
    val shape = RoundedCornerShape(topStart = if (k == 0) r else 0.dp, topEnd = if (k == 0) r else 0.dp,
        bottomStart = if (k == last) r else 0.dp, bottomEnd = if (k == last) r else 0.dp)
    // Paper: rows sit on the paper under a rule (no panel), like the mock-up
    Column(Modifier.padding(horizontal = 16.dp).fillMaxWidth().then(if (Look.paper) Modifier else Modifier.clip(shape).background(C.card))) {
        if (Look.paper && k == 0) Box(Modifier.fillMaxWidth().height(1.dp).background(C.white))
        StockRow(st, p, note, noteColor)
        if (k < last) HLineDivider(Modifier.padding(horizontal = S.cardPad))
    }
}

@Composable
internal fun CtlButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, on: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.clip(rr(16.dp)).background(if (on) C.teal.copy(alpha = 0.18f) else C.chip)
        .then(if (on) Modifier.border(1.dp, C.teal, rr(16.dp)) else Modifier).clickable(onClick = onClick)
        .padding(horizontal = 12.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Icon(icon, null, tint = C.white, modifier = Modifier.size(16.dp)); T(label, 13.sp, maxLines = 1)
    }
}

/** One stock in the list: code, Claude tick, decision; setup · industry (or why it was removed); seven level dots; sparkline, price, day move. */
@Composable
fun StockRow(st: AppState, p: P, note: String? = null, noteColor: Color? = null) {
    if (Look.paper) return PaperStockRow(st, p, note, noteColor)
    Row(Modifier.fillMaxWidth().clickable { st.go(Screen.Stock(p.s)) }.padding(horizontal = S.cardPad, vertical = 9.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                T(p.c, 16.sp, weight = FontWeight.Bold, maxLines = 1, modifier = Modifier.weight(1f, false))
                StockTick(st, p)
                Spacer(Modifier.width(6.dp))
                if (p.out != null) TierChip("Not rated", TierC.grey, 10.sp) else p.dc?.let { DecisionChip(it, 11.sp) }
            }
            if (p.out != null) T(removedRowLine(p) ?: p.n, 12.sp, TierC.lightRed, maxLines = 1)
            else Text(androidx.compose.ui.text.buildAnnotatedString {
                pushStyle(androidx.compose.ui.text.SpanStyle(color = C.white)); append(setupName(p.su, p.tb == 1)); pop(); append(" · " + (p.i ?: p.n))
            }, fontSize = 13.sp, color = C.dim, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Box(Modifier.padding(top = 5.dp)) { LevelDots(p, 7.dp) }
            note?.let { T(it, 11.sp, noteColor ?: if (it.startsWith("Golden")) TierC.lightGreen else TierC.lightRed, maxLines = 1, modifier = Modifier.padding(top = 3.dp)) }
        }
        Sparkline(p.sp, Modifier.padding(horizontal = 8.dp).size(52.dp, 26.dp))
        Column(Modifier.widthIn(min = 76.dp), horizontalAlignment = Alignment.End) {
            T(priceStr(p.p), 15.sp, weight = FontWeight.Bold, maxLines = 1)
            T(pct2(p.d1), 12.sp, gainColor(p.d1), maxLines = 1)
        }
    }
}

/** The call's tags, the same on every list (feedback #205, #213; owner, 27 Nov 2026): the green seal when Narrativ.ai verified
 *  it (no mark otherwise), the solid decision tag, and the conviction word for Buys (High green, Medium amber, Low grey). */
@Composable
fun androidx.compose.foundation.layout.RowScope.CallTags(p: P) {
    if (p.verified()) VerifiedSeal(17.dp)
    // a removed stock: the grey "Not rated" tag, as on its page and in Search (owner, 29 Nov 2026); the row's next line says why
    if (p.out != null) TierChip("Not rated", TierC.grey, 10.sp) else p.dc?.let { DecisionChip(it, 10.sp) }
    if (p.out == null && p.dc in setOf("Buy", "Strong Buy")) p.cv?.let { cv ->
        // owner, 27 Nov 2026: when a long code leaves too little room, the word scrolls right to left instead of being cut
        Text(cv, fontSize = 10.5.sp, fontFamily = PaperFonts.label, fontWeight = FontWeight.Bold, maxLines = 1, softWrap = false,
            color = when (cv) { "High" -> TierC.darkGreen; "Medium" -> C.amber; else -> C.grey }, modifier = Modifier.weight(1f, false).rowMarquee())
    }
}

/** Paper look, one stock in the list (mock-up): code + verdict in its ink and the decision tag; seven dots, setup in capitals,
 *  conviction squares, industry; a 30-day line; price over the day's move with an arrow. Same facts as Classic's row. */
@Composable
fun PaperStockRow(st: AppState, p: P, note: String? = null, noteColor: Color? = null) {
    val col = if ((p.d1 ?: 0.0) >= 0) TierC.darkGreen else TierC.red
    Row(Modifier.fillMaxWidth().clickable { st.go(Screen.Stock(p.s)) }.padding(horizontal = S.cardPad, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            // feedback #120: two lines: code, tick, call, setup, conviction / dots, verdict · industry
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                // the code never shrinks; the setup word gives way first (screenshot 26 Nov: codes were cut to "ARRO…")
                Text(p.c, fontSize = 15.sp, fontFamily = PaperFonts.headline, fontWeight = FontWeight.Bold, color = C.white, maxLines = 1, softWrap = false)
                CallTags(p)
            }
            if (p.out != null) T(removedRowLine(p) ?: p.n, 12.sp, TierC.lightRed, maxLines = 1)
            else Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                InkDots(p.t, 6.dp, 2.dp)
                Text(androidx.compose.ui.text.buildAnnotatedString {
                    if (p.vd.isNotBlank()) { pushStyle(androidx.compose.ui.text.SpanStyle(color = verdictColor(p.vd), fontStyle = androidx.compose.ui.text.font.FontStyle.Italic)); append(p.vd); pop(); append(" · ") }
                    append(p.i ?: p.n)
                }, fontSize = 11.sp, color = C.dim, maxLines = 1, modifier = Modifier.weight(1f, false).rowMarquee())
            }
            note?.let { T(it, 10.5.sp, noteColor ?: if (it.startsWith("Golden")) TierC.darkGreen else TierC.red, maxLines = 1) }  // feedback #170
        }
        InkSpark(p.sp, col, Modifier.padding(horizontal = 6.dp).size(54.dp, 22.dp))
        Column(Modifier.widthIn(min = 70.dp), horizontalAlignment = Alignment.End) {
            T(priceStr(p.p), 13.sp, weight = FontWeight.SemiBold, maxLines = 1)
            T(arrowPct(p.d1), 11.sp, col, maxLines = 1)
        }
    }
}

/** Filters (mockup h07): Claude research, presets, level tiers, setup, market cap, industry, toggles; Save / Show N stocks. */
@Composable
fun FilterSheet(st: AppState, start: Filt, saved: List<Filt>, onDismiss: () -> Unit, onApply: (Filt) -> Unit, onSave: (Filt) -> Unit) {
    val pf = st.picks ?: return
    var d by remember { mutableStateOf(start) }
    val n = remember(d, pf, st.research) { pf.picks.count { d.match(it) { p -> st.researched(p) } } }
    val nVer = remember(pf) { pf.picks.count { it.verified() } }
    val nRes = remember(pf, st.research) { pf.picks.count { st.researched(it) } }
    BottomSheet(onDismiss, "More filters", titleExtra = {
        T("Reset", 14.sp, C.blue, modifier = Modifier.clip(rr(8.dp)).clickable { d = Filt(sort = d.sort, q = d.q) }.padding(4.dp))
    }) {
        Label("Narrativ.ai research")
        Row(Modifier.fillMaxWidth().clip(rr(14.dp)).background(C.chip).padding(3.dp), horizontalArrangement = Arrangement.spacedBy(3.dp)) {
            RESEARCH.forEach { r ->
                val on = d.research == r
                Row(Modifier.weight(1f).clip(rr(11.dp)).background(if (on) TierC.lightGreen.copy(alpha = 0.15f) else Color.Transparent)
                    .then(if (on) Modifier.border(1.dp, TierC.lightGreen, rr(11.dp)) else Modifier).clickable { d = d.copy(research = r) }
                    .padding(vertical = 9.dp), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
                    if (r == "Verified") Icon(Icons.Rounded.Check, null, tint = TierC.lightGreen, modifier = Modifier.padding(end = 4.dp).size(14.dp))
                    T(r, 13.sp, if (on) C.white else C.muted, maxLines = 1)
                    when (r) { "Researched" -> nRes; "Verified" -> nVer; else -> null }?.let { T(" $it", 13.sp, C.dim, maxLines = 1) }
                }
            }
        }
        Label("Presets")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            (PRESETS + saved).forEach { p ->
                // a saved sentence comes back whole; a preset keeps the sentence's decision, conviction and price
                val fromSaved = p in saved
                ToggleChip(p.name, d.sameAs(p), {
                    d = if (fromSaved) p.copy(name = "", sort = d.sort, q = d.q)
                    else p.copy(name = "", sort = d.sort, q = d.q, research = d.research, dc = d.dc, syms = d.syms, call = d.call, zone = d.zone, cv = d.cv)
                })
            }
        }
        Row(Modifier.padding(top = 14.dp, bottom = 4.dp)) { T("Level at least", 12.sp, C.dim); T(" · tiers best to worst", 12.sp, C.dim.copy(alpha = 0.7f)) }
        LEVELS.indices.forEach { i ->
            val names = (1..5).map { tierName(st, i, it) }
            val sub = if (i == 5) (if (d.disc.isEmpty()) "Any stage" else d.disc.sorted().joinToString(", ") { names[it - 1] })
                else d.minTier[i].let { m -> if (m == 0) "Any" else if (m == 1) names[0] else "${names[m - 1]} or better" }
            Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.width(124.dp)) {
                    T(LEVEL_SHORT[i], 14.sp, weight = FontWeight.Medium, maxLines = 1)
                    T(sub, 11.sp, if (sub == "Any" || sub == "Any stage") C.dim else C.white, maxLines = 1)
                }
                Row(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                    val anyOn = if (i == 5) d.disc.isEmpty() else d.minTier[i] == 0
                    Box(Modifier.weight(1.4f).height(30.dp).clip(rr(7.dp)).background(C.hi.copy(alpha = if (anyOn) 0.15f else 0.05f))
                        .clickable { d = if (i == 5) d.copy(disc = emptyList()) else d.copy(minTier = d.minTier.toMutableList().also { it[i] = 0 }) },
                        contentAlignment = Alignment.Center) { T("Any", 11.sp, if (anyOn) C.white else C.dim, if (anyOn) FontWeight.SemiBold else FontWeight.Normal) }
                    (1..5).forEach { t ->
                        val inn = if (i == 5) t in d.disc else d.minTier[i].let { it != 0 && t <= it }
                        Box(Modifier.weight(1f).height(30.dp).clip(rr(7.dp)).background(C.hi.copy(alpha = if (inn) 0.10f else 0.05f))
                            .clickable {
                                d = if (i == 5) d.copy(disc = if (t in d.disc) d.disc - t else d.disc + t)
                                else d.copy(minTier = d.minTier.toMutableList().also { it[i] = if (it[i] == t) 0 else t })
                            }, contentAlignment = Alignment.Center) {
                            Box(Modifier.fillMaxWidth(0.6f).height(5.dp).clip(rr(3.dp)).background(tierColor(t).copy(alpha = if (inn) 1f else 0.28f)))
                        }
                    }
                }
            }
            HLineDivider()
        }
        Label("Setup")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            SETUPS.forEach { s -> ToggleChip(if (s == "Any") "Any" else setupLabel(s), d.setup == s, { d = d.copy(setup = s) }) }
        }
        Label("50-day vs 200-day average")
        val nCross = remember(d, pf, st.research) { CROSSES.associateWith { c -> pf.picks.count { d.copy(cross = c).match(it) { p -> st.researched(p) } } } }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            CROSSES.forEach { c -> ToggleChip(c, d.cross == c, { d = d.copy(cross = c) }, count = if (c == "Any") null else nCross[c]) }
        }
        Label("Conviction (Buys only)")
        val nCv = remember(d, pf, st.research) { CONVICTIONS.drop(1).associateWith { c -> pf.picks.count { d.copy(cv = c).match(it) { p -> st.researched(p) } } } }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            CONVICTIONS.forEach { c -> ToggleChip(c, d.cv == c, { d = d.copy(cv = c) }, count = nCv[c]) }
        }
        Label("Market cap")
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            MCAP.forEach { s -> ToggleChip(s, d.mcap == s, { d = d.copy(mcap = s) }) }
        }
        Label("Industry contains")
        Box(Modifier.fillMaxWidth().clip(rr(12.dp)).background(C.chip).padding(horizontal = 12.dp, vertical = 11.dp)) {
            BasicTextField(d.industry, { d = d.copy(industry = it, industryExact = false) }, singleLine = true, textStyle = TextStyle(color = C.white, fontSize = 14.sp), cursorBrush = SolidColor(C.blue),
                modifier = Modifier.fillMaxWidth(), decorationBox = { inner -> if (d.industry.isEmpty()) T("e.g. Chemicals", 14.sp, C.dim); inner() })
        }
        Spacer(Modifier.height(8.dp))
        listOf(Triple("Include stocks not checked at a level", d.includeGrey) { v: Boolean -> d = d.copy(includeGrey = v) },
            // all stocks always lists removed ones (feedback #331): the switch shows on and does nothing there
            Triple("Show removed stocks" + if (d.allStocks()) " (always on for all stocks)" else "", d.showRemoved || d.allStocks()) { v: Boolean ->
                if (!d.allStocks()) d = d.copy(showRemoved = v) },
            Triple("Turnarounds only", d.turnaround) { v: Boolean -> d = d.copy(turnaround = v) }).forEachIndexed { k, (label, on, set) ->
            Row(Modifier.fillMaxWidth().clickable { set(!on) }.padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                T(label, 14.sp, modifier = Modifier.weight(1f))
                Switch(on, { set(it) }, colors = SwitchDefaults.colors(checkedTrackColor = C.teal, uncheckedTrackColor = C.chip, uncheckedThumbColor = C.dim,
                    uncheckedBorderColor = Color.Transparent))
            }
            if (k < 2) HLineDivider()
        }
        Row(Modifier.fillMaxWidth().padding(top = 16.dp), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Box(Modifier.clip(rr(16.dp)).border(1.dp, C.teal, rr(16.dp))
                .clickable { onSave(d.copy(name = "Saved ${saved.size + 1}", q = "")) }.padding(horizontal = 18.dp, vertical = 13.dp)) {
                T("Save", 15.sp, C.blue, FontWeight.SemiBold)
            }
            PrimaryButton("Show ${fmt(n.toDouble(), 0)} stock${if (n == 1) "" else "s"}", Modifier.weight(1f)) { onApply(d) }
        }
    }
}

@Composable
private fun Label(text: String) = T(text, 12.sp, C.dim, modifier = Modifier.padding(top = 14.dp, bottom = 6.dp))

@Composable
fun FChip(text: String, on: Boolean, color: Color, onClick: () -> Unit) {
    Box(Modifier.clip(rr(16.dp)).then(if (Look.paper) Modifier.border(1.dp, if (on) color else C.line) else Modifier.background(if (on) color.copy(alpha = 0.22f) else C.card2))
        .then(if (on && !Look.paper) Modifier.border(1.dp, color, rr(16.dp)) else Modifier).clickable(onClick = onClick)
        .heightIn(min = 40.dp).padding(horizontal = 12.dp, vertical = 10.dp), contentAlignment = Alignment.Center) { T(text, 12.sp, if (on) C.white else C.grey, FontWeight.Medium, maxLines = 1) }
}

@Composable
fun ChipRow(items: List<String>, selected: String?, pad: androidx.compose.ui.unit.Dp = 16.dp, onClick: (String) -> Unit) {
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = pad, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        items.forEach { FChip(it, it == selected, C.teal) { onClick(it) } }
    }
}
