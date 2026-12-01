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
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ThumbDown
import androidx.compose.material.icons.rounded.ThumbUp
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
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock

/** The numbers sheet Ask filters and answers figures with (narrativ/asksheet.py, AskMetrics.kt). */
const val ASK_SHEET = "data/ask_sheet.json"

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

/** One turn: the question, the answer, Gemini Nano's plain-words version of a typed stock answer, and how it was read. */
internal data class AskTurn(val q: String, val reply: AskReply? = null, val composed: String? = null, val key: String = "",
                           val viaModel: Boolean = false)

/** The conversation, kept while the app runs (closing the sheet does not forget it). */
object AskSession {
    internal val turns = mutableStateListOf<AskTurnHolder>()
    var memory by mutableStateOf(AskMemory())
    fun clear() { turns.clear(); memory = AskMemory() }
}

/** A question and, once answered, its turn. */
class AskTurnHolder internal constructor(internal val q: String) {
    internal var turn by mutableStateOf<AskTurn?>(null)
}

/** Reads and answers one question: the app's rules first; Gemini Nano reads what they cannot, and writes a typed stock
 *  answer in plain words, kept only when its numbers match the data. */
private val turnLock = kotlinx.coroutines.sync.Mutex()

/** One turn at a time, so each reads the memory the previous one left. */
private suspend fun runTurn(st: AppState, d: AskData, q: String, typed: Boolean): AskTurn = turnLock.withLock { turnNow(st, d, q, typed) }

private suspend fun turnNow(st: AppState, d: AskData, q: String, typed: Boolean): AskTurn {
    val mem = AskSession.memory
    var r = AskEngine.read(q, d, mem)
    var viaModel = false
    val ready = typed && (if (Nano.state == NanoState.CHECKING) Nano.check() else Nano.state) == NanoState.READY
    if (ready && r.kind == Reading.Kind.HELP) {
        val prompt = AskModel.readPrompt(q, d, mem)
        var m = AskModel.fromModel(Nano.ask(prompt), d, mem)
        if (m == null) m = AskModel.fromModel(Nano.ask("$prompt\n(Reply with the JSON object only.)"), d, mem)
        if (m != null) { r = AskEngine.scoped(m.copy(fixes = r.fixes), mem); viaModel = true }
    }
    val texts = r.stocks.associateWith { StockText.of(st.detail(it)) }
    val reply = AskEngine.respond(r, d, mem) { texts[it] }
    var composed: String? = null
    if (ready && r.kind == Reading.Kind.STOCK) {
        val facts = reply.blocks.filterIsInstance<AskBlock.Text>().map { listOfNotNull(it.label, it.text).joinToString(": ") } + reply.facts
        val a = Nano.ask(AskModel.answerPrompt(q, facts))
        if (a != null && !a.contains("NO_ANSWER") && Ask.numbersHold(a, facts)) composed = a
    }
    AskSession.memory = reply.memory
    return AskTurn(q, reply, composed, r.key(), viaModel)
}

/** The Ask sheet: a conversation about the app's data; on a stock page "it" is that stock. */
@OptIn(ExperimentalLayoutApi::class, androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
fun AskSheet(st: AppState) {
    val pf = st.picks ?: return
    val sheet by produceFiles(st.repo.peek<AskSheetFile>(ASK_SHEET), st, ASK_SHEET) { st.repo.cacheFirst<AskSheetFile>(ASK_SHEET) { value = it } }
    val d = remember(pf, sheet) { AskData(pf.picks, pf.tiers.ifEmpty { DEFAULT_TIERS }, AskSheet(sheet)) }
    val dNow = androidx.compose.runtime.rememberUpdatedState(d)
    val stock = (st.current as? Screen.Stock)?.symbol?.let { st.pick(it) }
    // on a stock's page Ask answers about that stock only; elsewhere about anything
    LaunchedEffect(stock?.s) { val m = AskSession.memory; val want = m.copy(focus = stock?.s ?: m.focus, lock = stock?.s); if (want != m) AskSession.memory = want }
    LaunchedEffect(Unit) { Nano.check() }
    var text by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    val list = androidx.compose.foundation.lazy.rememberLazyListState()
    val close = { st.showAsk = false }
    val turns = AskSession.turns

    fun ask(q: String, typed: Boolean) {
        if (q.isBlank()) return
        val h = AskTurnHolder(q.trim())
        turns.add(h)
        scope.launch {
            // a question about figures waits for the numbers sheet (up to 10 s) when it is still loading: the emulator check
            // of 1 Dec 2026 asked as the sheet opened and got "no stock matches" before the file arrived
            if (!dNow.value.sheet.loaded && AskMetrics.read(" " + q.lowercase() + " ").let { it.where.isNotEmpty() || it.sort != null } ||
                !dNow.value.sheet.loaded && AskMetrics.askedOf(" " + q.lowercase() + " ").isNotEmpty())
                kotlinx.coroutines.withTimeoutOrNull(10_000) { androidx.compose.runtime.snapshotFlow { dNow.value.sheet.loaded }.first { it } }
            h.turn = runTurn(st, dNow.value, q.trim(), typed)
        }
    }
    val sugg = if (stock != null) listOf("What does it do?" to "what does ${stock.c} do", "Why ${stock.dc ?: "this rating"}?" to "why is ${stock.c} rated ${(stock.dc ?: "this way").lowercase()}",
        "Is it cheap?" to "is ${stock.c} cheap", "What could go wrong?" to "${stock.c} risks")
    else listOf("Verified Buys" to "verified buys", "Good outlook, weak momentum" to "stocks with good outlook but weak momentum",
        "Cheap Buys" to "cheap buys", "Buys under ₹5,000 cr" to "buys under 5000 cr")
    LaunchedEffect(Unit) { st.askSeed?.let { n -> sugg.getOrNull(n)?.let { st.askSeed = null; ask(it.second, typed = false) } } }
    LaunchedEffect(Unit) { st.askText?.let { q -> st.askText = null; ask(q, typed = true) } }
    LaunchedEffect(turns.size, turns.lastOrNull()?.turn) { if (turns.isNotEmpty()) list.animateScrollToItem(turns.size) }

    androidx.compose.material3.ModalBottomSheet(onDismissRequest = close,
        sheetState = androidx.compose.material3.rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = if (Look.paper) C.bg else C.card,
        dragHandle = { Box(Modifier.padding(top = 10.dp, bottom = 8.dp).size(36.dp, 4.dp).clip(rr(2.dp)).background(C.hi.copy(alpha = 0.25f))) }) {
        Column(Modifier.fillMaxWidth().fillMaxHeight(0.92f).then(if (Look.paper) Modifier.pageBackground() else Modifier).imePadding()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                T("Ask Narrativ.ai", 19.sp, weight = FontWeight.Bold, modifier = Modifier.weight(1f), maxLines = 1)
                T("Reading: " + (stock?.c ?: "Stocks list"), 12.sp, C.dim, maxLines = 1)
                if (turns.isNotEmpty()) T("New chat", 12.sp, C.blue, FontWeight.SemiBold, modifier = Modifier.clip(rr(10.dp))
                    .clickable { AskSession.clear(); stock?.let { AskSession.memory = AskMemory(focus = it.s, lock = it.s) } }.padding(horizontal = 6.dp, vertical = 4.dp))
                Icon(Icons.Rounded.Close, "Close", tint = C.dim, modifier = Modifier.clip(CircleShape).clickable(onClick = close).padding(2.dp).size(22.dp))
            }
            androidx.compose.foundation.lazy.LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = list,
                contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 8.dp)) {
                item {
                    FlowRow(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        sugg.forEach { (l, q) -> AskChip(l, outline = true) { ask(q, typed = false) } }
                    }
                }
                items(turns.size) { i ->
                    val h = turns[i]
                    AskTurnView(st, h.q, h.turn, close) { q -> ask(q, typed = false) }
                }
                item { NanoLine(stock != null) }
            }
            Row(Modifier.padding(horizontal = 16.dp, vertical = 8.dp).navigationBarsPadding().fillMaxWidth().clip(rr(20.dp))
                .border(1.dp, C.line, rr(20.dp)).background(C.card).padding(start = 14.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
                verticalAlignment = Alignment.CenterVertically) {
                val send = { ask(text, typed = true); text = ""; focus.clearFocus() }
                BasicTextField(text, { text = it }, singleLine = true, textStyle = TextStyle(color = C.white, fontSize = 15.sp),
                    cursorBrush = androidx.compose.ui.graphics.SolidColor(C.blue),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send), keyboardActions = KeyboardActions(onSend = { send() }),
                    modifier = Modifier.weight(1f),
                    decorationBox = { inner -> if (text.isEmpty()) T(if (stock != null) "Ask about ${stock.c}…" else "Ask about stocks…", 15.sp, C.dim); inner() })
                Box(Modifier.size(36.dp).clip(CircleShape).clickable { send() }, contentAlignment = Alignment.Center) {
                    Icon(Icons.AutoMirrored.Rounded.Send, "Ask", tint = C.blue, modifier = Modifier.size(20.dp))
                }
            }
        }
    }
}

/** Whether Gemini Nano is helping, with the one-tap download when Android offers it. */
@Composable
private fun NanoLine(onStock: Boolean) {
    val dataOnly = if (onStock) "answers come from the stock's data, read by the app." else "questions are read by the app's own rules."
    when (Nano.state) {
        NanoState.NONE -> T("Gemini Nano is not on this phone: $dataOnly", 12.sp, C.dim, lineHeight = 16.sp, modifier = Modifier.padding(top = 12.dp))
        NanoState.DOWNLOADABLE -> Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            T("Gemini Nano reads unusual wording and writes answers in plain words. Android downloads it once (Wi-Fi is best). Until then $dataOnly",
                12.sp, C.dim, lineHeight = 16.sp, modifier = Modifier.weight(1f))
            T("Download", 13.sp, C.blue, FontWeight.SemiBold, modifier = Modifier.padding(start = 8.dp).clip(rr(14.dp))
                .border(1.dp, C.blue, rr(14.dp)).clickable { Nano.download() }.padding(horizontal = 10.dp, vertical = 5.dp))
        }
        NanoState.DOWNLOADING -> T("Android is downloading Gemini Nano. Until it finishes, $dataOnly", 12.sp, C.dim, lineHeight = 16.sp, modifier = Modifier.padding(top = 12.dp))
        else -> Unit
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
private fun AskTurnView(st: AppState, q: String, t: AskTurn?, close: () -> Unit, ask: (String) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(top = 14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
            T(q, 14.sp, C.bg, modifier = Modifier.clip(rr(14.dp)).background(C.blue).padding(horizontal = 12.dp, vertical = 8.dp))
        }
        if (t?.reply == null) { T("Reading…", 13.sp, C.dim); return@Column }
        val r = t.reply
        var showData by remember(t) { mutableStateOf(t.composed == null) }
        t.composed?.let { T(it, 14.sp, lineHeight = 20.sp) }
        if (t.composed != null) T(if (showData) "Hide the data" else "Show the data", 12.sp, C.blue, FontWeight.SemiBold,
            modifier = Modifier.clip(rr(8.dp)).clickable { showData = !showData }.padding(vertical = 2.dp))
        if (showData) r.blocks.forEach { b -> AskBlockView(st, b, r.memory, close) }
        if (r.choices.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            r.choices.forEach { c -> AskChip(c.label, outline = true) { ask(c.q) } }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            listOfNotNull(r.note, if (t.viaModel) "Read with Gemini Nano." else null, if (t.composed != null) "Written by Gemini Nano from the data; its numbers match it." else null)
                .joinToString(" ").takeIf { it.isNotBlank() }?.let { T(it, 11.sp, C.dim, lineHeight = 15.sp, modifier = Modifier.weight(1f)) }
                ?: Spacer(Modifier.weight(1f))
            var thanked by remember(t) { mutableStateOf(false) }
            Icon(Icons.Rounded.ThumbUp, "Good answer", tint = if (thanked) C.blue else C.dim,
                modifier = Modifier.size(28.dp).clip(CircleShape).clickable { thanked = true }.padding(5.dp))
            Icon(Icons.Rounded.ThumbDown, "Wrong answer: send feedback", tint = C.dim,
                modifier = Modifier.size(28.dp).clip(CircleShape).clickable { close(); st.openFeedback("Ask · \"$q\" · read as ${t.key}") }.padding(5.dp))
        }
    }
}

@Composable
private fun AskBlockView(st: AppState, b: AskBlock, mem: AskMemory, close: () -> Unit) {
    when (b) {
        is AskBlock.Text -> Column {
            b.label?.let { PaperLabel(it.uppercase(), C.dim, 10.sp, modifier = Modifier.padding(bottom = 2.dp)) }
            T(b.text, 14.sp, lineHeight = 20.sp)
        }
        is AskBlock.Stocks -> Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (b.syms.isNotEmpty()) Column(Modifier.fillMaxWidth().clip(rr(6.dp)).border(1.dp, C.line, rr(6.dp))) {
                b.syms.mapNotNull { st.pick(it) }.forEachIndexed { n, p ->
                    Row(Modifier.fillMaxWidth().clickable { close(); st.go(Screen.Stock(p.s)) }.padding(horizontal = 10.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            T(p.c, 14.sp, weight = FontWeight.SemiBold, maxLines = 1)
                            T(listOfNotNull(p.dc, p.mc?.let { "₹${fmt(it, 0)} cr" }, p.vd.ifBlank { null }).joinToString(" · "), 12.sp, C.dim, maxLines = 1)
                        }
                        T("₹" + fmt(p.p, 2), 14.sp)
                    }
                    if (n < b.syms.lastIndex) Box(Modifier.fillMaxWidth().padding(horizontal = 10.dp).height(1.dp).background(C.line))
                }
            }
            if (b.total > b.syms.size) T("…and ${b.total - b.syms.size} more.", 12.sp, C.dim)
            if (b.chips.isNotEmpty()) T("Filters: " + b.chips.joinToString(" · "), 11.sp, C.dim, lineHeight = 15.sp)
            if (b.total > 0) T("Show ${if (b.total == 1) "it" else "these ${b.total}"} in Stocks", 13.sp, C.bg, FontWeight.SemiBold,
                modifier = Modifier.clip(rr(17.dp)).background(C.blue).clickable {
                    close(); st.go(Screen.Screener("syms:Ask Narrativ.ai|" + mem.list.joinToString(",")))
                }.padding(horizontal = 14.dp, vertical = 8.dp))
        }
        is AskBlock.Table -> Column(Modifier.fillMaxWidth()) {
            (listOf(b.head) + b.rows).forEachIndexed { ri, row ->
                Row(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                    row.forEachIndexed { ci, cell ->
                        val win = (ri - 1 to ci) in b.better
                        T(cell, if (ri == 0 || ci == 0) 11.sp else 13.sp, if (ci == 0 || ri == 0) C.dim else if (win) TierC.darkGreen else C.white,
                            if (ri == 0 || win) FontWeight.SemiBold else FontWeight.Normal, modifier = Modifier.weight(if (ci == 0) 0.9f else 1f))
                    }
                }
                Box(Modifier.fillMaxWidth().height(1.dp).background(C.line))
            }
        }
    }
}

/** Settings › Advanced › Ask test: the question set read on this phone, by the app's rules and by Gemini Nano. */
@Composable
fun AskTestScreen(st: AppState) {
    val pf = st.picks
    val sheet by produceFiles(st.repo.peek<AskSheetFile>(ASK_SHEET), st, ASK_SHEET) { st.repo.cacheFirst<AskSheetFile>(ASK_SHEET) { value = it } }
    val d = remember(pf, sheet) { pf?.let { AskData(it.picks, it.tiers.ifEmpty { DEFAULT_TIERS }, AskSheet(sheet)) } }
    var rules by remember { mutableStateOf<List<Pair<AskCases.Case, String>>?>(null) }
    var model by remember { mutableStateOf<List<Triple<AskCases.Case, String, Long>>?>(null) }
    var running by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(d) { d?.let { dd -> rules = AskCases.ALL.map { c -> c to AskEngine.read(c.q, dd, c.memory()).key() } }; Nano.check() }
    AccScreen(st, "Ask test", context = "Ask test") {
        item {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val ok = rules?.count { it.first.want == it.second }
                T("App rules: ${ok ?: "…"} of ${AskCases.ALL.size} read as intended", 15.sp, weight = FontWeight.SemiBold)
                rules?.filter { it.first.want != it.second }?.forEach { (c, got) -> T("\"${c.q}\": read as $got, want ${c.want}", 12.sp, C.dim, lineHeight = 16.sp) }
                T("Gemini Nano: ${Nano.state.name.lowercase()}", 13.sp, C.dim)
                if (Nano.state == NanoState.READY && d != null) T(if (running) "Running…" else "Run the set through Gemini Nano", 13.sp, C.blue, FontWeight.SemiBold,
                    modifier = Modifier.clip(rr(14.dp)).border(1.dp, C.blue, rr(14.dp)).clickable(enabled = !running) {
                        running = true
                        scope.launch {
                            model = AskCases.ALL.map { c ->
                                val mem = c.memory()
                                val t0 = System.currentTimeMillis()
                                val r = AskModel.fromModel(Nano.ask(AskModel.readPrompt(c.q, d, mem)), d, mem)?.let { AskEngine.scoped(it, mem) }
                                Triple(c, r?.key() ?: "no reading", System.currentTimeMillis() - t0)
                            }
                            running = false
                        }
                    }.padding(horizontal = 12.dp, vertical = 6.dp))
                model?.let { m ->
                    T("Gemini Nano: ${m.count { it.first.want == it.second }} of ${m.size} read as intended · ${m.map { it.third }.average().toLong()} ms a question",
                        15.sp, weight = FontWeight.SemiBold)
                    m.filter { it.first.want != it.second }.forEach { (c, got, _) -> T("\"${c.q}\": read as $got, want ${c.want}", 12.sp, C.dim, lineHeight = 16.sp) }
                }
            }
        }
    }
}
