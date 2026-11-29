package com.narrativ.app

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.pdf.PdfDocument
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.TableChart
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.res.ResourcesCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.math.round

/*
 * Owner, 29 Nov 2026: the share icon on the Stocks tab exports the list on screen (the sentence's stocks, in their order) as a
 * CSV or a PDF table. Every value comes from the row model P through the same formatters the rows and the stock page use;
 * nothing is computed here that the app does not show.
 */

/** One exported stock: its place in the list (1 = first row), the stock, and the note its row shows (cross / entry zone). */
class ExportRow(val rank: Int, val p: P, val note: String?)

/** The list on screen as export rows, in on-screen order. [note] is the row's note (ScreenerScreen's stockRowNote). */
fun exportRows(list: List<P>, note: (P) -> String?): List<ExportRow> = list.mapIndexed { k, p -> ExportRow(k + 1, p, note(p)) }

// ---------------------------------------------------------------- what a row shows, as text
/** The code on the row ("SATIN"); the full symbol when a stock has no code. */
private fun rowCode(p: P): String = p.c.ifBlank { p.s }

/** The row's tag: "Removed: Stability" for a removed stock, else the decision (empty when not rated). */
fun exportDecision(p: P): String = p.out?.let { "Removed: ${LEVEL_SHORT.getOrElse(it.l - 1) { "" }}" } ?: p.dc.orEmpty()

/** Conviction as CallTags shows it: Buys only, never on a removed stock. */
fun exportConviction(p: P): String = if (p.out == null && isBuy(p)) p.cv.orEmpty() else ""

/** Setup word as the rows say it (setupName); empty when the stock has no setup data. */
private fun exportSetup(p: P): String = p.su?.takeIf { it.isNotBlank() }?.let { setupName(it, p.tb == 1) }.orEmpty()

/** Overall score as the Summary ring shows it (0 to 100, rounded). */
private fun exportScore(p: P): String = round(p.pr).toInt().toString()

/** The removal reason a removed row shows, then the row's note. */
private fun exportNote(r: ExportRow): String = listOfNotNull(r.p.out?.w?.takeIf { it.isNotBlank() }, r.note?.takeIf { it.isNotBlank() }).joinToString(" · ")

// ---------------------------------------------------------------- CSV
/** Byte order mark, so Excel reads the file as UTF-8 and shows ₹ correctly. */
val CSV_BOM: String = Char(0xFEFF).toString()

val STOCKS_CSV_HEADER = listOf("Rank", "Symbol", "Name", "Industry", "Business type", "Market cap (₹ cr)", "Price (₹)", "Today's move (%)",
    "Decision", "Narrativ.ai verified", "Conviction", "Overall score", "Verdict", "Setup", "Note")

/** A number as the app shows it, without the ₹, the % sign and the thousands commas, and with a plain minus, so a
 *  spreadsheet reads it as a number: "₹2,084.6" -> "2084.6", "−1.25%" -> "-1.25". Empty for "–" (no value). */
fun csvNumber(shown: String): String =
    shown.replace("₹", "").replace(",", "").replace("%", "").replace("+", "").replace("−", "-").trim().takeIf { it != "–" }.orEmpty()

/** The cells of one row, in [STOCKS_CSV_HEADER]'s order. */
fun csvFields(r: ExportRow): List<String> {
    val p = r.p
    return listOf(
        r.rank.toString(), rowCode(p), companyName(p.n), p.i.orEmpty(), p.bt.orEmpty(),
        p.mc?.let { csvNumber(fmt(it, 0)) }.orEmpty(), p.p?.let { csvNumber(priceStr(it)) }.orEmpty(), p.d1?.let { csvNumber(pct2(it)) }.orEmpty(),
        exportDecision(p), if (p.verified()) "Yes" else "", exportConviction(p), exportScore(p), p.vd, exportSetup(p), exportNote(r),
    )
}

/** The whole file: BOM, header line, one line per stock in list order; CRLF line ends (what Excel expects). */
fun stocksCsv(rows: List<ExportRow>): String =
    CSV_BOM + (listOf(STOCKS_CSV_HEADER) + rows.map { csvFields(it) }).joinToString("\r\n", postfix = "\r\n") { line -> line.joinToString(",") { csvCell(it) } }

/** "narrativ_stocks_2026-11-29.csv" (the day of the export). */
fun stocksFileName(day: java.time.LocalDate, ext: String): String = "narrativ_stocks_$day.$ext"

// ---------------------------------------------------------------- PDF: the page plan (pure, unit tested)
/**
 * How the PDF table splits over pages: the first page holds the title block, so it fits [firstRows]; every later page
 * fits [otherRows]. Each page repeats the table's header row.
 */
class PdfPaging(val firstRows: Int, val otherRows: Int) {
    init { require(firstRows > 0 && otherRows > 0) { "a page must fit at least one row" } }

    /** Pages for [n] rows (at least one, so an empty list still prints its title). */
    fun pageCount(n: Int): Int = if (n <= firstRows) 1 else 1 + (n - firstRows + otherRows - 1) / otherRows

    /** Row indexes (0-based) on page [page] (0-based) of [n] rows. */
    fun rowsOn(page: Int, n: Int): IntRange {
        val start = if (page == 0) 0 else firstRows + (page - 1) * otherRows
        val size = if (page == 0) firstRows else otherRows
        return start until minOf(n, start + size)
    }

    companion object {
        /** Rows of [rowH] that fit between [top] and [bottom] (points), at least one. */
        fun fitting(top: Float, bottom: Float, rowH: Float): Int = maxOf(1, ((bottom - top) / rowH).toInt())
    }
}

/** A4 portrait in points, margins, and the heights the PDF uses. */
object StocksPdfSize {
    const val W = 595
    const val H = 842
    const val MARGIN = 36f
    const val ROW_H = 16f
    const val HEAD_H = 18f
    const val FOOTER_H = 24f
}

/** Words of [text] wrapped to lines no wider than [maxW] by [width] (pure: the PDF passes Paint.measureText). */
fun wrapWords(text: String, maxW: Float, width: (String) -> Float): List<String> {
    val lines = mutableListOf<String>()
    var cur = ""
    text.split(" ").filter { it.isNotEmpty() }.forEach { w ->
        val next = if (cur.isEmpty()) w else "$cur $w"
        if (cur.isNotEmpty() && width(next) > maxW) { lines.add(cur); cur = w } else cur = next
    }
    if (cur.isNotEmpty()) lines.add(cur)
    return lines
}

/** [text] cut to fit [maxW] with an ellipsis (pure: the PDF passes Paint.measureText). */
fun fitText(text: String, maxW: Float, width: (String) -> Float): String {
    if (width(text) <= maxW) return text
    var end = text.length
    while (end > 0 && width(text.take(end).trimEnd() + "…") > maxW) end--
    return if (end == 0) "" else text.take(end).trimEnd() + "…"
}

/** The PDF's lines above the table: the sentence, what else narrows the list (if anything) with the sort, the count and data date. */
class PdfHead(val sentence: String, val also: String?, val count: String)

/** "N stocks · Data of 27 Nov 2026" (the count as the screen writes it). */
fun pdfCountLine(n: Int, dataDate: String?): String =
    "${fmt(n.toDouble(), 0)} stock${if (n == 1) "" else "s"}" + (dataDate?.let { " · Data of ${skDay(it, true)}" } ?: "")

/** What narrows the list besides the sentence, as on screen: the sort, the tags under the sentence, the search, two More filters switches. */
fun exportAlsoLine(f: Filt): String = listOfNotNull(
    "Sorted by ${f.sort.replaceFirstChar { it.lowercase() }}",
    f.syms.takeIf { it.isNotEmpty() }?.let { f.name.ifBlank { "Selected stocks" } },
    f.verdict,
    "Beaten-up quality".takeIf { f.bq },
    f.q.trim().takeIf { it.isNotEmpty() }?.let { "Search “$it”" },
    "Including stocks not checked at a level".takeIf { f.includeGrey },
    "Showing removed stocks".takeIf { f.showRemoved },
).joinToString(" · ")

/** One PDF table column: title, width in points, right-aligned (figures) or not, and the cell text of a row. */
private class PdfCol(val title: String, val w: Float, val right: Boolean, val cell: (ExportRow) -> String)

/** The compact table: rank, symbol, name, price, move %, decision, conviction, score. Name takes what is left of the width. */
private fun pdfCols(nameW: Float): List<PdfCol> = listOf(
    PdfCol("#", 26f, true) { it.rank.toString() },
    PdfCol("Symbol", 82f, false) { rowCode(it.p) },
    PdfCol("Name", nameW, false) { companyName(it.p.n) },
    PdfCol("Price", 62f, true) { priceStr(it.p.p) },
    PdfCol("Move", 52f, true) { pct2(it.p.d1) },
    PdfCol("Decision", 72f, false) { exportDecision(it.p) },
    PdfCol("Conviction", 58f, false) { exportConviction(it.p) },
    PdfCol("Score", 36f, true) { exportScore(it.p) },
)
private const val PDF_FIXED_W = 26f + 82f + 62f + 52f + 72f + 58f + 36f
private const val CELL_PAD = 4f

private class PdfInk(private val ctx: Context) {
    private fun font(id: Int): Typeface = runCatching { ResourcesCompat.getFont(ctx, id) }.getOrNull() ?: Typeface.DEFAULT
    private val serif = font(R.font.paper_serif_regular)
    private val serifBold = font(R.font.paper_serif_bold)
    private val label = font(R.font.paper_archivo_medium)
    private fun paint(tf: Typeface, size: Float, color: Int) = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = tf; textSize = size; this.color = color }
    val title = paint(serifBold, 20f, 0xFF1A1A1A.toInt())
    val sentence = paint(serif, 12.5f, 0xFF1A1A1A.toInt())
    val small = paint(serif, 9.5f, 0xFF5A5A5A.toInt())
    val head = paint(label, 8.5f, 0xFF3A3A3A.toInt())
    val cell = paint(serif, 9f, 0xFF1A1A1A.toInt())
    val rule = Paint().apply { color = 0xFF1A1A1A.toInt(); strokeWidth = 0.8f }
    val hair = Paint().apply { color = 0xFFD5D5D5.toInt(); strokeWidth = 0.5f }
}

/** Writes the list as an A4 PDF table to [uri]: title block on page 1, header row and footer on every page. */
fun writeStocksPdf(ctx: Context, head: PdfHead, rows: List<ExportRow>, uri: Uri) {
    val ink = PdfInk(ctx)
    val m = StocksPdfSize.MARGIN
    val contentW = StocksPdfSize.W - 2 * m
    val sentenceLines = wrapWords(head.sentence, contentW) { ink.sentence.measureText(it) }
    val alsoLines = head.also?.let { a -> wrapWords(a, contentW) { ink.small.measureText(it) } }.orEmpty()
    // title block height: title, sentence lines, the also lines, the count line, a gap
    val blockH = 28f + sentenceLines.size * 17f + 4f + alsoLines.size * 13f + 13f + 10f
    val bottom = StocksPdfSize.H - m - StocksPdfSize.FOOTER_H
    val paging = PdfPaging(PdfPaging.fitting(m + blockH + StocksPdfSize.HEAD_H, bottom, StocksPdfSize.ROW_H),
        PdfPaging.fitting(m + StocksPdfSize.HEAD_H, bottom, StocksPdfSize.ROW_H))
    val pages = paging.pageCount(rows.size)
    val cols = pdfCols(contentW - PDF_FIXED_W)
    val doc = PdfDocument()
    try {
        for (pg in 0 until pages) {
            val page = doc.startPage(PdfDocument.PageInfo.Builder(StocksPdfSize.W, StocksPdfSize.H, pg + 1).create())
            val c = page.canvas
            var y = m
            if (pg == 0) {
                y += 20f; c.drawText("Narrativ · Stocks", m, y, ink.title); y += 8f
                sentenceLines.forEach { y += 17f; c.drawText(it, m, y, ink.sentence) }
                y += 4f
                alsoLines.forEach { y += 13f; c.drawText(it, m, y, ink.small) }
                y += 13f; c.drawText(head.count, m, y, ink.small)
                y += 10f
            }
            y = drawTableHead(c, cols, ink, m, y)
            for (k in paging.rowsOn(pg, rows.size)) {
                drawTableRow(c, cols, ink, rows[k], m, y)
                y += StocksPdfSize.ROW_H
                c.drawLine(m, y, m + contentW, y, ink.hair)
            }
            val fy = StocksPdfSize.H - m
            c.drawText(SHARE_DISCLAIMER, m, fy, ink.small)
            val pn = "Page ${pg + 1} of $pages"
            c.drawText(pn, m + contentW - ink.small.measureText(pn), fy, ink.small)
            doc.finishPage(page)
        }
        ctx.contentResolver.openOutputStream(uri)?.use { doc.writeTo(it) } ?: error("No place to write the file")
    } finally { doc.close() }
}

private fun drawTableHead(c: Canvas, cols: List<PdfCol>, ink: PdfInk, x0: Float, top: Float): Float {
    val base = top + StocksPdfSize.HEAD_H - 6f
    var x = x0
    cols.forEach { col ->
        val t = fitText(col.title, col.w - 2 * CELL_PAD) { ink.head.measureText(it) }
        c.drawText(t, if (col.right) x + col.w - CELL_PAD - ink.head.measureText(t) else x + CELL_PAD, base, ink.head)
        x += col.w
    }
    val y = top + StocksPdfSize.HEAD_H
    c.drawLine(x0, y, x, y, ink.rule)
    return y
}

private fun drawTableRow(c: Canvas, cols: List<PdfCol>, ink: PdfInk, r: ExportRow, x0: Float, top: Float) {
    val base = top + StocksPdfSize.ROW_H - 5f
    var x = x0
    cols.forEach { col ->
        val t = fitText(col.cell(r), col.w - 2 * CELL_PAD) { ink.cell.measureText(it) }
        c.drawText(t, if (col.right) x + col.w - CELL_PAD - ink.cell.measureText(t) else x + CELL_PAD, base, ink.cell)
        x += col.w
    }
}

/** Writes [text] to [uri] as UTF-8 (the BOM is part of the text). */
private fun writeTextOrThrow(ctx: Context, text: String, uri: Uri) {
    ctx.contentResolver.openOutputStream(uri)?.use { it.write(text.toByteArray(Charsets.UTF_8)) } ?: error("No place to write the file")
}

// ---------------------------------------------------------------- Compose: the icon, the sheet, the save dialogs
/** Starts the two save dialogs; the file is built from the list on screen when the person has chosen where to save it. */
class StocksExporter(val csv: () -> Unit, val pdf: () -> Unit)

/**
 * The save dialogs for the Stocks export. Call it on every composition of the screen (not only while the sheet is open), so
 * the result of the dialog still arrives after the sheet has closed. [rows] and [head] are read when the file is written.
 */
@Composable
fun rememberStocksExporter(st: AppState, rows: List<ExportRow>, head: PdfHead): StocksExporter {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val curRows by rememberUpdatedState(rows)
    val curHead by rememberUpdatedState(head)
    fun save(kind: String, uri: Uri?, write: (Uri) -> Unit) {
        if (uri == null) return
        scope.launch {
            val res = withContext(Dispatchers.IO) { runCatching { write(uri) } }
            st.toast = res.fold({ "Saved as $kind" }, { e -> "Could not save the $kind: ${e.message ?: e.javaClass.simpleName}" })
        }
    }
    val csvLauncher = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/csv")) { uri ->
        save("CSV", uri) { writeTextOrThrow(ctx, stocksCsv(curRows), it) }
    }
    val pdfLauncher = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/pdf")) { uri ->
        save("PDF", uri) { writeStocksPdf(ctx, curHead, curRows, it) }
    }
    return remember(csvLauncher, pdfLauncher) {
        StocksExporter(csv = { csvLauncher.launch(stocksFileName(skToday(), "csv")) }, pdf = { pdfLauncher.launch(stocksFileName(skToday(), "pdf")) })
    }
}

/** The share icon in the Stocks top bar: accent colour, 48 dp touch target. */
@Composable
fun StocksExportIcon(onClick: () -> Unit, modifier: Modifier = Modifier) {
    Box(modifier.size(48.dp).clip(CircleShape).clickable(onClick = onClick), contentAlignment = Alignment.Center) {
        Icon(Icons.Rounded.Share, "Export stocks", tint = C.blue, modifier = Modifier.size(22.dp))
    }
}

/** "Export N stocks": CSV or PDF. */
@Composable
fun StocksExportSheet(n: Int, onCsv: () -> Unit, onPdf: () -> Unit, onDismiss: () -> Unit) {
    BottomSheet(onDismiss, "Export ${fmt(n.toDouble(), 0)} stock${if (n == 1) "" else "s"}", feedback = false) {
        ExportOption(Icons.Rounded.TableChart, "Export as CSV", "Every column, for Excel or Google Sheets", onCsv)
        ExportOption(Icons.Rounded.PictureAsPdf, "Export as PDF", "A printable table with the sentence and data date", onPdf)
    }
}

@Composable
private fun ExportOption(icon: ImageVector, title: String, sub: String, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clip(rr(10.dp)).clickable(onClick = onClick).padding(vertical = 10.dp, horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Icon(icon, null, tint = C.blue, modifier = Modifier.size(22.dp))
        Column(Modifier.weight(1f)) {
            T(title, 15.sp, weight = FontWeight.SemiBold, maxLines = 1)
            T(sub, 12.sp, C.dim, maxLines = 2)
        }
    }
}
