package com.narrativ.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Ask's figures (AskMetrics.kt): the numbers sheet, figure filters and sorts, figure answers, comparisons and Gemini Nano's
 *  figure fields. Values as on the stocks' pages of 1 Dec 2026 where known (CAPLIPOINT), made up for the others. */
class AskMetricsTest {
    private fun p(c: String, dc: String, mc: Double, i: String = "Pharmaceuticals & Biotechnology", price: Double = 100.0, up: Double? = null) =
        P("$c.NS", c = c, n = "$c Limited", i = i, sec = "Healthcare", dc = dc, t = listOf(1, 2, 1, 1, 3, 1, 3), sc = listOf(100, 80, 100, 100, 60, 100, 60),
            mc = mc, p = price, up = up, pr = mc / 1000)

    private val picks = listOf(p("CAPLIPOINT", "Buy", 15576.0, price = 2049.5, up = 25.0), p("SYRMA", "Buy", 31027.0, "Industrial Manufacturing"),
        p("IOC", "Hold", 201807.0, "Petroleum Products"), p("LOSSCO", "Sell", 500.0), p("NOFIG", "Hold", 900.0))
    private val cols = listOf("pe", "roe", "roce", "de", "pat_cr", "from_lo", "from_hi", "hi52", "ind_pe", "prom", "prom_chg")
    private val sheet = AskSheet(AskSheetFile(1, "2026-12-01", cols, mapOf("roce" to "EBIT (last 4 quarters) ÷ (equity + borrowings + lease liabilities)"), mapOf(
        "CAPLIPOINT.NS" to listOf(22.6, 19.5, 19.1, 0.0, 689.0, 37.1, -31.5, 2990.0, 33.4, 70.57, 0.0),
        "SYRMA.NS" to listOf(67.5, 14.0, 21.0, 0.4, 300.0, 60.0, -5.0, 900.0, 40.0, 46.0, -0.5),
        "IOC.NS" to listOf(4.3, 22.0, 17.8, 0.6, 47242.0, 5.0, -22.7, 185.0, 9.0, 51.5, 0.0),
        "LOSSCO.NS" to listOf(null, -8.0, -3.0, 2.5, -40.0, 2.0, -60.0, 50.0, 30.0, 30.0, 1.2),
    )))
    private val d = AskData(picks, sheet = sheet)

    private fun find(q: String, mem: AskMemory = AskMemory()): AskReply = AskEngine.respond(AskEngine.read(q, d, mem), d, mem) { null }
    private fun syms(a: AskReply) = a.blocks.filterIsInstance<AskBlock.Stocks>().single().syms

    @Test fun figureFiltersKeepOnlyStocksThatHaveAndPassThem() {
        assertEquals(listOf("SYRMA.NS"), syms(find("stocks with roce above 20")))
        assertEquals(listOf("IOC.NS", "CAPLIPOINT.NS"), syms(find("pe below 30")).sortedDescending())
        val a = find("roe above 15")
        val head = (a.blocks.first() as AskBlock.Text).text
        assertTrue(head, head.startsWith("2 stocks match"))
        assertTrue(head, head.contains("ROE is known for 4 of 5 stocks; the others are left out."))  // NOFIG has no row
        assertTrue(a.blocks.filterIsInstance<AskBlock.Stocks>().single().chips.contains("ROE > 15%"))
        assertEquals(listOf("LOSSCO.NS"), syms(find("loss making companies")))
        assertEquals(listOf("LOSSCO.NS"), syms(find("stocks where promoters are buying")))
    }

    @Test fun figureSortsAreOrdersNotCutOffs() {
        assertEquals(listOf("IOC.NS", "CAPLIPOINT.NS", "SYRMA.NS", "LOSSCO.NS"), syms(find("stocks with highest roe")))
        // the lowest P/E leaves out a stock with no P/E (a loss)
        assertEquals(listOf("IOC.NS", "CAPLIPOINT.NS", "SYRMA.NS"), syms(find("lowest pe stocks")))
        assertEquals(listOf("LOSSCO.NS", "IOC.NS", "CAPLIPOINT.NS", "SYRMA.NS"), syms(find("stocks near 52 week low")))
        assertEquals("SYRMA.NS", syms(find("stocks near their 52 week high")).first())
        assertTrue(find("stocks near 52 week low").blocks.filterIsInstance<AskBlock.Stocks>().single().chips.contains("Closest to the 52-week low first"))
    }

    @Test fun figureFiltersCombineWithTheAppsOwnAndNarrowAList() {
        assertEquals(listOf("CAPLIPOINT.NS"), syms(find("buys with pe below 30")))
        val m1 = find("buys").memory
        val r = AskEngine.read("sort by roe", d, m1)
        assertEquals("find+ sort=m:roe:d", r.key())
        assertEquals(listOf("CAPLIPOINT.NS", "SYRMA.NS"), syms(AskEngine.respond(r, d, m1) { null }))
    }

    @Test fun aStocksFiguresAreAnsweredFromTheSheet() {
        val mem = AskMemory(focus = "CAPLIPOINT.NS")
        val a = AskEngine.respond(AskEngine.read("what is its pe", d, mem), d, mem) { null }
        val t = a.blocks.filterIsInstance<AskBlock.Text>().single { it.label == "Figures" }.text
        assertEquals("P/E: 22.6x (industry P/E 33.4x).", t)
        assertTrue(a.facts.contains(t))  // Gemini Nano's plain-words answer must match these numbers
        val n = AskEngine.respond(AskEngine.read("nofig roe", d, AskMemory()), d, AskMemory()) { null }
        assertEquals("ROE: not in the data for NOFIG.", n.blocks.filterIsInstance<AskBlock.Text>().single { it.label == "Figures" }.text)
        assertEquals(listOf("52-week high: ₹2,990 (price -31.5% from it)."), AskMetrics.lines(picks[0], listOf("hi52"), sheet))
        assertEquals(listOf("Promoter holding: 70.57%".replace("70.57", fmt(70.57, 1)) + " (+0% last quarter)."), AskMetrics.lines(picks[0], listOf("prom"), sheet))
    }

    @Test fun compareShowsTheFiguresAskedAndWhichIsBetter() {
        val r = AskEngine.read("compare roe of syrma and caplipoint", d, AskMemory())
        assertEquals("compare SYRMA.NS,CAPLIPOINT.NS m=roe", r.key())
        val a = AskEngine.respond(r, d, AskMemory()) { null }
        val tbl = a.blocks.filterIsInstance<AskBlock.Table>().single()
        val row = tbl.rows.indexOfFirst { it[0] == "ROE" }
        assertEquals(listOf("ROE", "14%", "19.5%"), tbl.rows[row])
        assertTrue(tbl.better.contains(row to 2))
        assertTrue((a.blocks.last() as AskBlock.Text).text.contains("CAPLIPOINT has the better ROE."))
    }

    @Test fun figureMeaningUsesThePagesFormula() {
        val r = AskEngine.read("what is roce", d, AskMemory())
        assertEquals("explain m:roce", r.key())
        val t = (AskEngine.respond(r, d, AskMemory()) { null }.blocks.single() as AskBlock.Text).text
        assertEquals("ROCE: EBIT (last 4 quarters) ÷ (equity + borrowings + lease liabilities). Known for 4 of 5 stocks.", t)
    }

    @Test fun describedFiltersReadBackTheSame() {
        listOf("stocks with roce above 20", "pe below 15 and roe above 18", "buys within 10% of 52 week high", "stocks fallen 30% from highs",
            "highest roe stocks", "lowest pe buys", "stocks near 52 week low", "loss making companies", "6 month return below -20").forEach { q ->
            val spec = AskEngine.read(q, d, AskMemory()).spec
            val again = AskEngine.read(AskEngine.describe(spec), d, AskMemory()).spec
            assertEquals(q, Reading.specKey(spec), Reading.specKey(again))
        }
    }

    @Test fun withoutAFigureChipDropsIt() {
        val a = find("buys with roce above 50")
        assertTrue((a.blocks.first() as AskBlock.Text).text.startsWith("No stock matches"))
        val c = a.choices.single { it.label == "Without ROCE > 50%" }
        assertEquals("find dc=Buy", AskEngine.read(c.q, d, AskMemory()).key())
        // the only filter: no "Without" choice that would read as plain "stocks"
        assertTrue(find("stocks with roce above 50").choices.none { it.label.startsWith("Without") })
    }

    @Test fun nanosFigureFieldsAreCheckedAgainstTheCatalogue() {
        val f = AskModel.fromModel("""{"type":"find","where":[{"metric":"roce","op":">","value":20},{"metric":"made_up","op":">","value":1},
            {"metric":"pe","op":"=","value":3}],"sort_by":"from_lo","order":"low"}""", d, AskMemory())!!
        assertEquals("find sort=m:from_lo:a roce>20", f.key())
        val s = AskModel.fromModel("""{"type":"stock","stocks":["syrma"],"metrics":["roe","nonsense"]}""", d, AskMemory())!!
        assertEquals("stock SYRMA.NS figures m=roe", s.key())
        val c = AskModel.fromModel("""{"type":"compare","stocks":["ioc","syrma"],"metrics":["de"]}""", d, AskMemory())!!
        assertEquals("compare IOC.NS,SYRMA.NS m=de", c.key())
        assertTrue(AskModel.PREFIX.contains("roce (ROCE)"))
    }

    @Test fun readerDetails() {
        val r = AskMetrics.read(" revenue above 1000 cr and market cap under 5000 cr ")
        assertEquals(listOf(Cond("rev_cr", ">", 1000.0), Cond("mcap", "<", 5000.0)), r.where)
        assertFalse(r.rest.contains("revenue"))
        assertEquals("find mc<5000 rev_cr>1000", AskEngine.read("revenue above 1000 cr and market cap under 5000 cr", d, AskMemory()).key())
        assertEquals("find mc<5000 roe>18", AskEngine.read("stocks under 5000 cr with roe above 18", d, AskMemory()).key())
        assertNull(AskMetrics.sortOf("upside"))
        assertEquals("1.5x", AskMetrics.show(AskMetrics.byKey.getValue("de"), 1.5))
        assertEquals("₹2,383 cr", AskMetrics.show(AskMetrics.byKey.getValue("rev_cr"), 2383.1))
        // figure words are app words: never corrected into something else, never read as a stock
        assertEquals("near 52 week low", Typo.fix("near 52 week low", d.vocab).first)
    }
}
