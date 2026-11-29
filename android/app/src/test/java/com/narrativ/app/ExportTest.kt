package com.narrativ.app

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Owner, 29 Nov 2026: Export as CSV / JSON from the stock page's share sheet. */
class ExportTest {
    private val docs = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "docs/data") }.first { it.exists() || it.path == "/docs/data" }
    private val p = P("CAPLIPOINT.NS", c = "CAPLIPOINT", x = "NSE", n = "Caplin Point Laboratories Limited", p = 1745.5, d1 = -0.4, dc = "Buy", pr = 88.2)
    private val det = Detail(
        metrics = mapOf("pe" to JsonObject(mapOf("v" to JsonPrimitive(22.8), "f" to JsonPrimitive("Market cap ÷ profit, last 4 quarters"),
            "src" to JsonPrimitive("NSE filings, \"consolidated\""), "url" to JsonPrimitive("https://x.invalid/a"))),
            "mcap_cr" to JsonObject(mapOf("v" to JsonPrimitive(20000000.0), "f" to JsonPrimitive(""), "src" to JsonPrimitive(""))),
            "basis" to JsonPrimitive("consolidated")),
        levels = mapOf("val" to Level(t = 1, name = "Deep value", s = 100, items = listOf(Item("V1", "Cheap vs own history", 2, "P/E 22.8 vs own 21.2–29.9")))),
        decision = Decision("Buy"),
        narrativ = NarrativSheet(what = "Makes medicines,\nsells abroad.", next = NarrativNext(price = "Deep value · P/E 22.8×",
            trust = NarrativQuoted("Too early: 6 promises on record, the first due Mar 2027."))))

    @Test fun csvCellQuoting() {
        assertEquals("plain", csvCell("plain"))
        assertEquals("\"a,b\"", csvCell("a,b"))
        assertEquals("\"say \"\"hi\"\"\"", csvCell("say \"hi\""))
        assertEquals("\"two\nlines\"", csvCell("two\nlines"))
        assertEquals("", csvCell(null))
        assertEquals("20000000", csvNum(20000000.0))
        assertEquals("22.8", csvNum(22.8))
    }

    @Test fun csvHasHeaderRowsAndNoNull() {
        val t = shareCsv("CAPLIPOINT.NS", p, det, "2026-11-27")
        val lines = t.split("\r\n")
        assertEquals(CSV_HEADER, lines[0])
        assertEquals("section,item,value,unit,formula,source,url,date", lines[0])
        assertTrue(t.contains("price,Price,1745.5,₹,,,,2026-11-27"))
        assertTrue(t.contains("decision,Decision,Buy,,,,,2026-11-27"))
        assertTrue(t.contains("metric,P/E,22.8,×,\"Market cap ÷ profit, last 4 quarters\",\"NSE filings, \"\"consolidated\"\"\",https://x.invalid/a,"))
        assertTrue(t.contains("metric,Market cap,20000000,"))
        assertTrue(t.contains("level,val: tier,Deep value,"))
        assertTrue(t.contains("check (val),V1 Cheap vs own history (pass),P/E 22.8 vs own 21.2–29.9,"))
        assertTrue(t.contains("story,Today: What they do,\"Makes medicines,\nsells abroad.\","))
        assertTrue(t.contains("story,Next: Price,Deep value · P/E 22.8×,"))
        assertFalse(Regex("\\bnull\\b").containsMatchIn(t))
        // every record has the header's 8 columns (quoted cells may hold commas and line breaks)
        assertTrue(records(t).all { it.size == 8 })
    }

    @Test fun jsonParsesBackWithSymbol() {
        val t = shareJson("CAPLIPOINT.NS", det, "2026-11-27", "2026-11-29")
        val o = json.parseToJsonElement(t).jsonObject
        assertEquals("CAPLIPOINT.NS", o["symbol"]!!.jsonPrimitive.content)
        assertEquals("2026-11-29", o["exported"]!!.jsonPrimitive.content)
        assertEquals("2026-11-27", o["data_date"]!!.jsonPrimitive.content)
        val back = json.decodeFromString<Detail>(t)
        assertEquals(det.narrativ, back.narrativ)
        assertEquals(22.8, back.v("pe")!!, 1e-9)
        assertTrue(t.lines().size > 10 && t.lines()[1].trimStart().startsWith("\"symbol\""))  // pretty-printed, symbol first
    }

    @Test fun todaysDataExportsCleanly() {
        val f = File(docs, "fin/CAPLIPOINT.NS.json").takeIf { it.exists() } ?: return
        val d = json.decodeFromString<Detail>(f.readText())
        val csv = shareCsv("CAPLIPOINT.NS", p, d, "2026-11-27")
        assertFalse(Regex("\\bnull\\b").containsMatchIn(csv))
        assertTrue(records(csv).all { it.size == 8 })
        assertTrue(csv.contains("quarterly,Revenue,"))
        assertEquals("CAPLIPOINT.NS", json.parseToJsonElement(shareJson("CAPLIPOINT.NS", d, null, "2026-11-29")).jsonObject["symbol"]!!.jsonPrimitive.content)
    }

    /** A small RFC 4180 reader, to check the writer. */
    private fun records(t: String): List<List<String>> {
        val out = mutableListOf<List<String>>()
        var row = mutableListOf<String>()
        val cell = StringBuilder()
        var q = false
        var i = 0
        while (i < t.length) {
            val c = t[i]
            when {
                q && c == '"' && t.getOrNull(i + 1) == '"' -> { cell.append('"'); i++ }
                c == '"' -> q = !q
                !q && c == ',' -> { row.add(cell.toString()); cell.clear() }
                !q && c == '\r' && t.getOrNull(i + 1) == '\n' -> { row.add(cell.toString()); cell.clear(); out.add(row); row = mutableListOf(); i++ }
                else -> cell.append(c)
            }
            i++
        }
        return out
    }
}
