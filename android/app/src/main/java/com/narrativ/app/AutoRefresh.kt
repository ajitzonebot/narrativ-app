package com.narrativ.app

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.ProduceStateScope
import androidx.compose.runtime.State
import androidx.compose.runtime.produceState
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import kotlinx.serialization.Serializable
import java.net.URLDecoder
import java.net.URLEncoder

/**
 * Auto refresh (owner, 30 Nov 2026: "app auto refresh ... I need the latest data all the time"). While the app is on
 * screen it asks the Worker's GET /data/_version once a minute (and at once on every return to the app). The answer is a
 * few KB and usually a body-less 304; it gives a version for every top-level data file and for the files of the stocks
 * open in the app, and the app re-reads only the files whose version moved (AppState.checkData). A Worker without the
 * route (older deploy) or a failing route: the full load at most every [FULL_LOAD_MS], as before.
 */
@Serializable
data class DataVer(
    val v: String = "",
    val sha: String? = null,
    val ct: Long = 0,
    val at: String? = null,
    val ref: String? = null,
    val tip: String? = null,
    val main: String? = null,
    val files: Map<String, String> = emptyMap(),
)

object DataVersions {
    const val PATH = "data/_version"
    const val POLL_MS = 60_000L
    /** Fallback full load when the version route fails (old Worker, no API): at most this often. */
    const val FULL_LOAD_MS = 15 * 60_000L
    /** Stocks of the navigation stack whose files are watched (3 files each; the Worker takes up to 24 extra paths). */
    const val MAX_OPEN_STOCKS = 4

    /** The files of one stock page: fin (Summary and level tabs), chart, history (Promises). */
    fun stockFiles(sym: String): List<String> = Repo.seg(sym).let { s ->
        listOf("data/fin/$s.json", "data/charts/$s.json", "data/stocks/$s.json")
    }

    /** The Worker's name for an app path: the app keeps a symbol URL-encoded (M%26M.NS), the Worker names files as they are. */
    fun key(path: String): String = runCatching { URLDecoder.decode(path, "UTF-8") }.getOrDefault(path)

    /** "?f=..." for the paths beyond the top-level files (the Worker lists every top-level data file by itself). */
    fun query(extra: List<String>): String =
        if (extra.isEmpty()) "" else "?f=" + URLEncoder.encode(extra.joinToString(",") { key(it) }, "UTF-8")

    fun topLevel(path: String): Boolean = path.startsWith("data/") && path.indexOf('/', 5) < 0 && path.endsWith(".json")

    /** A version answer, or null when it is not one (an error page, an old Worker). */
    fun parse(body: String): DataVer? = runCatching { json.decodeFromString(DataVer.serializer(), body) }.getOrNull()?.takeIf { it.v.isNotBlank() }

    /** The version of [path] in [d]: its own, else the combined one (moves whenever anything served may have changed). */
    fun of(d: DataVer, path: String): String = d.files[key(path)] ?: "*${d.v}"

    /** [reload]: paths to read again; [baseline]: versions to record without reading (the copy held is already that one). */
    class Plan(val reload: List<String>, val baseline: Map<String, String>)

    /**
     * Which of [paths] to read again, going from the versions of the copies held ([seen]) to the answer [now].
     * A path whose version moved is read again. A path not seen yet (opened since the last check, or the first check) is
     * only recorded when the answer before ([before], received at [beforeAt]) gave it the same version and the copy held
     * came from the network after that answer ([netAt]); otherwise it is read once (usually a 304), so a change that
     * landed between the read and the check is never missed.
     */
    fun plan(seen: Map<String, String>, now: DataVer, paths: Collection<String>, before: DataVer?, beforeAt: Long, netAt: (String) -> Long): Plan {
        val reload = ArrayList<String>()
        val baseline = HashMap<String, String>()
        for (p in paths.distinct()) {
            val v = of(now, p)
            val held = seen[p]
            when {
                held == v -> Unit
                held == null && before != null && of(before, p) == v && netAt(p) >= beforeAt && beforeAt > 0 -> baseline[p] = v
                else -> reload.add(p)
            }
        }
        return Plan(reload, baseline)
    }
}

/**
 * produceState for a screen that reads data files: [producer] runs again when auto refresh re-read one of [paths]
 * (AppState.gens), so the screen shows the new copy in place while its scroll and tabs stay. The producers assign `value`
 * from the Repo's cache-first callbacks (lint cannot see an assignment in a passed-on lambda: suppressed here only).
 */
@android.annotation.SuppressLint("ProduceStateDoesNotAssignValue")
@Composable
fun <T> produceFiles(initial: T, st: AppState, vararg paths: String, producer: suspend ProduceStateScope<T>.() -> Unit): State<T> =
    produceState(initial, *paths.map { st.gen(it) }.toTypedArray(), producer = producer)

/** Runs while the app is on screen (STARTED): the version check at once on every return to the app, then every minute.
 *  Stops in the background; prices keep their own polls (Ticker 30 s in market hours, Portfolio 60 s). */
@Composable
fun AutoRefresh(st: AppState) {
    val owner = androidx.lifecycle.compose.LocalLifecycleOwner.current
    LaunchedEffect(owner, st) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            var resumed = true
            while (true) {
                if (st.lastLoad > 0 && !st.loading) {
                    st.checkData(resumed)
                    resumed = false
                }
                delay(DataVersions.POLL_MS)
            }
        }
    }
}
