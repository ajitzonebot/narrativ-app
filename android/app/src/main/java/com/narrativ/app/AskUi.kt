package com.narrativ.app

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.mlkit.genai.common.FeatureStatus
import com.google.mlkit.genai.prompt.Generation
import com.google.mlkit.genai.prompt.GenerativeModel
import com.google.mlkit.genai.prompt.TextPart
import com.google.mlkit.genai.prompt.generateContentRequest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/** Gemini Nano on the phone (ML Kit Prompt API, Android AICore): nothing leaves the phone and the app ships no model. */
enum class NanoState { CHECKING, READY, DOWNLOADABLE, DOWNLOADING, NONE }

// SwallowedException: any failure means "no model here", and the sheet says so. RedundantSuspendModifier: detekt 1.23.8
// cannot read the library's Kotlin 2.2 metadata, so it does not see the suspend calls inside.
@Suppress("TooGenericExceptionCaught", "SwallowedException", "RedundantSuspendModifier")
object Nano {
    private var client: GenerativeModel? = null
    private fun model(): GenerativeModel = client ?: Generation.getClient().also { client = it }
    /** Outlives the sheet: a download the owner started goes on when the sheet closes. */
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    var state by mutableStateOf(NanoState.CHECKING)
        private set

    /** Asks Android whether the model is on the phone; never downloads it. */
    suspend fun check(): NanoState {
        if (state == NanoState.DOWNLOADING) return state
        state = try {
            when (model().checkStatus()) {
                FeatureStatus.AVAILABLE -> NanoState.READY
                FeatureStatus.DOWNLOADABLE -> NanoState.DOWNLOADABLE
                FeatureStatus.DOWNLOADING -> NanoState.DOWNLOADING
                else -> NanoState.NONE
            }
        } catch (e: CancellationException) { throw e } catch (e: Exception) { NanoState.NONE }  // no AICore, or it refused
        return state
    }

    /** Starts Android's one-time download of the model; only when the owner taps Download. */
    fun download() {
        if (state == NanoState.DOWNLOADING) return
        state = NanoState.DOWNLOADING
        scope.launch {
            try { model().download().collect { } } catch (e: CancellationException) { throw e } catch (e: Exception) { }
            state = NanoState.CHECKING
            check()
        }
    }

    /** The model's reply to [prompt], or null when it could not answer. */
    suspend fun ask(prompt: String): String? = try {
        model().generateContent(generateContentRequest(TextPart(prompt)) { temperature = 0.1f; maxOutputTokens = 300 })
            .candidates.firstOrNull()?.text?.trim()?.ifBlank { null }
    } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
}

/** One turn of the conversation: the question, then the answer's lines, stocks, filter chips and sources. */
private data class AskTurn(val q: String, val lines: List<String> = emptyList(), val stocks: List<P> = emptyList(), val total: Int = 0,
                           val chips: List<String> = emptyList(), val from: List<String> = emptyList(), val note: String? = null,
                           val pending: Boolean = false, val syms: List<String> = emptyList())

/** The Narrativ mark (the launcher icon's rising line and dot) in [color]. */
@Composable
fun NarrativMark(color: Color, modifier: Modifier = Modifier) = Canvas(modifier) {
    // launcher icon viewport 108, the mark spans 22..86
    fun pt(x: Float, y: Float) = Offset((x - 22f) / 64f * size.width, (y - 23f) / 64f * size.height)
    val path = Path().apply {
        pt(30f, 70f).let { moveTo(it.x, it.y) }
        listOf(47f to 53f, 59f to 62f, 78f to 40f).forEach { (x, y) -> pt(x, y).let { lineTo(it.x, it.y) } }
    }
    drawPath(path, color, style = Stroke(width = size.width * 7f / 64f, cap = StrokeCap.Round, join = StrokeJoin.Round))
    drawCircle(color, radius = size.width * 5f / 64f, center = pt(78f, 40f))
}

/** The Ask button: centred above the dock on every screen; a slow turning gradient in the look's own tones. */
@Composable
fun AskButton(st: AppState, modifier: Modifier = Modifier) {
    val t = rememberInfiniteTransition(label = "ask")
    val turn by t.animateFloat(0f, 360f, infiniteRepeatable(tween(6000, easing = LinearEasing)), label = "turn")
    val glow by t.animateFloat(0.25f, 0.5f, infiniteRepeatable(tween(1500), RepeatMode.Reverse), label = "glow")
    val tones = if (Look.paper) listOf(C.white, Color(0xFF4A3F37), C.dim, Color(0xFF9C8B74), C.dim, Color(0xFF4A3F37), C.white)
    else listOf(C.blue, Color(0xFF3B5B8C), C.chip, Color(0xFF3B5B8C), C.blue)
    val ink = if (Look.paper) C.bg else Color.White
    Box(modifier.size(52.dp).shadow((6 + 6 * glow).dp, CircleShape).clip(CircleShape)
        .clickable { st.showAsk = true }.semantics { contentDescription = "Ask Narrativ.ai" }, contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) { rotate(turn) { drawCircle(Brush.sweepGradient(tones), radius = size.minDimension) } }
        NarrativMark(ink, Modifier.size(26.dp))
    }
}

/** The Ask sheet: on a stock page it answers about that stock, elsewhere it filters the stock list. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AskSheet(st: AppState) {
    val picks = st.picks?.picks.orEmpty()
    val stock = (st.current as? Screen.Stock)?.symbol?.let { st.pick(it) }
    val turns = remember(stock?.s) { mutableStateListOf<AskTurn>() }
    var text by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    LaunchedEffect(Unit) { Nano.check() }
    val close = { st.showAsk = false }
    val sugg = if (stock != null) listOf("Why ${stock.dc ?: "this rating"}?", "What's the weak spot?", "What's next?")
    else listOf("Buys inside their entry zone", "High conviction Buys", "Buys under ₹5,000 cr, smallest first")

    /** [pick]: the suggested question's index (answered from the data at once); null for a typed question. */
    fun answer(q: String, pick: Int? = null) {
        if (q.isBlank()) return
        val i = turns.size
        turns.add(AskTurn(q, pending = true))
        scope.launch {
            // only a typed question waits for the status check (a quick call; it never downloads)
            val ok = pick == null && (if (Nano.state == NanoState.CHECKING) Nano.check() else Nano.state) == NanoState.READY
            val done = if (stock != null) answerStock(q, stock, pick, ok) else answerList(q, picks, ok)
            if (i < turns.size) turns[i] = done
        }
    }
    LaunchedEffect(Unit) { st.askSeed?.let { n -> sugg.getOrNull(n)?.let { st.askSeed = null; answer(it, n) } } }

    BottomSheet(close, "Ask Narrativ.ai", aside = "Reading: " + (stock?.c ?: "Stocks list"), feedback = false) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            sugg.forEachIndexed { n, s -> AskChip(s, outline = true) { answer(s, n) } }
        }
        turns.forEach { t -> AskTurnView(st, t, close) }
        val dataOnly = if (stock != null) "answers come from the stock's data only." else "answers use the app's filters, read from your words."
        when (Nano.state) {
            NanoState.NONE -> T("Typed questions use Gemini Nano on the phone, which this phone does not offer: $dataOnly",
                12.sp, C.dim, lineHeight = 16.sp, modifier = Modifier.padding(top = 10.dp))
            NanoState.DOWNLOADABLE -> Row(Modifier.padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                T("Typed questions use Gemini Nano, which Android downloads once (Wi-Fi is best). Until then $dataOnly",
                    12.sp, C.dim, lineHeight = 16.sp, modifier = Modifier.weight(1f))
                T("Download", 13.sp, C.blue, FontWeight.SemiBold, modifier = Modifier.padding(start = 8.dp).clip(rr(14.dp))
                    .border(1.dp, C.blue, rr(14.dp)).clickable { Nano.download() }.padding(horizontal = 10.dp, vertical = 5.dp))
            }
            NanoState.DOWNLOADING -> T("Android is downloading Gemini Nano. Until it finishes, $dataOnly",
                12.sp, C.dim, lineHeight = 16.sp, modifier = Modifier.padding(top = 10.dp))
            else -> Unit
        }
        Row(Modifier.padding(top = 12.dp).fillMaxWidth().clip(rr(20.dp)).border(1.dp, C.line, rr(20.dp)).background(C.card)
            .padding(start = 14.dp, end = 6.dp, top = 6.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            BasicTextField(text, { text = it }, singleLine = true, textStyle = TextStyle(color = C.white, fontSize = 15.sp),
                cursorBrush = androidx.compose.ui.graphics.SolidColor(C.blue),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                keyboardActions = KeyboardActions(onSend = { answer(text); text = ""; focus.clearFocus() }),
                modifier = Modifier.weight(1f),
                decorationBox = { inner -> if (text.isEmpty()) T(if (stock != null) "Ask about ${stock.c}…" else "Ask about stocks…", 15.sp, C.dim); inner() })
            Box(Modifier.size(36.dp).clip(CircleShape).clickable { answer(text); text = ""; focus.clearFocus() }, contentAlignment = Alignment.Center) {
                Icon(Icons.AutoMirrored.Rounded.Send, "Ask", tint = C.blue, modifier = Modifier.size(20.dp))
            }
        }
    }
}

@Composable
private fun AskChip(label: String, outline: Boolean, onClick: (() -> Unit)? = null) {
    val m = Modifier.clip(rr(14.dp)).then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
    if (outline) T(label, 12.sp, C.blue, FontWeight.SemiBold, modifier = m.border(1.5.dp, C.blue, rr(14.dp)).padding(horizontal = 10.dp, vertical = 5.dp))
    else T(label, 11.sp, C.blue, FontWeight.SemiBold, modifier = m.border(1.dp, C.line, rr(4.dp)).padding(horizontal = 6.dp, vertical = 2.dp))
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AskTurnView(st: AppState, t: AskTurn, close: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(top = 14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
            T(t.q, 14.sp, C.bg, modifier = Modifier.clip(rr(14.dp)).background(C.blue).padding(horizontal = 12.dp, vertical = 8.dp))
        }
        if (t.pending) { T("Reading…", 13.sp, C.dim); return@Column }
        t.lines.forEach { T(it, 14.sp, lineHeight = 20.sp) }
        if (t.stocks.isNotEmpty()) Column(Modifier.fillMaxWidth().clip(rr(6.dp)).border(1.dp, C.line, rr(6.dp))) {
            t.stocks.forEachIndexed { n, p ->
                Row(Modifier.fillMaxWidth().clickable { close(); st.go(Screen.Stock(p.s)) }.padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        T(p.c, 14.sp, weight = FontWeight.SemiBold, maxLines = 1)
                        T(listOfNotNull(p.mc?.let { "₹${fmt(it, 0)} cr" }, p.cv?.let { "conviction $it" }, p.vd.ifBlank { null }).joinToString(" · "),
                            12.sp, C.dim, maxLines = 1)
                    }
                    T("₹" + fmt(p.p, 2), 14.sp)
                }
                if (n < t.stocks.lastIndex) Box(Modifier.fillMaxWidth().padding(horizontal = 10.dp).size(1.dp).background(C.line))
            }
        }
        if (t.total > t.stocks.size) T("…and ${t.total - t.stocks.size} more.", 12.sp, C.dim)
        if (t.chips.isNotEmpty() || t.from.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(5.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            T(if (t.chips.isNotEmpty()) "Filters used:" else "From:", 11.sp, C.dim, modifier = Modifier.padding(top = 2.dp))
            (t.chips + t.from).forEach { AskChip(it, outline = false) }
        }
        if (t.syms.isNotEmpty()) Row {
            T("Show these ${t.total} in Stocks", 13.sp, C.bg, FontWeight.SemiBold, modifier = Modifier.clip(rr(17.dp)).background(C.blue)
                .clickable {
                    close()
                    st.go(Screen.Screener("syms:Ask Narrativ.ai|" + t.syms.joinToString(",")))
                }.padding(horizontal = 14.dp, vertical = 8.dp))
            Spacer(Modifier.width(1.dp))
        }
        t.note?.let { T(it, 12.sp, C.dim, lineHeight = 16.sp) }
    }
}

private const val SHOWN = 8

/** A list question: filters from the words (and Gemini Nano when the words name fewer than two), stocks from the data. */
private suspend fun answerList(q: String, picks: List<P>, nano: Boolean): AskTurn {
    val words = Ask.parse(q, picks)
    val spec = if (nano && words.chips().size < 2) words.merge(Ask.fromModel(Nano.ask(Ask.filterPrompt(q, picks)), picks)) else words
    if (spec.isEmpty() && spec.sort == null) return AskTurn(q, listOf("I could not find a filter in that question. Try a decision, valuation, conviction, setup, sector or market cap, like \"Hold stocks in Healthcare under ₹2,000 cr\"."))
    val all = Ask.apply(spec, picks)
    val head = if (all.isEmpty()) "No stock matches these filters." else "${all.size} of ${picks.size} stocks match" + (if (all.size > SHOWN) ". The first $SHOWN:" else ":")
    return AskTurn(q, listOf(head), all.take(SHOWN), all.size, spec.chips(), syms = all.map { it.s })
}

private val WHY_FROM = listOf("Decision", "Reason", "Entry zone", "Scores", "Dates to watch")

/** A stock question: a suggested one ([pick] 0 why, 1 weak spot, 2 next) from the stock's data; a typed one from Gemini Nano,
 *  kept only when every number in it matches the stock's data. */
private suspend fun answerStock(q: String, p: P, pick: Int?, nano: Boolean): AskTurn = when {
    pick == 0 -> AskTurn(q, Ask.why(p), from = WHY_FROM)
    pick == 1 -> AskTurn(q, Ask.weakSpot(p), from = listOf("Scores"))
    pick == 2 -> AskTurn(q, Ask.next(p), from = listOf("Dates to watch"))
    !nano -> AskTurn(q, Ask.why(p), from = WHY_FROM, note = "Typed questions need Gemini Nano on the phone; this is what ${p.c}'s data says.")
    else -> {
        val r = Nano.ask(Ask.stockPrompt(q, p))
        when {
            r == null || r.contains("NO_ANSWER") -> AskTurn(q, listOf("Narrativ.ai's data does not answer that." +
                (p.up?.let { u -> " The average analyst target is ${fmt(u, 1)}% above today's price" + (p.na?.let { n -> " ($n analysts)." } ?: ".") } ?: "")))
            !Ask.numbersHold(r, Ask.facts(p)) -> AskTurn(q, Ask.why(p), from = WHY_FROM,
                note = "The model's answer had a number, date or percentage that does not match ${p.c}'s data, so it is not shown; this is what the data says.")
            else -> AskTurn(q, listOf(r), from = listOf("${p.c}'s data"), note = "Written by Gemini Nano from ${p.c}'s data; its numbers, dates and percentages match the data.")
        }
    }
}
