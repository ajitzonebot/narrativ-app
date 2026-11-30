package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Auto refresh (owner, 30 Nov 2026: "I need the latest data all the time"): which files to read again from two version answers. */
class AutoRefreshTest {
    private val b1 = "1".repeat(40)
    private val b2 = "2".repeat(40)
    private fun ver(v: String, vararg files: Pair<String, String>) = DataVer(v = v, files = files.toMap())
    private val mm = "data/fin/${Repo.seg("M&M.NS")}.json"  // the app's own path (M%26M.NS)

    @Test fun onlyTheFilesWhoseVersionMovedAreReadAgain() {
        val now = ver("b", PICKS to b2, "data/research.json" to b1, "data/feed.json" to "@abc")
        val seen = mapOf(PICKS to b1, "data/research.json" to b1, "data/feed.json" to "@abc")
        val plan = DataVersions.plan(seen, now, listOf(PICKS, "data/research.json", "data/feed.json"), null, 0) { 0L }
        assertEquals(listOf(PICKS), plan.reload)
        assertTrue(plan.baseline.isEmpty())
    }

    @Test fun nothingMovedNothingRead() {
        val now = ver("a", PICKS to b1)
        val plan = DataVersions.plan(mapOf(PICKS to b1), now, listOf(PICKS), now, 1_000) { 0L }
        assertTrue(plan.reload.isEmpty())
    }

    @Test fun aFileNotSeenYetIsReadOnceUnlessItsCopyIsNewerThanAnUnchangedVersion() {
        val before = ver("a", PICKS to b1, "data/calls.json" to b1)
        val now = ver("b", PICKS to b1, "data/calls.json" to b2)
        val netAt = mapOf(PICKS to 2_000L, "data/calls.json" to 2_000L)
        val plan = DataVersions.plan(emptyMap(), now, listOf(PICKS, "data/calls.json", "data/memory.json"), before, 1_500) { netAt[it] ?: 0L }
        // picks: same version in both answers and read after the first one: recorded, not read
        assertEquals(mapOf(PICKS to b1), plan.baseline)
        // calls moved between the answers; memory was never read from the network: both read
        assertEquals(listOf("data/calls.json", "data/memory.json"), plan.reload)
        // a copy older than the answer before: read again (a change may have landed in between)
        assertEquals(listOf(PICKS), DataVersions.plan(emptyMap(), now, listOf(PICKS), before, 3_000) { 2_000L }.reload)
        // no answer before (first check): read once
        assertEquals(listOf(PICKS), DataVersions.plan(emptyMap(), now, listOf(PICKS), null, 0) { 9_000L }.reload)
    }

    @Test fun pathsTheWorkerDoesNotListFollowTheCombinedVersion() {
        // an older Worker without per-file versions, or a file R2 does not hold: the combined version decides
        val seen = mapOf("data/holidays.json" to DataVersions.of(ver("a"), "data/holidays.json"))
        assertTrue(DataVersions.plan(seen, ver("a"), seen.keys, null, 0) { 0L }.reload.isEmpty())
        assertEquals(listOf("data/holidays.json"), DataVersions.plan(seen, ver("b"), seen.keys, null, 0) { 0L }.reload)
    }

    @Test fun stockFilesMatchTheWorkersNamesAndTheQueryCarriesThem() {
        val now = ver("a", "data/fin/M&M.NS.json" to b2)
        assertEquals(b2, DataVersions.of(now, mm))
        assertEquals(listOf(mm), DataVersions.plan(mapOf(mm to b1), now, listOf(mm), null, 0) { 0L }.reload)
        assertEquals(listOf("data/fin/M%26M.NS.json", "data/charts/M%26M.NS.json", "data/stocks/M%26M.NS.json"), DataVersions.stockFiles("M&M.NS"))
        assertEquals("", DataVersions.query(emptyList()))
        assertEquals("?f=data%2Ffin%2FM%26M.NS.json%2Cdata%2Fcharts%2FTCS.NS.json", DataVersions.query(listOf(mm, "data/charts/TCS.NS.json")))
    }

    @Test fun topLevelFilesOnly() {
        assertTrue(DataVersions.topLevel("data/picks.json"))
        assertEquals(false, DataVersions.topLevel("data/fin/TCS.NS.json"))
        assertEquals(false, DataVersions.topLevel("app/version.json"))
        assertEquals(false, DataVersions.topLevel("data/lessons.jsonl"))
    }

    @Test fun parsesTheWorkersAnswerAndRefusesOtherBodies() {
        val d = DataVersions.parse("""{"ok":true,"v":"0123456789abcdef","sha":"$b1","ct":1764500000,"at":"2026-11-30T14:31:00Z","ref":"main",
            "tip":"$b2","main":"$b2","files":{"data/picks.json":"$b1","data/theses.json":"@$b2"}}""")!!
        assertEquals("0123456789abcdef", d.v)
        assertEquals(b1, d.files[PICKS])
        assertEquals("@$b2", DataVersions.of(d, "data/theses.json"))
        assertNull(DataVersions.parse("""{"ok":false,"error":"path"}"""))
        assertNull(DataVersions.parse("<html>"))
    }
}
