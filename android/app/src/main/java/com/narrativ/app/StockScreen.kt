package com.narrativ.app

import android.graphics.Bitmap
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.TrendingDown
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.FavoriteBorder
import androidx.compose.material.icons.rounded.Lightbulb
import androidx.compose.material.icons.rounded.RocketLaunch
import androidx.compose.material.icons.rounded.Sell
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Storefront
import androidx.compose.material.icons.rounded.VerifiedUser
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.graphics.rememberGraphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/*
 * Stock page (redesign, mockups s01..s11 in scratchpad/mock/out_stock): header with code, name and the watch heart
 * (plus feedback), price on the Summary tab, nine pill tabs with tier dots, one pager.
 * Summary: SummaryTab.kt. Level tabs and the Promises sheet: LevelTabs.kt. Filings and the Summary sheets: StockScreens2.kt.
 */
val STOCK_TABS = listOf("Summary") + LEVEL_SHORT + "Filings"

@Composable
fun StockScreen(st: AppState, sym: String, startTab: Int = 0) {
    val p = st.pick(sym)
    // loading vs missing: placeholders until each load attempt has finished, only then "not in today's data" / "no chart"
    var detLoaded by remember(sym) { mutableStateOf(false) }
    var chartLoaded by remember(sym) { mutableStateOf(false) }
    // keyed on the files' auto-refresh generation too: a changed file is shown in place (screen, tab and scroll stay)
    val det by produceState<Detail?>(null, sym, st.gen("data/fin/${Repo.seg(sym)}.json")) {
        try {
            st.cachedDetail(sym)?.let { value = it }  // instant from the phone copy
            st.detail(sym)?.let { value = it }        // then today's data
        } finally { detLoaded = true }
    }
    // held / phone copy at once (no placeholder while the network answers), then the network copy if it changed
    val chart by produceState(cachedChart(sym), sym, st.gen("data/charts/${Repo.seg(sym)}.json")) {
        value = cachedChart(sym)  // another symbol on the same screen: never keep the previous stock's chart
        try { loadChart(st, sym) { value = it; chartLoaded = true } } finally { chartLoaded = true }
    }
    // removed by the rules and no per-stock file published (most removed stocks): the tabs that need the file say so
    val removedNoFile = p?.out != null && det == null && detLoaded
    val code = p?.c ?: sym.substringBeforeLast(".")
    // the company name only; never the industry in its place (that is under the price)
    val name = companyName(p?.n)
    val pager = rememberPagerState(initialPage = startTab.coerceIn(0, STOCK_TABS.lastIndex)) { STOCK_TABS.size }
    val scope = rememberCoroutineScope()
    var storyOpen by remember(sym) { mutableStateOf(false) }
    val tabs = STOCK_TABS.mapIndexed { i, t ->
        TabSpec(t, if (i in 1..LEVEL_SHORT.size && (p != null || det != null)) tierColor(det?.levels?.get(LEVELS[i - 1])?.t ?: p?.tier(i - 1) ?: 0) else null)
    }
    // feedback #316: the screen is recorded into a graphics layer as it draws, so "Share as image" / "Save as PDF" take what is on it
    val layer = rememberGraphicsLayer()
    val ctx = LocalContext.current
    val statusTop = WindowInsets.statusBars.getTop(LocalDensity.current)
    var shareOpen by remember(sym) { mutableStateOf(false) }
    var pdfShot by remember(sym) { mutableStateOf<Bitmap?>(null) }
    val fileName = shareFileName(code, st.picks?.date)
    val savePdf = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/pdf")) { uri ->
        val shot = pdfShot
        pdfShot = null
        if (uri != null && shot != null) scope.launch {
            val ok = withContext(Dispatchers.IO) { writePdf(ctx, shot, uri) }
            st.toast = if (ok) "Saved as PDF" else "Could not save the PDF"
        }
    }
    // owner, 29 Nov 2026: Export as CSV / JSON through the save dialog; the text is built when the option is tapped
    var exportText by remember(sym) { mutableStateOf<String?>(null) }
    fun saver(kind: String) = { uri: android.net.Uri? ->
        val text = exportText
        exportText = null
        if (uri != null && text != null) scope.launch {
            val ok = withContext(Dispatchers.IO) { writeText(ctx, text, uri) }
            st.toast = if (ok) "Saved as $kind" else "Could not save the $kind"
        }
        Unit
    }
    val saveCsv = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/csv"), saver("CSV"))
    val saveJson = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json"), saver("JSON"))
    val exportName = exportFileName(sym, st.picks?.date)
    Column(Modifier.fillMaxSize().drawWithContent { layer.record { this@drawWithContent.drawContent() }; drawLayer(layer) }
        .background(C.bg).pageBackground()) {
        TopBar(st, code, "Stock · $code · ${STOCK_TABS[pager.currentPage]}", subtitle = name.ifBlank { null },
            link = det?.stock?.website?.takeIf { it.startsWith("http") }) {
            val on = sym in st.watch
            IconBtn(if (on) Icons.Rounded.Favorite else Icons.Rounded.FavoriteBorder, if (on) "Remove from watchlist" else "Add to watchlist",
                tint = if (on) C.red else C.white) { st.toggleWatch(sym) }
            if (p != null || det != null) IconBtn(Icons.Rounded.Share, "Share") { shareOpen = true }
        }
        if (shareOpen) {
            val story = shareStoryText(sym, p, det?.narrativ)
            val subject = "$code on Narrativ"
            ShareOptionsSheet(code, story != null,
                onSummary = {
                    shareOpen = false
                    shareText(ctx, subject, shareSummaryText(sym, p, det, reviewState(st, sym), topTenRank(st, sym), st.picks?.date, Look.paper))
                },
                onStory = { shareOpen = false; story?.let { shareText(ctx, "$code's story", it) } },
                onImage = {
                    shareOpen = false
                    scope.launch {
                        val shot = captureLayer(layer, statusTop)
                        val file = shot?.let { withContext(Dispatchers.IO) { writeSharePng(ctx, it, fileName) } }
                        if (file == null) st.toast = "Could not make the picture"
                        else shareFile(ctx, file, "image/png", subject, listOfNotNull(subject, st.picks?.date?.let { "Data of ${skDay(it, true)}" }).joinToString(", ") +
                            ". $SHARE_DISCLAIMER")
                    }
                },
                onPdf = {
                    shareOpen = false
                    scope.launch {
                        val shot = captureLayer(layer, statusTop)
                        if (shot == null) st.toast = "Could not make the PDF"
                        else { pdfShot = shot; runCatching { savePdf.launch("$fileName.pdf") }.onFailure { pdfShot = null; st.toast = "Could not save the PDF" } }
                    }
                },
                onCsv = {
                    shareOpen = false
                    exportText = shareCsv(sym, p, det, st.picks?.date)
                    runCatching { saveCsv.launch("$exportName.csv") }.onFailure { exportText = null; st.toast = "Could not save the CSV" }
                },
                onJson = det?.let { d ->
                    {
                        shareOpen = false
                        exportText = shareJson(sym, d, st.picks?.date, skToday().toString())
                        runCatching { saveJson.launch("$exportName.json") }.onFailure { exportText = null; st.toast = "Could not save the JSON" }
                    }
                },
                onDismiss = { shareOpen = false })
        }
        val narr = det?.narrativ
        if (pager.currentPage == 0 && p != null) PriceBlock(p, if (narr != null) ({ storyOpen = true }) else null)
        if (storyOpen && narr != null) StorySheet(code, narr, onShare = { shareStoryText(sym, p, narr)?.let { shareText(ctx, "$code's story", it) } }) { storyOpen = false }
        TabStrip(tabs, pager.currentPage, { i -> scope.launch { pager.animateScrollToPage(i) } }, Modifier.padding(top = 8.dp, bottom = 6.dp))
        HorizontalPager(pager, Modifier.fillMaxWidth().weight(1f), beyondViewportPageCount = 1) { page ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, top = 6.dp, bottom = 110.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)) {
                when {
                    p == null && det == null && !detLoaded -> {
                        Card(Modifier.fillMaxWidth()) {
                            Skel(160.dp, 18.dp); Spacer(Modifier.height(10.dp)); Skel(null, 12.dp); Spacer(Modifier.height(6.dp)); Skel(220.dp, 12.dp)
                        }
                        Card(Modifier.fillMaxWidth()) { Skel(null, 150.dp) }
                    }
                    p == null && det == null -> {
                        Card(Modifier.fillMaxWidth()) {
                            T("Not in today's data", 15.sp, weight = FontWeight.SemiBold)
                            st.memory?.stocks?.firstOrNull { it.symbol == sym }?.dropReason?.let { T(it, 13.sp, C.dim) }
                        }
                        var research by remember { mutableStateOf(false) }
                        Card(Modifier.fillMaxWidth(), pad = S.cardPad) { LinkRow("Narrativ.ai's research") { research = true } }
                        if (research) ResearchSheet(st, sym, null) { research = false }
                    }
                    page == 0 -> SummaryTab(st, sym, p, det, chart, detLoaded, chartLoaded) { i -> scope.launch { pager.animateScrollToPage(i) } }
                    // owner, 29 Nov 2026: a removed stock without its file leaves Filings empty instead of "Loading filings…" for good
                    removedNoFile && page == STOCK_TABS.lastIndex -> Unit
                    page == STOCK_TABS.lastIndex -> FilingsTab(det)
                    else -> LevelTab(st, sym, p, det, chart, page - 1, removedNoFile)
                }
            }
        }
    }
}

/** Price, change today, industry and market cap (Summary tab only); the Story pill on the right, under feedback and heart. */
@Composable
private fun PriceBlock(p: P, onStory: (() -> Unit)? = null) {
  Row(Modifier.fillMaxWidth().padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
    Column(Modifier.weight(1f).padding(start = 16.dp)) {
        Row(verticalAlignment = Alignment.Bottom) {
            T("₹${skFx(p.p, 2)}", 30.sp, weight = FontWeight.Bold, maxLines = 1)
            Spacer(Modifier.width(8.dp))
            T(if (Look.paper) arrowPct(p.d1) else skSgn(p.d1, 2), 15.sp, gainColor(p.d1), modifier = Modifier.padding(bottom = 5.dp), maxLines = 1)
            T(" today", 15.sp, C.muted, modifier = Modifier.padding(bottom = 5.dp), maxLines = 1)
        }
        // feedback #126: industry, business type and market cap once, here (Paper adds the type: "Finance · NBFC · ₹2,785 cr")
        // feedback #279: a line too long for the row scrolls right to left (as list rows do); one that fits stays still
        T(listOfNotNull(p.i, p.bt.takeIf { Look.paper }, p.mc?.let { "₹${fmt(it, 0)} cr" }).joinToString(" · "), 12.sp, C.dim, maxLines = 1,
            modifier = Modifier.rowMarquee())
    }
    if (onStory != null) {
        Spacer(Modifier.width(S.s))
        StoryButton(onStory)
    }
  }
}

/** Pill button that opens the Story sheet (JSON field `narrativ`). */
@Composable
private fun StoryButton(onClick: () -> Unit) {
    Row(Modifier.height(34.dp).clip(CircleShape).background(C.teal.copy(alpha = 0.13f)).border(1.dp, C.teal, CircleShape)
        .clickable(onClick = onClick).padding(horizontal = S.m), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Icon(Icons.Rounded.AutoStories, null, tint = C.blue, modifier = Modifier.size(16.dp))
        T("Story", 13.sp, C.blue, FontWeight.SemiBold, maxLines = 1)
    }
}

private val NARR_MONTHS = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

/** "2030-03-31" -> "Mar 2030"; null when it doesn't parse. */
internal fun narrDue(due: String?): String? {
    val parts = due?.split("-") ?: return null
    val y = parts.getOrNull(0)?.toIntOrNull() ?: return null
    val m = parts.getOrNull(1)?.toIntOrNull()?.takeIf { it in 1..12 } ?: return "$y"
    return "${NARR_MONTHS[m - 1]} $y"
}

/** The date a dated line adds, "Mar 2027", or null when there is none or the text already says it (sheet and share text). */
internal fun narrDueFor(text: String, due: String?): String? = narrDue(due)?.takeIf { d -> !text.contains(d, ignoreCase = true) }

/**
 * The Story sheet (owner, 29 Nov 2026): the one line on top, then TODAY (what they do, how it's going)
 * and NEXT (what's changing, why it matters, can we trust it, price, watch). Rows without data are hidden, and NEXT with
 * them. Files without `next` (older data) show the old Plans to grow / What could go wrong rows under NEXT instead.
 */
@Composable
private fun StorySheet(code: String, n: NarrativSheet, onShare: () -> Unit, onDismiss: () -> Unit) {
    val name = code.removeSuffix(".NS").removeSuffix(".BO")
    // owner, 29 Nov 2026: share the story from the sheet itself (the same text as "Share the story" in the share menu)
    BottomSheet(onDismiss, "$name's story", titleExtra = {
        Box(Modifier.size(48.dp).clip(CircleShape).clickable(onClick = onShare), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Share, "Share the story", tint = C.blue, modifier = Modifier.size(22.dp))
        }
    }) {
        n.oneLine?.takeIf { it.isNotBlank() }?.let { t ->
            T(t, 15.sp, C.white, FontWeight.SemiBold, lineHeight = 21.sp, modifier = Modifier.padding(bottom = S.s))
        }
        StoryToday(n)
        val nx = n.next
        if (nx != null) StoryNext(nx) else StoryNextOld(n)
    }
}

/** TODAY: what they do, how it's going. */
@Composable
private fun StoryToday(n: NarrativSheet) {
    // owner, 29 Nov 2026: "How they make money" is no longer shown (the `money` field stays in the data for older versions)
    val what = n.what?.takeIf { it.isNotBlank() }
    val going = n.going?.takeIf { it.text.isNotBlank() }
    if (what == null && going == null) return
    NarrHeader("TODAY")
    var first = true
    what?.let { t -> NarrSep(first); first = false; NarrRow(Icons.Rounded.Storefront, "What they do", C.dim) { NarrBody(t) } }
    going?.let { g ->
        val bad = g.tone == "bad"
        NarrSep(first)
        NarrRow(if (bad) Icons.AutoMirrored.Rounded.TrendingDown else Icons.AutoMirrored.Rounded.TrendingUp, "How it's going",
            if (bad) TierC.lightRed else TierC.lightGreen) { NarrBody(g.text) }
    }
}

/** NEXT from the pipeline's `next` block. */
@Composable
private fun StoryNext(nx: NarrativNext) {
    val ctx = LocalContext.current
    val changing = nx.changing.filter { it.text.isNotBlank() }.take(4)
    val why = nx.why?.takeIf { it.text.isNotBlank() }
    val trust = nx.trust?.takeIf { it.text.isNotBlank() }
    val price = nx.price?.takeIf { it.isNotBlank() }
    val watch = nx.watch?.takeIf { !it.next.isNullOrBlank() || !it.breaks.isNullOrBlank() }
    val red = nx.watchRed.filter { it.text.isNotBlank() }.take(2)
    if (changing.isEmpty() && why == null && trust == null && price == null && watch == null && red.isEmpty()) return
    NarrHeader("NEXT")
    var first = true
    if (changing.isNotEmpty()) {
        NarrSep(first); first = false
        NarrRow(Icons.Rounded.RocketLaunch, "What's changing", TierC.lightGreen) { changing.forEach { NarrDated(it.text, it.due) } }
    }
    why?.let { w ->
        NarrSep(first); first = false
        NarrRow(Icons.Rounded.Lightbulb, "Why it matters", TierC.yellow) { NarrBody(w.text); NarrQuote(ctx, w) }
    }
    trust?.let { t ->
        NarrSep(first); first = false
        NarrRow(Icons.Rounded.VerifiedUser, "Can we trust it", C.dim) { NarrBody(t.text); NarrQuote(ctx, t) }
    }
    price?.let { pr ->
        NarrSep(first); first = false
        val col = nx.priceTier?.let { tierColor(it) } ?: C.dim
        NarrRow(Icons.Rounded.Sell, "Price", col) { NarrPrice(pr, nx.priceTier) }
    }
    if (watch != null || red.isNotEmpty()) {
        NarrSep(first)
        NarrRow(Icons.Rounded.Visibility, "Watch", if (red.isNotEmpty()) TierC.lightRed else C.dim) {
            red.forEach { r -> NarrRed(ctx, r) }
            watch?.next?.takeIf { it.isNotBlank() }?.let { NarrDated("Next check: $it", watch.due) }
            watch?.breaks?.takeIf { it.isNotBlank() }?.let { b ->
                val t = "The story breaks if: $b"
                Text(buildAnnotatedString {
                    append(t)
                    narrDueFor(t, watch.breaksDue)?.let { withStyle(SpanStyle(color = C.dim)) { append(" (checked by $it)") } }
                }, color = TierC.lightRed, fontSize = 14.sp, lineHeight = 20.sp)
            }
        }
    }
}

/** NEXT for files without `next`: the old Plans to grow / What could go wrong rows, so nothing is lost. */
@Composable
private fun StoryNextOld(n: NarrativSheet) {
    val plans = n.plans.filter { it.text.isNotBlank() }.take(2)
    val risks = n.risks.filter { it.isNotBlank() }.take(2)
    if (plans.isEmpty() && risks.isEmpty()) return
    NarrHeader("NEXT")
    if (plans.isNotEmpty()) NarrRow(Icons.Rounded.RocketLaunch, "Plans to grow", TierC.lightGreen) { plans.forEach { NarrDated(it.text, it.due) } }
    if (risks.isNotEmpty()) {
        NarrSep(plans.isEmpty())
        NarrRow(Icons.Rounded.WarningAmber, "What could go wrong", TierC.lightRed) { risks.forEach { NarrBody(it) } }
    }
}

/** A red exchange filing at the top of Watch: its date and plain text in red, the whole line opening the filing. */
@Composable
private fun NarrRed(ctx: android.content.Context, r: NarrativRed) =
    NarrLink(ctx, (r.date?.let { skDay(it, true) + ": " } ?: "") + r.text, r.url, TierC.lightRed, 14.sp, 20.sp)

/**
 * A line that opens [url] when tapped anywhere on it (owner, 29 Nov 2026): ripple on the whole line, at least 48dp tall,
 * and a small ↗ in the accent colour at its end as the only marker. Without a link it is plain text.
 */
@Composable
private fun NarrLink(ctx: android.content.Context, text: String, url: String?, color: Color, size: TextUnit, lineHeight: TextUnit) {
    val link = url?.takeIf { it.startsWith("http") }
    Box(Modifier.fillMaxWidth().heightIn(min = 48.dp).then(if (link != null) Modifier.clip(rr(6.dp)).clickable { openUrl(ctx, link) } else Modifier),
        contentAlignment = Alignment.CenterStart) {
        Text(buildAnnotatedString {
            append(text)
            if (link != null) withStyle(SpanStyle(color = C.blue, fontWeight = FontWeight.SemiBold)) { append(" ↗") }
        }, color = color, fontSize = size, lineHeight = lineHeight, modifier = Modifier.padding(vertical = 4.dp))
    }
}

/**
 * Price: the valuation tier's name in bold in the valuation level's colour, on a light tint of it (a chip), then the
 * multiple in normal ink: "[Deep value] · P/E 22.8×". Without a tier number the line is plain text.
 */
@Composable
private fun NarrPrice(text: String, tier: Int?) {
    val name = text.substringBefore(" · ")
    val rest = text.substringAfter(" · ", "")
    if (tier == null || rest.isEmpty()) { NarrBody(text); return }
    val col = tierColor(tier)
    Row(verticalAlignment = Alignment.CenterVertically) {
        T(name, 14.sp, col, FontWeight.Bold, Modifier.clip(rr(6.dp)).background(col.copy(alpha = 0.15f)).padding(horizontal = 6.dp, vertical = 1.dp),
            maxLines = 1)
        T(" · $rest", 14.sp, C.white, maxLines = 1)
    }
}

/** Small section header (TODAY / NEXT). */
@Composable
private fun NarrHeader(text: String) =
    T(text, 11.sp, C.dim, FontWeight.Bold, modifier = Modifier.padding(top = S.s, bottom = 2.dp), maxLines = 1)

/** A line with its date in grey: "<text> (by Mar 2027)". */
@Composable
private fun NarrDated(text: String, due: String?) {
    val d = narrDueFor(text, due)
    if (d == null) NarrBody(text)
    else Text(buildAnnotatedString {
        append(text)
        withStyle(SpanStyle(color = C.dim)) { append(" (by $d)") }
    }, color = C.white, fontSize = 14.sp, lineHeight = 20.sp)
}

/** The verbatim quote under a Next line, the whole line opening its source, when it has both. */
@Composable
private fun NarrQuote(ctx: android.content.Context, q: NarrativQuoted) {
    val quote = q.quote?.takeIf { it.isNotBlank() } ?: return
    val src = q.source?.takeIf { it.isNotBlank() } ?: return
    NarrLink(ctx, "“" + (if (quote.length > 140) quote.take(140) + "…" else quote) + "”", src, C.dim, 12.sp, 16.sp)
}

@Composable
private fun NarrRow(icon: ImageVector, heading: String, color: Color, body: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxWidth().padding(vertical = S.s), verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            Icon(icon, null, tint = color, modifier = Modifier.size(14.dp))
            T(heading, 12.sp, color, FontWeight.SemiBold, maxLines = 1)
        }
        body()
    }
}

/** Thin line between rows (none above the first). */
@Composable
private fun NarrSep(first: Boolean) { if (!first) HorizontalDivider(thickness = 1.dp, color = C.line) }

@Composable
private fun NarrBody(text: String) = T(text, 14.sp, C.white, lineHeight = 20.sp)

// ---------------------------------------------------------------- ratios (All ratios sheet)
data class Ratio(val label: String, val key: String, val unit: String = "")

fun keyRatios(d: Detail): List<Pair<Ratio, String>> {
    val lender = d.stock.kind in setOf("bank", "nbfc", "insurance")
    val vk = d.levels["val"]?.let { lv -> lv.mkey ?: METRIC_KEY_OF[lv.metric] }
    val list = if (lender) listOf(Ratio("P/B", "pb", "x"), Ratio("ROE", "roe_pct", "%"), Ratio("ROA", "roa_pct", "%"), Ratio("Gross NPA", "gnpa_pct_advances", "%"),
        Ratio("P/E", "pe", "x"), Ratio("Profit growth (4Q)", "pat_ttm_growth_pct", "%"), Ratio(METRIC_NAMES.getValue("rev_cagr_3y_pct"), "rev_cagr_3y_pct", "%"), Ratio("Market cap", "mcap_cr", " cr"))
    else listOfNotNull(vk?.takeIf { it != "pe" }?.let { Ratio(METRIC_NAMES[it] ?: it, it, "x") }, Ratio("P/E", "pe", "x"), Ratio(METRIC_NAMES.getValue("roce_3y_avg_pct"), "roce_3y_avg_pct", "%"),
        Ratio(METRIC_NAMES.getValue("rev_cagr_3y_pct"), "rev_cagr_3y_pct", "%"), Ratio("EBITDA margin", "ebitda_margin_pct", "%"), Ratio("Net debt / EBITDA", "net_debt_ebitda", "x"),
        Ratio("Cash conversion", "cfo_to_ebitda_pct", "%"), Ratio("Market cap", "mcap_cr", " cr")).take(8)
    return list.map { r ->
        val m = d.m(r.key)
        r to when {
            m == null || m.v == null -> "–"
            m.nm -> "n/m"
            r.key == "mcap_cr" -> "₹${fmt(m.v, 0)} cr"
            r.unit == "%" -> "${skFx(m.v, 1)}%"
            r.unit == "x" -> mult(m.v)
            else -> skFx(m.v, 1)
        }
    }
}

/** fin.hist column for a valuation metric key (funnel.HIST_KEY): mid-cycle EV/EBITDA has its history under ev_ebitda. */
fun histKey(k: String): String = if (k == "ev_midcycle_ebitda") "ev_ebitda" else k
val METRIC_KEY_OF = mapOf("P/B" to "pb", "EV / mid-cycle EBITDA" to "ev_midcycle_ebitda", "EV / EBITDA" to "ev_ebitda", "EV / sales" to "ev_sales", "P/E" to "pe")

// ---------------------------------------------------------------- shared small pieces (used across the app)
@Composable
fun KV(k: String, v: String) = Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
    T(k, 14.sp, C.grey); T(v, 14.sp, weight = FontWeight.SemiBold)
}

val STATUS_LABEL = mapOf("delivered" to "Delivered", "beat" to "Beat", "partly" to "Partly", "missed" to "Missed", "delayed" to "Delayed",
    "pending" to "Pending", "raised" to "Guidance raised", "off_track" to "Off track", "unverified" to "Not verified")
val UPDATE_LABEL = mapOf("actual" to "Actual", "raised" to "Raised", "reaffirmed" to "Reaffirmed", "lowered" to "Lowered", "delayed" to "Delayed")

@Composable
fun Quote(ctx: android.content.Context, q: String, src: String) {
    Row(Modifier.padding(top = 5.dp).clickable { openUrl(ctx, src) }) {
        T("“" + (if (q.length > 140) q.take(140) + "…" else q) + "”  ", 11.sp, C.dim, lineHeight = 15.sp,
            modifier = Modifier.weight(1f, fill = false))
        T("Source", 11.sp, C.blue)
    }
}

fun shortMonth(iso: String): String = runCatching {
    val d = java.time.LocalDate.parse(iso.take(10))
    d.month.getDisplayName(java.time.format.TextStyle.SHORT, java.util.Locale.ENGLISH) + " '" + (d.year % 100).toString().padStart(2, '0')
}.getOrDefault(iso.take(7))
