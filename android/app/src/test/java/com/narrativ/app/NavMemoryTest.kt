package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

/** Screen memory (owner, 30 Nov 2026): each screen in the stack keeps its own saved state under its NavEntry key. */
class NavMemoryTest {
    @Test fun tabsKeepOneKeyAndOpenedScreensAreKeyedByDepth() {
        assertEquals("root|Home", navKey(NavEntry(0, Screen.Home)))
        assertEquals(navKey(NavEntry(0, Screen.Screener())), navKey(NavEntry(0, Screen.Screener())))
        assertNotEquals(navKey(NavEntry(1, Screen.Stock("TCS.NS"))), navKey(NavEntry(3, Screen.Stock("TCS.NS"))))
        assertNotEquals(navKey(NavEntry(1, Screen.Stock("TCS.NS"))), navKey(NavEntry(1, Screen.Stock("INFY.NS"))))
    }

    @Test fun filterSurvivesSaveAndRestore() {
        val f = presetFilt("buy", PicksFile())
        val s = with(FiltSaver) { androidx.compose.runtime.saveable.SaverScope { true }.save(f) }!!
        assertEquals(f, FiltSaver.restore(s))
    }
}
