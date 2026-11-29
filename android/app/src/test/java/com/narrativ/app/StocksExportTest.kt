package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.LocalDate

/** Owner, 29 Nov 2026: the Stocks export carries exactly the rows on screen, in their order, with the values the app shows. */
class StocksExportTest {
    private val docs = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "docs/data") }.first { it.exists() || it.path == "/docs/data" }
    private val names: (Int) -> List<String> = { i -> DEFAULT_TIERS[LEVELS[i]] ?: emptyList() }

    private val satin = P("SATIN.NS", c = "SATIN", x = "NSE", n = "Satin Creditcare Network Limited", i = "Financial Services", bt = "Lender",
        p = 255.72, d1 = 0.21, mc = 2812.4, dc = "Buy", cv = "Medium", vd = "Undervalued quality", pr = 90.9, su = "Breakout", vf = "pass")
    private val tricky = P("ODD.NS", c = "ODD", n = "Odd, \"Quoted\"\nName Ltd", p = 12345.6, d1 = -1.25, mc = 123456.7, dc = "Hold", pr = 40.4)
    private val bare = P("BARE.NS")

    private fun lines(csv: String) = csv.removePrefix(CSV_BOM).split("\r\n").dropLast(1)

    @Test fun csvStartsWithBomAndHeader() {
        val csv = stocksCsv(exportRows(listOf(satin)) { null })
        assertTrue(csv.startsWith(Char(0xFEFF) + "Rank,Symbol,Name,"))
        assertEquals(listOf(0xEF, 0xBB, 0xBF).map { it.toByte() }, csv.toByteArray(Charsets.UTF_8).take(3))  // the UTF-8 BOM Excel looks for
        assertEquals("Rank,Symbol,Name,Industry,Business type,Market cap (₹ cr),Price (₹),Today's move (%),Decision,Narrativ.ai verified,Conviction," +
            "Overall score,Verdict,Setup,Note", lines(csv)[0])
        assertTrue(csv.endsWith("\r\n"))
        assertEquals(STOCKS_CSV_HEADER.size, csvFields(exportRows(listOf(satin)) { null }[0]).size)
    }

    @Test fun csvRowCarriesTheShownValues() {
        val row = lines(stocksCsv(exportRows(listOf(satin)) { "Golden cross today" }))[1]
        assertEquals("1,SATIN,Satin Creditcare Network,Financial Services,Lender,2812,255.72,0.21,Buy,Yes,Medium,91,Undervalued quality,Breaking out,Golden cross today", row)
    }

    @Test fun csvQuotesCommasQuotesAndNewlines() {
        val f = csvFields(exportRows(listOf(tricky)) { "a, b" }[0])
        assertEquals("Odd, \"Quoted\"\nName", f[2])
        assertEquals("12346", f[6])  // ₹12,346 on screen (no decimals above 10,000)
        assertEquals("-1.25", f[7])  // −1.25% on screen (pct2)
        assertEquals("123457", f[5])
        assertEquals("\"Odd, \"\"Quoted\"\"\nName\"", csvCell(f[2]))
        assertEquals("\"a, b\"", csvCell("a, b"))
        assertEquals("plain", csvCell("plain"))
        assertEquals("\"line\rbreak\"", csvCell("line\rbreak"))
        val csv = stocksCsv(exportRows(listOf(tricky)) { "a, b" })
        assertTrue(csv.contains(",\"Odd, \"\"Quoted\"\"\nName\","))
        assertTrue(csv.contains(",\"a, b\"\r\n"))
    }

    @Test fun missingValuesAreEmptyNeverNull() {
        val f = csvFields(exportRows(listOf(bare)) { null }[0])
        assertEquals(listOf("1", "BARE.NS", "", "", "", "", "", "", "", "", "", "0", "", "", ""), f)
        val csv = stocksCsv(exportRows(listOf(bare, satin, tricky)) { null })
        assertFalse(csv.contains("null", ignoreCase = true))
        assertFalse(csv.contains("–"))
    }

    @Test fun removedStockShowsItsTagAndReason() {
        val out = P("GONE.NS", c = "GONE", dc = "Buy", cv = "High", out = Out(2, "Debt too high"))
        val f = csvFields(exportRows(listOf(out)) { "In the entry zone" }[0])
        assertEquals("Removed: Quality", f[8])
        assertEquals("", f[10])  // no conviction on a removed stock (CallTags)
        assertEquals("Debt too high · In the entry zone", f[14])
    }

    @Test fun orderAndRankFollowTheList() {
        val rows = exportRows(listOf(tricky, bare, satin)) { null }
        assertEquals(listOf(1, 2, 3), rows.map { it.rank })
        assertEquals(listOf("ODD", "BARE.NS", "SATIN"), lines(stocksCsv(rows)).drop(1).map { it.split(",")[1] })
    }

    @Test fun csvNumberStripsWhatTheScreenAdds() {
        assertEquals("2084.6", csvNumber(priceStr(2084.6)))
        assertEquals("1234567", csvNumber(fmt(1234567.0, 0)))
        assertEquals("0.45", csvNumber(pct2(0.45)))
        assertEquals("-0.45", csvNumber(pct2(-0.45)))
        assertEquals("", csvNumber(priceStr(null)))
    }

    @Test fun fileNameHasTheDay() {
        assertEquals("narrativ_stocks_2026-11-29.csv", stocksFileName(LocalDate.of(2026, 11, 29), "csv"))
        assertEquals("narrativ_stocks_2026-11-29.pdf", stocksFileName(LocalDate.of(2026, 11, 29), "pdf"))
    }

    @Test fun pdfPagingSplitsRows() {
        val pg = PdfPaging(firstRows = 40, otherRows = 46)
        assertEquals(1, pg.pageCount(0))
        assertEquals(1, pg.pageCount(1))
        assertEquals(1, pg.pageCount(40))
        assertEquals(2, pg.pageCount(41))
        assertEquals(2, pg.pageCount(86))
        assertEquals(3, pg.pageCount(87))
        assertEquals(0 until 40, pg.rowsOn(0, 100))
        assertEquals(40 until 86, pg.rowsOn(1, 100))
        assertEquals(86 until 100, pg.rowsOn(2, 100))
        assertEquals(0 until 5, pg.rowsOn(0, 5))
        // every row lands on exactly one page, in order
        listOf(0, 1, 39, 40, 41, 85, 86, 87, 500, 1234).forEach { n ->
            assertEquals((0 until n).toList(), (0 until pg.pageCount(n)).flatMap { pg.rowsOn(it, n) })
        }
    }

    @Test fun pdfRowsFitThePage() {
        assertEquals(45, PdfPaging.fitting(54f, 782f, 16f))  // (782 - 54) / 16 = 45.5: a part row does not fit
        assertEquals(2, PdfPaging.fitting(0f, 32f, 16f))
        assertEquals(1, PdfPaging.fitting(100f, 90f, 16f))  // never zero
        val m = StocksPdfSize.MARGIN
        val bottom = StocksPdfSize.H - m - StocksPdfSize.FOOTER_H
        val other = PdfPaging.fitting(m + StocksPdfSize.HEAD_H, bottom, StocksPdfSize.ROW_H)
        assertEquals(45, other)
    }

    @Test fun wrapAndFitUseTheGivenWidth() {
        val w: (String) -> Float = { it.length.toFloat() }
        assertEquals(listOf("Show me", "verified", "Buys"), wrapWords("Show me verified Buys", 8f, w))
        assertEquals(listOf("Show me all stocks"), wrapWords("Show me all stocks", 100f, w))
        assertEquals("Satin C…", fitText("Satin Creditcare", 8f, w))
        assertEquals("SATIN", fitText("SATIN", 8f, w))
    }

    @Test fun pdfLinesAboveTheTable() {
        assertEquals("Show me all stocks", sentenceLine(DEFAULT_SENTENCE, emptySet(), names))
        assertEquals("Show me verified Buys with high or medium conviction", sentenceLine(READY_TO_BUY, emptySet(), names))
        assertEquals("1,234 stocks · Data of 27 Nov 2026", pdfCountLine(1234, "2026-11-27"))
        assertEquals("1 stock", pdfCountLine(1, null))
        assertEquals("Sorted by score", exportAlsoLine(DEFAULT_SENTENCE))
        assertEquals("Sorted by change today · Watchlist · Search “tata” · Showing removed stocks",
            exportAlsoLine(Filt(name = "Watchlist", syms = listOf("A.NS"), showRemoved = true, q = " tata ", sort = "Change today")))
        assertFalse((exportAlsoLine(Filt(bq = true, includeGrey = true)) + sentenceLine(READY_TO_BUY, emptySet(), names)).contains("—"))
        assertFalse(STOCKS_CSV_HEADER.joinToString().contains("—"))
    }

    /** The real list the Stocks tab opens on (docs/data/picks.json): same rows and order as the screen, a sane file. */
    @Test fun realDataExport() {
        val pf = File(docs, "picks.json").takeIf { it.exists() }?.let { json.decodeFromString<PicksFile>(it.readText()) } ?: return
        val researched: (P) -> Boolean = { it.vf in setOf("pass", "caution", "fail") }
        val list = DEFAULT_SENTENCE.results(pf.picks, researched)
        val rows = exportRows(list) { stockRowNote(it, DEFAULT_SENTENCE) }
        val csv = stocksCsv(rows)
        val l = lines(csv)
        assertEquals(list.size + 1, l.size)
        assertEquals(list.map { it.c.ifBlank { it.s } }, rows.map { csvFields(it)[1] })
        assertFalse(csv.contains("null"))
        println("CSV preview (data of ${pf.date}, ${list.size} stocks):")
        l.take(4).forEach { println(it) }
    }
}
