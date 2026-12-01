package com.narrativ.app

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.List
import androidx.compose.material.icons.rounded.*
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Routes. Dock (tab roots): Home, Screener ("Stocks"), Portfolio, Settings. Market is pushed from Home's strip;
 * Settings > Track record and Settings > Advanced > Data (Pipeline) / Research queue (Queue) / Checkpoint calendar
 * (Calendar) / Release notes (Notes). Money is the old name of Market (kept so old links work).
 */
sealed class Screen {
    data object Home : Screen()
    data object Market : Screen()
    data object Advanced : Screen()
    /** Settings › Advanced › Ask test: the Ask question set read on this phone (AskUi.kt). */
    data object AskTest : Screen()
    data object TrackRecord : Screen()
    data object Money : Screen()
    data class Screener(val preset: String? = null) : Screen()
    data object Settings : Screen()
    data object Calendar : Screen()
    data object Dates : Screen()  // Top 10 dates to watch (Paper mock-up)
    /** Today's Knockout Funnel (FunnelScreen.kt), opened from Home's "Today's funnel" box. */
    data object Funnel : Screen()
    data class Stock(val symbol: String) : Screen()
    data object Queue : Screen()
    data class Quadrant(val q: String, val sectors: Boolean) : Screen()
    data object Notes : Screen()
    data object Feedback : Screen()
    data object Sources : Screen()
    data object Pipeline : Screen()
    data object Refresh : Screen()
    data object Alerts : Screen()
    data object Tracking : Screen()
    data object Portfolio : Screen()
    data class Ipo(val name: String) : Screen()
    data object Search : Screen()
}

@kotlinx.serialization.Serializable
data class Sent(val kind: String = "", val text: String = "", val date: String = "", val ref: Int = 0)

/** Stocks whose pages are preloaded after each data update (about 25 KB each; two files per stock). */
const val PRELOAD_STOCKS = 25

const val PICKS = "data/picks.json"
/** The files AppState itself holds (auto refresh always watches them; screens' own files when they hold them). */
val CORE_FILES = listOf(PICKS, "data/research.json", "data/rotation.json", "data/memory.json", "data/feed.json", "data/ipo_today.json")

class AppState(private val ctx: Context, startStack: List<Screen> = listOf(Screen.Home)) {
    val repo = Repo(ctx)
    private val prefs = ctx.getSharedPreferences("narrativ", Context.MODE_PRIVATE)
    var picks by mutableStateOf<PicksFile?>(null)
    var research by mutableStateOf<Map<String, Research>>(emptyMap())
    var memory by mutableStateOf<MemoryFile?>(null)
    var version by mutableStateOf<VersionInfo?>(null)
    var rotation by mutableStateOf<RotationFile?>(null)
    var queue by mutableStateOf<QueueFile?>(null)
    var ipo by mutableStateOf<IpoToday?>(null)
    var ipoAlerts by mutableStateOf(prefs.getBoolean("ipoAlerts", true))
    fun toggleIpoAlerts() {
        ipoAlerts = !ipoAlerts; prefs.edit().putBoolean("ipoAlerts", ipoAlerts).apply()
        if (ipoAlerts) { IpoAlerts.schedule(ctx); askNotif = true } else IpoAlerts.cancel(ctx)
    }
    var askNotif by mutableStateOf(false)  // set when IPO alerts are switched on: App asks for the notification permission
    var toast by mutableStateOf<String?>(null)
    var loading by mutableStateOf(false)
    var updatedAt by mutableStateOf<String?>(null)  // time of the last load that really came from the network (Home shows a short "Updated" line)
    var offline by mutableStateOf(false)  // the last refresh could not reach the server: what is shown is the phone copy
    var error by mutableStateOf<String?>(null)
    var watch by mutableStateOf(prefs.getStringSet("watch", emptySet())!!.toSet())
    var showFeedback by mutableStateOf(false)
    var showAsk by mutableStateOf(false)  // Ask Narrativ.ai sheet (AskUi.kt)
    var askSeed: Int? = null  // CI route: the suggested question the sheet asks when it opens
    var askText: String? = null  // CI route askq: a typed question the sheet asks when it opens
    var feedbackContext by mutableStateOf("Home")
    /** The screen on show (set by its top bar); a sheet's feedback button adds the sheet's title to it (feedback #151). */
    var screenContext = "Home"
    var showUpdate by mutableStateOf(false)
    var requested by mutableStateOf(prefs.getStringSet("requested", emptySet())!!.toSet())
    // decoded on first use (Settings), not while the app starts
    private val sentState by lazy { mutableStateOf(runCatching { json.decodeFromString<List<Sent>>(prefs.getString("sent", "[]")!!) }.getOrDefault(emptyList())) }
    var sent: List<Sent>
        get() = sentState.value
        set(v) { sentState.value = v }
    val stack = mutableStateListOf<Screen>().apply { addAll(startStack.ifEmpty { listOf(Screen.Home) }) }
    private val details = mutableStateMapOf<String, Detail?>()

    val current: Screen get() = stack.last()
    /** Track record's list position and "show all Buys" (feedback #287): a stock opened from Track record replaces it on
     *  screen, so state remembered inside the screen was lost on the way back. Kept here while Track record is in the stack;
     *  a fresh open of Track record starts at the top. */
    var trackList = androidx.compose.foundation.lazy.LazyListState(); private set
    var trackAll by mutableStateOf(false)
    private fun isTrack(s: Screen) = s == Screen.TrackRecord || s == Screen.Tracking
    private fun freshTrack(s: Screen) {
        if (isTrack(s) && stack.none { isTrack(it) }) { trackList = androidx.compose.foundation.lazy.LazyListState(); trackAll = false }
    }
    fun go(s: Screen) { freshTrack(s); stack.add(s) }
    fun tab(s: Screen) { stack.clear(); freshTrack(s); stack.add(s) }
    fun back(): Boolean = if (stack.size > 1) { stack.removeAt(stack.lastIndex); true } else false

    fun toggleWatch(sym: String) {
        watch = if (sym in watch) watch - sym else watch + sym
        prefs.edit().putStringSet("watch", watch).apply()
    }
    /** Symbol -> pick of the current picks.json (first row wins, as the old linear search did), rebuilt only when picks change. */
    @Volatile private var pickIdx: Pair<PicksFile, Map<String, P>>? = null
    fun pick(sym: String): P? {
        val pf = picks ?: return null
        pickIdx?.let { if (it.first === pf) return it.second[sym] }
        val m = HashMap<String, P>(pf.picks.size * 2)
        pf.picks.forEach { m.putIfAbsent(it.s, it) }
        pickIdx = pf to m
        return m[sym]
    }
    /** Look.kt topTen: last result and what it was computed from. */
    @Volatile var topTenMemo: TopTenMemo? = null
    fun levelName(k: String) = picks?.levelNames?.get(k) ?: LEVEL_TITLES[LEVELS.indexOf(k)]

    /** Phone copy (instant, may be a day old); the screen then swaps in [detail]. */
    suspend fun cachedDetail(sym: String): Detail? = details[sym] ?: repo.get<Detail>("data/fin/${Repo.seg(sym)}.json", fresh = false)

    suspend fun detail(sym: String): Detail? {
        if (details.containsKey(sym) && details[sym] != null) return details[sym]
        val path = "data/fin/${Repo.seg(sym)}.json"
        // network first, phone cache only when offline; a copy the network confirmed within a minute (a preload) is used as is
        val d = repo.get<Detail>(path, fresh = !Repo.checkedRecently(path))
        details[sym] = d
        return d
    }

    var lastLoad = 0L

    /** The full load (every file of [load] re-checked) with its toasts; auto refresh's fallback when the version route fails. */
    private suspend fun fullRefresh() {
        val before = picks?.updated; val rb = researchStamp()
        load()
        toastIfNew(before, rb)
    }

    private fun researchStamp() = research.size to research.values.mapNotNull { it.updated }.maxOrNull()

    private fun toastIfNew(before: String?, rb: Pair<Int, String?>) {
        if (before != null && picks?.updated != before) toast = "Updated to data of ${shortDate(picks?.date)} · ${istTime(picks?.updated)}"
        else if (before != null && researchStamp() != rb) toast = "New Narrativ.ai research loaded"
    }

    private fun nowHm(): String =
        java.time.LocalTime.now(java.time.ZoneId.of("Asia/Kolkata")).format(java.time.format.DateTimeFormatter.ofPattern("HH:mm"))

    // ---------------------------------------------------------------- auto refresh (AutoRefresh.kt)
    // Owner, 30 Nov 2026: "app auto refresh ... I need the latest data all the time". One small request a minute while the
    // app is open; only files whose version moved are read again, and the screen, scroll and back stack stay as they are.
    private val checkLock = kotlinx.coroutines.sync.Mutex()
    /** Work that must not hold up the caller (the version asked beside a full load); lives as long as the app's state. */
    private val bg = kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.SupervisorJob() + Dispatchers.Main)
    private var verAns: DataVer? = null   // the last version answer
    private var verTag: String? = null    // its ETag (the Worker answers 304 while nothing changed)
    private var verAt = 0L                // when it was last received or confirmed
    private val seen = HashMap<String, String>()  // path -> version of the copy held (read or confirmed)
    private var unreachable = 0
    private var appVerAt = 0L
    /** Bumped when auto refresh re-read a file a screen shows; screens key their loads on it and show the new copy. */
    val gens = mutableStateMapOf<String, Int>()
    fun gen(path: String): Int = gens[path] ?: 0

    private fun openStockFiles(): List<String> = stack.filterIsInstance<Screen.Stock>().map { it.symbol }.distinct()
        .takeLast(DataVersions.MAX_OPEN_STOCKS).flatMap { DataVersions.stockFiles(it) }

    private enum class Ver { OK, FAILED, OFFLINE }

    /** One ask of data/_version (with the held answer's ETag): the answer is kept in [verAns]. */
    private suspend fun fetchVersion(extra: List<String>): Ver {
        val c = repo.apiCond(DataVersions.PATH + DataVersions.query(extra), verTag.takeIf { verAns != null }) ?: return Ver.OFFLINE
        val d = when (c.code) {
            304 -> verAns
            200 -> c.body?.let { DataVersions.parse(it) }?.also { verTag = c.etag }
            else -> null
        } ?: return Ver.FAILED
        verAns = d
        verAt = System.currentTimeMillis()
        return Ver.OK
    }

    /** At the start of a full load: the answer the files read next are newer than, so the next check does not read them again. */
    private suspend fun primeVersion() {
        if (!checkLock.tryLock()) return
        try { fetchVersion(openStockFiles()) } finally { checkLock.unlock() }
    }

    /**
     * Auto refresh: asks data/_version and reads again only what moved (picks, research, the queue, the open stock's files,
     * other files screens hold). [resumed]: the first check after a return to the app (also re-checks app/version.json when
     * 15 minutes old, as the old return-to-app load did). The route failing: the full load at most every 15 minutes.
     * Unreachable: the phone copy stays, no message (Home's data line says offline after two misses in a row).
     */
    suspend fun checkData(resumed: Boolean = false) {
        if (!checkLock.tryLock()) return
        try {
            val now = System.currentTimeMillis()
            if (resumed && now - appVerAt >= DataVersions.FULL_LOAD_MS) checkAppVersion()
            val extra = openStockFiles()
            val before = verAns; val beforeAt = verAt
            when (fetchVersion(extra)) {
                Ver.OFFLINE -> { if (++unreachable >= 2) offline = true; return }
                Ver.FAILED -> { unreachable = 0; if (now - lastLoad >= DataVersions.FULL_LOAD_MS) fullRefresh(); return }
                Ver.OK -> unreachable = 0
            }
            val d = verAns ?: return
            val paths = CORE_FILES + Repo.heldPaths().filter { DataVersions.topLevel(it) } + extra
            val plan = DataVersions.plan(seen, d, paths, before, beforeAt) { Repo.netAt(it) }
            seen.putAll(plan.baseline)
            var ok = true
            if (plan.reload.isNotEmpty()) {
                val pb = picks?.updated; val rb = researchStamp()
                coroutineScope {
                    plan.reload.forEach { p -> launch { if (reloadOne(p)) seen[p] = DataVersions.of(d, p) else ok = false } }
                }
                toastIfNew(pb, rb)
                if (PICKS in plan.reload) preloadIfNew()
            }
            if (ok) { offline = false; updatedAt = nowHm() }
        } finally { checkLock.unlock() }
    }

    private suspend fun checkAppVersion() {
        appVerAt = System.currentTimeMillis()
        repo.get<VersionInfo>("app/version.json")?.let { v ->
            version = v
            if (v.versionCode > BuildConfig.VERSION_CODE && prefs.getInt("dismissed", 0) < v.versionCode) showUpdate = true
        }
    }

    /** Reads [p] again from the network; true when the network answered (the copy held is then that version). */
    private suspend fun reloadOne(p: String): Boolean = when (p) {
        PICKS -> repo.textSrc(PICKS)?.takeIf { it.second }?.let { (body, _) ->
            repo.decodeOff<PicksFile>(PICKS, body)?.let { if (it.v >= 2 && it !== picks) applyPicks(it) }
            true
        } ?: false
        "data/research.json" -> repo.getSrc<Map<String, Research>>(p)?.takeIf { it.net }?.let { research = it.value; true } ?: false
        "data/rotation.json" -> repo.getSrc<RotationFile>(p)?.takeIf { it.net }?.let { rotation = it.value; true } ?: false
        "data/memory.json" -> repo.getSrc<MemoryFile>(p)?.takeIf { it.net }?.let { memory = it.value; true } ?: false
        "data/ipo_today.json" -> repo.getSrc<IpoToday>(p)?.takeIf { it.net }?.let { ipo = it.value; true } ?: false
        "data/feed.json", "data/queue.json" -> {
            val q = repo.getSrc<QueueFile>("data/feed.json") ?: repo.getSrc<QueueFile>("data/queue.json")
            q?.takeIf { it.net }?.let { queue = it.value; true } ?: false
        }
        else -> {
            val sym = p.substringAfterLast('/').removeSuffix(".json").let { java.net.URLDecoder.decode(it, "UTF-8") }
            if (p.startsWith("data/fin/")) details.remove(sym)
            if (p.startsWith("data/charts/")) staleChart(sym)
            val net = repo.textSrc(p)?.second == true
            if (net) gens[p] = gen(p) + 1
            net
        }
    }

    /** New picks on screen without leaving it: the stack, scroll and tabs stay; stock pages are read again on their next open. */
    private fun applyPicks(pf: PicksFile) { picks = pf; details.clear(); clearChartCache() }

    /** Once per data update: the stock pages most likely opened next, in the background (feedback #107: slow first open).
     *  The stamp of the data the pages were preloaded for is kept across cold starts: unchanged data costs no 50 requests
     *  (cost report 26 Nov 2026). Only the daily run (updated / date) and republish (research_updated) write fin and charts
     *  files, and both rewrite picks.json, so a change in either stamp preloads again. */
    private fun preloadIfNew() {
        val pf = picks ?: return
        val stamp = listOf(pf.updated, pf.date, pf.researchUpdated).joinToString("|")  // same text as before ("null" when missing)
        if (stamp == preloadedFor) return
        preloadedFor = stamp
        prefs.edit().putString("preloadedFor", stamp).apply()
        repo.preload(preloadPaths())
    }

    /** [picksText]: a picks.json request already started (App starts it during the phone-copy pass). */
    suspend fun load(fresh: Boolean = true, picksText: Deferred<Pair<String, Boolean>?>? = null) {
        if (fresh) {
            lastLoad = System.currentTimeMillis(); appVerAt = lastLoad
            // beside the load, not before it (a slow answer must not hold the screen): the files read below are newer than
            // this answer, so the next check need not read them again
            bg.launch { primeVersion() }
        }
        loadFiles(fresh, picksText)
    }

    private suspend fun loadFiles(fresh: Boolean, picksText: Deferred<Pair<String, Boolean>?>?) {
        loading = true; error = null
        val src = if (picksText != null) picksText.await() else repo.textSrc(PICKS, fresh)
        val got = src?.let { (body, net) -> repo.decodeOff<PicksFile>(PICKS, body)?.let { Repo.Loaded(it, net) } }
        if (got != null && got.value.v >= 2) {
            applyPicks(got.value)
            if (fresh) {
                if (got.net) {
                    offline = false
                    updatedAt = nowHm()
                } else {
                    offline = true  // the phone copy, not an update: no "Updated" time
                    lastLoad = System.currentTimeMillis() - 10 * 60_000L  // look again in about 5 minutes
                }
            }
        } else if (picks == null) error = "Could not load data. Check internet."
        else if (fresh) { offline = true; lastLoad = System.currentTimeMillis() - 10 * 60_000L }
        loading = false
        // the rest together, not one after another; an unchanged file is not decoded again (Repo keeps the decoded copy).
        // The phone-copy pass (fresh = false) never touches the network, version.json included.
        coroutineScope {
            launch { repo.get<Map<String, Research>>("data/research.json", fresh)?.let { research = it } }
            launch { repo.get<RotationFile>("data/rotation.json", fresh)?.let { rotation = it } }
            launch { repo.get<MemoryFile>("data/memory.json", fresh)?.let { memory = it } }
            // feedback #273: what the live feed will serve (today's queue less the work done, then the backlog); the daily
            // queue file only until feed.json exists
            launch { (repo.get<QueueFile>("data/feed.json", fresh) ?: repo.get<QueueFile>("data/queue.json", fresh))?.let { queue = it } }
            launch { repo.get<IpoToday>("data/ipo_today.json", fresh)?.let { ipo = it } }
            launch {
                repo.get<VersionInfo>("app/version.json", fresh)?.let { v ->
                    version = v
                    if (v.versionCode > BuildConfig.VERSION_CODE && prefs.getInt("dismissed", 0) < v.versionCode) showUpdate = true
                }
            }
        }
        if (fresh && got?.net == true) preloadIfNew()
    }

    private var preloadedFor: String? = prefs.getString("preloadedFor", null)

    /** Files a stock page reads first (fin = Summary and level tabs, charts) for today's Top 10, then the other verified Buys. */
    fun preloadPaths(): List<String> {
        val pf = picks ?: return emptyList()
        val top = topTen(this)?.stocks.orEmpty().map { it.s }
        val buys = pf.picks.filter { it.out == null && isBuy(it) && it.verified() }.map { it.s }
        return (top + buys).distinct().take(PRELOAD_STOCKS).flatMap { s ->
            listOf("data/fin/${Repo.seg(s)}.json", "data/charts/${Repo.seg(s)}.json")
        }
    }
    fun dismissUpdate() { version?.let { prefs.edit().putInt("dismissed", it.versionCode).apply() }; showUpdate = false }
    fun openFeedback(context: String) { feedbackContext = context; showFeedback = true }

    private fun remember(kind: String, text: String, ref: Int) {
        sent = (listOf(Sent(kind, text, java.time.LocalDate.now().toString(), ref)) + sent).take(50)
        prefs.edit().putString("sent", json.encodeToString(kotlinx.serialization.builtins.ListSerializer(Sent.serializer()), sent)).apply()
    }

    /** In-app feedback and scan requests go to the Narrativ API, which files them as issues in the private repo. */
    suspend fun sendFeedback(type: String, text: String, stock: String?): Result<Int> = repo.post("feedback", buildJsonObject {
        put("text", "[$type] $text"); put("screen", feedbackContext); put("version", "v${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})")
        put("dataDate", picks?.date ?: "-"); stock?.let { put("stock", it) }
    }).onSuccess { remember("Feedback · $type", text, it) }
    suspend fun requestScan(symbol: String, note: String = ""): Result<Int> = repo.post("scan", buildJsonObject {
        put("symbol", symbol); put("note", note); put("screen", feedbackContext); put("version", "v${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})")
        put("dataDate", picks?.date ?: "-")
    }).onSuccess {
        requested = requested + symbol
        prefs.edit().putStringSet("requested", requested).apply()
        remember("Scan request", symbol, it)
    }
}

/** A screen's place in the stack, for its saved state (owner, 30 Nov 2026: "if i comeback, the previous screen should be at
 *  that place only"): a bottom-bar tab keeps one key, so it also keeps its place when you switch tabs; a screen opened on top
 *  is keyed by its depth, so the same stock opened twice in one path keeps two places. */
data class NavEntry(val depth: Int, val screen: Screen)

fun navKey(e: NavEntry): String = (if (e.depth == 0) "root" else "d${e.depth}") + "|" + encodeStack(listOf(e.screen))

/** The navigation stack as text (one screen per line, fields split by a tab) so it can be saved across rotation. */
fun encodeStack(stack: List<Screen>): String = stack.joinToString("\n") { s ->
    when (s) {
        is Screen.Screener -> "Screener\t${s.preset ?: ""}"
        is Screen.Stock -> "Stock\t${s.symbol}"
        is Screen.Quadrant -> "Quadrant\t${s.q}\t${s.sectors}"
        is Screen.Ipo -> "Ipo\t${s.name}"
        else -> s::class.simpleName ?: "Home"
    }
}

fun decodeStack(text: String): List<Screen> = text.lines().filter { it.isNotBlank() }.mapNotNull { l ->
    val f = l.split('\t')
    when (f[0]) {
        "Home" -> Screen.Home; "Money" -> Screen.Money; "Settings" -> Screen.Settings; "Calendar" -> Screen.Calendar
        "Queue" -> Screen.Queue; "Notes" -> Screen.Notes; "Feedback" -> Screen.Feedback; "Sources" -> Screen.Sources
        "Pipeline" -> Screen.Pipeline; "Refresh" -> Screen.Refresh; "Alerts" -> Screen.Alerts; "Tracking" -> Screen.Tracking
        "Portfolio" -> Screen.Portfolio; "Search" -> Screen.Search; "Market" -> Screen.Market; "Advanced" -> Screen.Advanced; "AskTest" -> Screen.AskTest; "TrackRecord" -> Screen.TrackRecord; "Dates" -> Screen.Dates
        "Funnel" -> Screen.Funnel
        "Screener" -> Screen.Screener(f.getOrNull(1)?.ifBlank { null })
        "Stock" -> f.getOrNull(1)?.takeIf { it.isNotBlank() }?.let { Screen.Stock(it) }
        "Quadrant" -> Screen.Quadrant(f.getOrNull(1) ?: "Leading", f.getOrNull(2) == "true")
        "Ipo" -> f.getOrNull(1)?.let { Screen.Ipo(it) }
        else -> null
    }
}

fun openUrl(ctx: Context, url: String) {
    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        KeyGate.init(this)
        Look.load(this)
        val start = intent?.getStringExtra("route")
        val ci = intent?.getBooleanExtra("ci", false) ?: false
        if (ci) intent?.getStringExtra("look")?.let { Look.set(this, it == "paper") }  // CI screenshots of each look
        setContent {
            // status-bar icons: dark on the Paper look, light on Classic (follows the switch at once)
            androidx.compose.runtime.LaunchedEffect(Look.paper) {
                val t = android.graphics.Color.TRANSPARENT
                val bar = if (Look.paper) androidx.activity.SystemBarStyle.light(t, t) else androidx.activity.SystemBarStyle.dark(t)
                enableEdgeToEdge(statusBarStyle = bar, navigationBarStyle = bar)
            }
            NarrativTheme { App(start, ci) }
        }
    }
}

@Composable
fun App(startRoute: String? = null, ci: Boolean = false) {
    val ctx = LocalContext.current
    // the navigation stack survives rotation (saved as text); everything else reloads from the phone cache
    var savedStack by rememberSaveable { mutableStateOf("") }
    var routeDone by rememberSaveable { mutableStateOf(false) }
    // the app context, not the Activity: AppRef keeps this state, and an Activity held there leaks after rotation (lint StaticFieldLeak)
    val st = remember { AppState(ctx.applicationContext, decodeStack(savedStack)) }
    AppRef.st = st
    LaunchedEffect(st) { snapshotFlow { encodeStack(st.stack) }.collect { savedStack = it } }
    val scope = rememberCoroutineScope()
    val notifPerm = androidx.activity.compose.rememberLauncherForActivityResult(androidx.activity.result.contract.ActivityResultContracts.RequestPermission()) { }
    fun askNotifPerm() {
        if (android.os.Build.VERSION.SDK_INT >= 33 && androidx.core.content.ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.POST_NOTIFICATIONS)
            != android.content.pm.PackageManager.PERMISSION_GRANTED) notifPerm.launch(android.Manifest.permission.POST_NOTIFICATIONS)
    }
    LaunchedEffect(st.askNotif) { if (st.askNotif) { st.askNotif = false; askNotifPerm() } }
    // auto refresh (no Refresh tap needed): the data version at once whenever the app returns to the screen, then every
    // minute while it stays there; only what changed is read again (AutoRefresh.kt)
    AutoRefresh(st)
    LaunchedEffect(Unit) {
        val picksNet = async { st.repo.textSrc("data/picks.json") }  // the network check runs while the phone copy is shown
        if (st.ipoAlerts && !ci) {
            IpoAlerts.schedule(ctx)
            askNotifPerm()
        }
        withContext(Dispatchers.IO) { Portfolio.load(ctx) }  // moves holdings saved by an older version into their own (not backed up) preferences file
        if (!ci) Portfolio.schedule(ctx)  // one point a day for Settings › Portfolio (no-op without holdings)
        st.load(fresh = false)
        st.load(fresh = true, picksText = picksNet)
        if (ci && startRoute != "update") st.showUpdate = false
        if (routeDone) return@LaunchedEffect  // after a rotation the saved stack already holds the opened screen
        routeDone = true
        when (startRoute) {  // CI screenshot routes (android/ci/shots.sh) and deep links
            "money", "market" -> { st.tab(Screen.Home); st.go(Screen.Market) }
            "screener", "stocks" -> st.tab(Screen.Screener())
            "portfolio" -> st.tab(Screen.Portfolio)
            "settings" -> st.tab(Screen.Settings)
            "track" -> { st.tab(Screen.Settings); st.go(Screen.TrackRecord) }
            "advanced" -> { st.tab(Screen.Settings); st.go(Screen.Advanced) }
            "data" -> { st.tab(Screen.Settings); st.go(Screen.Advanced); st.go(Screen.Pipeline) }
            "release" -> { st.tab(Screen.Settings); st.go(Screen.Advanced); st.go(Screen.Notes) }
            "calendar" -> { st.tab(Screen.Settings); st.go(Screen.Advanced); st.go(Screen.Calendar) }
            "dates" -> st.go(Screen.Dates)
            "funnel" -> st.go(Screen.Funnel)
            "queue" -> { st.tab(Screen.Settings); st.go(Screen.Advanced); st.go(Screen.Queue) }
            "asktest" -> { st.tab(Screen.Settings); st.go(Screen.Advanced); st.go(Screen.AskTest) }
            "quadrant" -> { st.tab(Screen.Home); st.go(Screen.Market); st.go(Screen.Quadrant("Leading", false)) }
        }
        when {
            startRoute == "search" -> { st.tab(Screen.Home); st.go(Screen.Search) }
            startRoute == "update" -> st.showUpdate = st.version != null
            startRoute == "feedback" -> st.openFeedback("Home")
            startRoute?.startsWith("stock:") == true -> st.go(Screen.Stock(startRoute.removePrefix("stock:")))
            startRoute?.startsWith("tab:") == true -> st.go(Screen.Stock(startRoute.removePrefix("tab:").substringBefore("@")))
            startRoute?.startsWith("why:") == true -> startRoute.removePrefix("why:").let { s -> AppRef.openWhy = s; st.go(Screen.Stock(s)) }
            // Ask Narrativ.ai (CI shots): a typed question, "askq:@stocks_with_roce_above_20" on Stocks or
            // "askq:CAPLIPOINT.NS@what_is_its_pe" on a stock ("_" for spaces: adb splits the route at spaces)
            startRoute?.startsWith("askq:") == true -> {
                val arg = startRoute.removePrefix("askq:")
                if (arg.substringBefore("@").isBlank()) st.tab(Screen.Screener()) else st.go(Screen.Stock(arg.substringBefore("@")))
                st.askText = arg.substringAfter("@", "").replace('_', ' ').ifBlank { null }; st.showAsk = true
            }
            // Ask Narrativ.ai (CI shots): the sheet open on Stocks, or on a stock, with its suggested question n asked
            startRoute != null && Regex("""ask([:@].*)?""").matches(startRoute) -> {  // not "asktest", the test screen
                val arg = startRoute.removePrefix("ask").removePrefix(":")
                if (arg.substringBefore("@").isBlank()) st.tab(Screen.Screener()) else st.go(Screen.Stock(arg.substringBefore("@")))
                st.askSeed = arg.substringAfter("@", "").toIntOrNull(); st.showAsk = true
            }
        }
    }
    BackHandler(enabled = st.stack.size > 1) { st.back() }
    // scroll position, open tab and filters of every screen in the stack survive a visit to another screen: each screen's
    // rememberSaveable state (lists, pagers, scroll) lives in this holder under its NavEntry key; a screen closed with
    // Back or left by a tab switch loses it, so opening it again starts fresh. Tabs keep theirs.
    val saveHolder = androidx.compose.runtime.saveable.rememberSaveableStateHolder()
    val savedKeys = remember { mutableSetOf<String>() }
    LaunchedEffect(st) {
        snapshotFlow { st.stack.mapIndexed { i, s -> navKey(NavEntry(i, s)) }.toSet() }.collect { live ->
            savedKeys.filter { !it.startsWith("root|") && it !in live }.forEach { saveHolder.removeState(it); savedKeys.remove(it) }
            savedKeys.addAll(live)
        }
    }

    if (KeyGate.showing && !ci) {
        KeyScreen(onDone = { scope.launch { st.load() } })
        return
    }
    // feedback #125: on a bottom-bar tab (nothing opened on top), a horizontal swipe moves to the next / previous tab;
    // rows and pagers that scroll sideways take the swipe first
    val roots = listOf<Screen>(Screen.Home, Screen.Screener(), Screen.Portfolio, Screen.Settings)
    fun rootIndex(s: Screen) = when (s) { is Screen.Screener -> 1; Screen.Portfolio -> 2; Screen.Settings -> 3; else -> 0 }
    // owner, 28 Nov 2026: the tab content follows the finger like a card, slides out and the next tab slides in (Swipe.kt)
    val tabSwipe = rememberCardSwipe()
    val tabAt = rootIndex(st.stack.first())
    val swipeTabs = Modifier.swipeGesture(tabSwipe, canPrev = tabAt > 0, canNext = tabAt < roots.lastIndex,
        onPrev = { val i = rootIndex(st.stack.first()); if (st.stack.size == 1 && i > 0) st.tab(roots[i - 1]) },
        onNext = { val i = rootIndex(st.stack.first()); if (st.stack.size == 1 && i < roots.lastIndex) st.tab(roots[i + 1]) },
        threshold = 160f, enabled = st.stack.size == 1)
    // owner, 28 Nov 2026: a stock page opens with a slide up and fade in; back reverses it. nav = last stack size, last move (1 push, -1 pop)
    val nav = remember { intArrayOf(st.stack.size, 1) }
    if (st.stack.size != nav[0]) { nav[1] = if (st.stack.size > nav[0]) 1 else -1; nav[0] = st.stack.size }
    Box(Modifier.fillMaxSize().background(C.bg).then(swipeTabs)) {
        if (st.picks == null) {
            Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
                if (st.error != null) {
                    T(st.error!!, 15.sp, C.grey)
                    Spacer(Modifier.height(14.dp))
                    PrimaryButton("Retry") { scope.launch { st.load() } }
                }
            }
            if (st.error == null) HomeSkeleton()  // placeholders in the shape of Home instead of a spinner (#19)
        } else {
            val page: @Composable (Screen) -> Unit = { s ->
            Box(Modifier.fillMaxSize().background(C.bg)) {
            when (s) {
                Screen.Home -> HomeScreen(st)
                Screen.Money, Screen.Market -> MoneyScreen(st)
                Screen.Advanced -> AdvancedScreen(st)
                Screen.AskTest -> AskTestScreen(st)
                Screen.TrackRecord -> TrackRecordScreen(st)
                is Screen.Screener -> ScreenerScreen(st, s.preset)
                Screen.Settings -> SettingsScreen(st)
                Screen.Calendar -> UpcomingScreen(st)
                Screen.Dates -> DatesScreen(st)
                Screen.Funnel -> FunnelScreen(st)
                is Screen.Stock -> StockScreen(st, s.symbol, startTab(startRoute, s.symbol))
                Screen.Queue -> ResearchQueueScreen(st)
                is Screen.Quadrant -> QuadrantListScreen(st, s.q, s.sectors)
                Screen.Notes -> ReleaseNotesScreen(st)
                Screen.Feedback -> FeedbackScreen(st)
                Screen.Sources -> DataPipelineScreen(st)
                Screen.Pipeline -> DataPipelineScreen(st)
                Screen.Refresh -> DataPipelineScreen(st)
                Screen.Alerts -> DataPipelineScreen(st)
                Screen.Tracking -> TrackRecordScreen(st)
                Screen.Portfolio -> PortfolioScreen(st)
                is Screen.Ipo -> IpoDetailScreen(st, s.name)
                Screen.Search -> SearchScreen(st)
            }
            }
            }
            // the neighbouring tab while a swipe is under way (SwipePages): drawn only, so it must not take over the feedback
            // context of the screen that is showing
            val peek: @Composable (Screen) -> Unit = { s -> Peek(st) { page(s) } }  // drawn only: no saved state (its key may be live)
            val tabsOn = st.stack.size == 1
            val prevTab: (@Composable () -> Unit)? = roots.getOrNull(tabAt - 1)?.takeIf { tabsOn }?.let { r -> @Composable { peek(r) } }
            val nextTab: (@Composable () -> Unit)? = roots.getOrNull(tabAt + 1)?.takeIf { tabsOn }?.let { r -> @Composable { peek(r) } }
            SwipePages(tabSwipe, Modifier.fillMaxSize(), prev = prevTab, next = nextTab) {
            AnimatedContent(NavEntry(st.stack.lastIndex, st.current), Modifier.fillMaxSize(), transitionSpec = {
                if (targetState.screen is Screen.Stock && nav[1] > 0)
                    (slideInVertically(tween(280, easing = FastOutSlowInEasing)) { it / 6 } + fadeIn(tween(240, easing = FastOutSlowInEasing))) togetherWith
                        fadeOut(tween(280), targetAlpha = 0.85f)
                else if (initialState.screen is Screen.Stock && nav[1] < 0)
                    (EnterTransition.None togetherWith (slideOutVertically(tween(250, easing = FastOutSlowInEasing)) { it / 6 } +
                        fadeOut(tween(220, easing = FastOutSlowInEasing)))).apply { targetContentZIndex = -1f }
                else EnterTransition.None togetherWith ExitTransition.None
            }, label = "screen") { e -> saveHolder.SaveableStateProvider(navKey(e)) { page(e.screen) } }
            }
        }
        if (st.picks != null) {
            if (Look.paper) Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth()) {
                DoubleRule(Modifier.background(C.bg).padding(top = 1.dp), thickFirst = false)
                BottomBar(st, Modifier)
            } else BottomBar(st, Modifier.align(Alignment.BottomCenter))
        }
        if (st.picks != null) {
            // Ask Narrativ.ai (owner, 1 Dec 2026): centred 16 dp above the dock on every screen; it does not scroll with the page
            AskButton(st, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = if (Look.paper) 80.dp else 94.dp))
        }
        if (st.showAsk) AskSheet(st)
        if (st.showUpdate) UpdateDialog(st)
        if (st.showFeedback) FeedbackSheet(st)
        st.toast?.let { msg ->
            LaunchedEffect(msg) { delay(3500); st.toast = null }
            Box(Modifier.align(Alignment.BottomCenter).padding(bottom = 96.dp, start = 24.dp, end = 24.dp).navigationBarsPadding()
                .clip(rr(16.dp)).background(C.chip).border(1.dp, C.line, rr(16.dp))
                .padding(horizontal = 16.dp, vertical = 12.dp)) { T(msg, 14.sp) }
        }
    }
}

/** Dock: Home / Stocks / Portfolio / Settings, icon and label; the tab whose stack is showing is blue. */
@Composable
fun BottomBar(st: AppState, modifier: Modifier) {
    val root = st.stack.first()
    val items = listOf(
        Triple(Icons.Rounded.Home, "Home", Screen.Home as Screen),
        Triple(Icons.AutoMirrored.Rounded.List, "Stocks", Screen.Screener()),
        Triple(Icons.Rounded.AccountBalanceWallet, "Portfolio", Screen.Portfolio),
        Triple(Icons.Rounded.Settings, "Settings", Screen.Settings),
    )
    fun active(s: Screen) = when (s) { is Screen.Screener -> root is Screen.Screener; else -> root == s }
    val paper = Look.paper
    Row(
        if (paper) modifier.fillMaxWidth().background(C.bg).padding(top = 0.dp).navigationBarsPadding().height(60.dp)  // Paper: flat bar under a double rule
        else modifier.navigationBarsPadding().padding(start = 12.dp, end = 12.dp, bottom = 14.dp).fillMaxWidth().height(64.dp)
            .clip(rr(22.dp)).background(C.dock).border(1.dp, C.line, rr(22.dp)),
        horizontalArrangement = Arrangement.SpaceAround, verticalAlignment = Alignment.CenterVertically,
    ) {
        items.forEach { (icon, label, screen) ->
            val on = active(screen)
            Column(
                Modifier.width(72.dp).clip(rr(16.dp)).clickable { st.tab(screen) }.padding(vertical = 6.dp),
                horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                Icon(icon, label, tint = if (on) C.blue else C.dim, modifier = Modifier.size(22.dp))
                if (Look.paper) androidx.compose.material3.Text(label.uppercase(), fontSize = 10.sp, color = if (on) C.blue else C.dim,
                    fontFamily = PaperFonts.label, fontWeight = if (on) FontWeight.Bold else FontWeight.Medium, letterSpacing = 0.8.sp, maxLines = 1)
                else T(label, 11.sp, if (on) C.blue else C.dim, maxLines = 1)
            }
        }
    }
}

/** Screen header with the feedback button top-right. */
@Composable
fun Header(st: AppState, title: String, subtitle: String? = null, context: String, back: Boolean = false,
           subtitleLines: Int = 1, actions: @Composable RowScope.() -> Unit = {}) {
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 16.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (back) { CircleBtn(Icons.Rounded.ArrowBack) { st.back() }; Spacer(Modifier.width(10.dp)) }
        Column(Modifier.weight(1f)) {
            T(title, if (back) 18.sp else 26.sp, weight = FontWeight.Bold, maxLines = 1)
            if (subtitle != null) T(subtitle, 13.sp, C.grey, maxLines = subtitleLines, lineHeight = 17.sp)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            actions()
            CircleBtn(Icons.Rounded.Feedback, accent = true) { st.openFeedback(context) }
        }
    }
}

/** CI screenshots: route "tab:SYMBOL@3" opens the stock screen on tab 3. */
fun startTab(route: String?, sym: String): Int =
    if (route?.startsWith("tab:$sym@") == true) route.substringAfter("@").toIntOrNull() ?: 0 else 0

/** The running app's state for places that are not handed it (bottom sheets' feedback button). */
object AppRef { var st: AppState? = null
    /** CI screenshots: route "why:SYMBOL" opens that stock's Why sheet once. */
    var openWhy: String? = null }
