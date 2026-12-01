package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Test

/** Feedback #383 (Queue screen): price-break and grading items read as their own kind, not "Find catalyst" / "Recheck". */
class QueueKindTest {
    @Test fun groupNamesTheRow() {
        assertEquals("price_break", QItem(symbol = "AMAL.NS", task = "enrich", group = "price_break_other").kind)
        assertEquals("price_break", QItem(symbol = "X.NS", task = "recheck", group = "price_break").kind)
        assertEquals("grade", QItem(symbol = "X.NS", task = "recheck", group = "grade").kind)
        assertEquals("promise_history", QItem(symbol = "X.NS", task = "promise_history", group = "history").kind)
        assertEquals("scan", QItem(symbol = "X.NS").kind)
        assertEquals("Why the price fell", queueTaskName(QItem(task = "enrich", group = "price_break_other").kind))
        assertEquals("Find catalyst", queueTaskName(QItem(task = "enrich").kind))
    }
}
