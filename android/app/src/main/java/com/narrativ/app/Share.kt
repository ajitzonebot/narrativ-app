package com.narrativ.app

import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.pdf.PdfDocument
import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoStories
import androidx.compose.material.icons.rounded.DataObject
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Summarize
import androidx.compose.material.icons.rounded.TableChart
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.graphics.layer.GraphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import java.io.File

/*
 * feedback #316: the share button on the stock page, between the watch heart and feedback. Four options (and, owner
 * 29 Nov 2026, Export as CSV / JSON through the save dialog): the Summary as
 * text, the story as text, the screen as an image, the screen as a PDF. Every line of the texts comes from the same
 * data the Summary and the Story sheet show (picks.json P, fin/<SYM>.json Detail); nothing is written here.
 */

const val SHARE_DISCLAIMER = "A decision aid, not advice."

/** Company name as the stock header shows it: without "Limited" / "Ltd". */
fun companyName(n: String?): String = (n ?: "").removeSuffix(" Limited").removeSuffix(" Ltd.").removeSuffix(" Ltd")

/** "SATIN (NSE) · Satin Creditcare Network". */
private fun shareHead(sym: String, p: P?): String {
    val code = p?.c?.ifBlank { null } ?: sym.substringBeforeLast(".")
    val x = p?.x?.ifBlank { null }?.let { " ($it)" } ?: ""
    return code + x + companyName(p?.n).takeIf { it.isNotBlank() && !it.equals(code, true) }?.let { " · $it" }.orEmpty()
}

/** The review line as the decision box says it; null when there is nothing to say. */
private fun reviewLine(rv: ReviewState, p: P?, det: Detail?): String? = when {
    rv.verdict == "pass" && (det?.decision?.incomplete?.isNotEmpty() == true || p?.ic != null) -> "Narrativ.ai verified, research pending"
    rv.verdict == "pass" -> "Narrativ.ai verified" + (rv.date?.let { " ${skDay(it, true)}" } ?: "")
    rv.verdict != null -> "Narrativ.ai's review: ${reviewWord(rv.verdict)}" + (rv.date?.let { " (${skDay(it, true)})" } ?: "")
    rv.pos == 0 && rv.studied == null -> "Rules only, not studied by Narrativ.ai"
    else -> null
}

/**
 * The Summary as text: name and symbol, price and today's move, decision and conviction, Top 10 rank, review, verdict and
 * setup, overall score, the decision box's reasons ([paper]: with the lead line, as Paper shows it), the exit level, the data
 * date and the disclaimer. A line whose figure is missing is left out.
 */
fun shareSummaryText(sym: String, p: P?, det: Detail?, review: ReviewState, rank: Int?, dataDate: String?, paper: Boolean): String {
    val dd = det?.decision ?: p?.dc?.let { Decision(it) }
    val cv = det?.conviction?.takeIf { it.level != null }
    val level = cv?.level ?: p?.cv
    val lines = mutableListOf(shareHead(sym, p))
    p?.p?.let { px -> lines.add("₹${skFx(px, 2)}" + (p.d1?.let { " · ${skSgn(it, 2)} today" } ?: "")) }
    val cvText = level?.let { lvl ->
        val extra = listOfNotNull(cv?.score?.let { "$it/100" }, cv?.size?.let { "$it position" })
        " · $lvl conviction" + if (extra.isEmpty()) "" else " (${extra.joinToString(", ")})"
    } ?: ""
    lines.add("Decision: ${dd?.d ?: "Not rated"}$cvText")
    rank?.let { lines.add("#$it in today's Top 10") }
    reviewLine(review, p, det)?.let { lines.add(it) }
    if (p != null) {
        listOfNotNull(p.vd.ifBlank { null }, p.su?.let { setupName(it, p.tb == 1) }).joinToString(" · ").ifBlank { null }?.let { lines.add(it) }
        lines.add("Overall score ${kotlin.math.round(p.pr).toInt()}/100")
    }
    val lead = if (paper) p?.why ?: dd?.why?.firstOrNull() else null
    val reasons = decisionReasons(p, det, paper).filter { it != lead }
    if (lead != null || reasons.isNotEmpty()) {
        lines.add("")
        lead?.let { lines.add(it) }
        reasons.forEach { lines.add("• $it") }
    }
    val exit = listOfNotNull(exitHitLine(det?.exitHit), det?.setup?.stop?.let { "Exit if it closes below ${skRs(it)}" })
    if (exit.isNotEmpty()) { lines.add(""); lines.addAll(exit) }
    lines.add("")
    dataDate?.let { lines.add("Data of ${skDay(it, true)}") }
    lines.add(SHARE_DISCLAIMER)
    return lines.joinToString("\n")
}

/**
 * The story as text, in the Story sheet's order: the one line, Today (what they do, how it's going),
 * Next (what's changing, why it matters, can we trust it, price, watch; files without `next` give the old plans and risks,
 * two of each). A line without data is left out; null when the stock has no story.
 */
fun shareStoryText(sym: String, p: P?, n: NarrativSheet?): String? {
    if (n == null) return null
    fun dated(text: String, due: String?) = text + (narrDueFor(text, due)?.let { " (by $it)" } ?: "")
    val today = listOfNotNull(n.what, n.going?.text).filter { it.isNotBlank() }.map { "• $it" }
    val nx = n.next
    val next = if (nx != null) listOfNotNull(
        nx.changing.filter { it.text.isNotBlank() }.take(4).takeIf { it.isNotEmpty() }
            ?.let { ch -> "• What's changing: " + ch.joinToString(" / ") { dated(it.text, it.due) } },
        nx.why?.text?.takeIf { it.isNotBlank() }?.let { "• Why it matters: $it" },
        nx.trust?.text?.takeIf { it.isNotBlank() }?.let { "• Can we trust it: $it" },
        nx.price?.takeIf { it.isNotBlank() }?.let { "• Price: $it" },
        (nx.watchRed.filter { it.text.isNotBlank() }.take(2).map { r -> (r.date?.let { skDay(it, true) + ": " } ?: "") + r.text } +
            listOfNotNull(nx.watch?.next?.takeIf { it.isNotBlank() }?.let { "Next check: " + dated(it, nx.watch.due) + "." },
                nx.watch?.breaks?.takeIf { it.isNotBlank() }?.let { b ->
                    val t = "The story breaks if: $b"
                    t + (narrDueFor(t, nx.watch.breaksDue)?.let { " (checked by $it)" } ?: "") + "."
                })).takeIf { it.isNotEmpty() }?.let { "• Watch: " + it.joinToString(" ") })
    else listOfNotNull(
        n.plans.filter { it.text.isNotBlank() }.take(2).takeIf { it.isNotEmpty() }?.let { pl -> "• Plans to grow: " + pl.joinToString(" / ") { dated(it.text, it.due) } },
        n.risks.filter { it.isNotBlank() }.take(2).takeIf { it.isNotEmpty() }?.let { "• What could go wrong: " + it.joinToString(" / ") })
    val one = n.oneLine?.takeIf { it.isNotBlank() }
    if (one == null && today.isEmpty() && next.isEmpty()) return null
    val code = p?.c?.ifBlank { null } ?: sym.substringBeforeLast(".")
    val head = "$code's story" + companyName(p?.n).takeIf { it.isNotBlank() && !it.equals(code, true) }?.let { " ($it)" }.orEmpty()
    val parts = listOfNotNull(head, one, today.takeIf { it.isNotEmpty() }?.let { (listOf("Today") + it).joinToString("\n") },
        next.takeIf { it.isNotEmpty() }?.let { (listOf("Next") + it).joinToString("\n") },
        listOfNotNull(n.written?.let { "Written ${skDay(it, true)}" }, SHARE_DISCLAIMER).joinToString("\n"))
    return parts.joinToString("\n\n").replace("—", "-")
}

// ---------------------------------------------------------------- Android: the share sheet, files, PDF
/** The one FileProvider (manifest, res/xml/update_paths.xml): app updates and shared files. */
fun fileAuthority(ctx: Context): String = "${ctx.packageName}.updates"

/** The Android share sheet with [text]. */
fun shareText(ctx: Context, subject: String, text: String) {
    val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_SUBJECT, subject).putExtra(Intent.EXTRA_TEXT, text)
    runCatching { ctx.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/** The share sheet with a file from the cache (content:// through the FileProvider, read access granted). */
fun shareFile(ctx: Context, file: File, mime: String, subject: String, caption: String?) {
    val uri = FileProvider.getUriForFile(ctx, fileAuthority(ctx), file)
    val send = Intent(Intent.ACTION_SEND).setType(mime).putExtra(Intent.EXTRA_STREAM, uri).putExtra(Intent.EXTRA_SUBJECT, subject)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    caption?.let { send.putExtra(Intent.EXTRA_TEXT, it) }
    send.clipData = ClipData.newRawUri(null, uri)  // the chooser's preview and the chosen app read it through this grant
    runCatching { ctx.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}

/**
 * What [layer] last drew (the stock screen, recorded by drawWithContent), as a software bitmap without the top [cropTop]
 * pixels (the status bar). Null before the first frame. A software copy, so PNG and the PDF canvas can both use it.
 */
suspend fun captureLayer(layer: GraphicsLayer, cropTop: Int): Bitmap? {
    if (layer.size.width <= 0 || layer.size.height <= 0) return null
    val img = layer.toImageBitmap()
    return runCatching {
        val sw = img.asAndroidBitmap().copy(Bitmap.Config.ARGB_8888, false)
        val top = cropTop.coerceIn(0, sw.height / 4)
        if (top == 0) sw else Bitmap.createBitmap(sw, 0, top, sw.width, sw.height - top)
    }.getOrNull()
}

/** Writes [bmp] as a PNG under cache/shares (the folder is emptied first, so old shares do not pile up). Call off the main thread. */
fun writeSharePng(ctx: Context, bmp: Bitmap, name: String): File? = runCatching {
    val dir = File(ctx.cacheDir, "shares").apply { mkdirs(); listFiles()?.forEach { it.delete() } }
    File(dir, "$name.png").also { f -> f.outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) } }
}.getOrNull()

/** Writes [bmp] as a one-page PDF to [uri] (the place the person chose): A4 width, the page as tall as the picture. */
fun writePdf(ctx: Context, bmp: Bitmap, uri: Uri): Boolean = runCatching {
    val w = 595  // A4 width in points
    val h = (w.toDouble() * bmp.height / bmp.width).toInt().coerceAtLeast(1)
    val doc = PdfDocument()
    try {
        val page = doc.startPage(PdfDocument.PageInfo.Builder(w, h, 1).create())
        page.canvas.drawBitmap(bmp, null, Rect(0, 0, w, h), Paint(Paint.FILTER_BITMAP_FLAG))
        doc.finishPage(page)
        ctx.contentResolver.openOutputStream(uri)?.use { doc.writeTo(it) } ?: error("no output stream")
    } finally { doc.close() }
}.isSuccess

/** File name for the picture and the PDF: "Narrativ SATIN 27 Nov 2026". */
fun shareFileName(code: String, dataDate: String?): String =
    "Narrativ $code" + (dataDate?.let { " " + skDay(it, true) } ?: "")

// ---------------------------------------------------------------- Export as CSV / JSON (owner, 29 Nov 2026)
const val CSV_HEADER = "section,item,value,unit,formula,source,url,date"

/** One CSV cell: quoted when it holds a comma, a quote or a line break (quotes doubled); a missing value is an empty cell. */
fun csvCell(s: String?): String {
    val t = s ?: return ""
    return if (t.any { it == ',' || it == '"' || it == '\n' || it == '\r' }) "\"" + t.replace("\"", "\"\"") + "\"" else t
}

/** A number as plain text: 22.8, 15676.52, 20000000 (never "2.0E7"); null -> empty. */
fun csvNum(v: Double?): String? = v?.takeIf { it.isFinite() }?.let { java.math.BigDecimal.valueOf(it).stripTrailingZeros().toPlainString() }

private val MARK_WORD = mapOf(2 to "pass", 1 to "partly", 0 to "miss")

/**
 * The stock as CSV rows (header [CSV_HEADER]): price, move, decision, conviction and score; every metric (name, value, unit,
 * formula, source, link); each level's name and score and each check; the quarterly table; the story's Today and Next lines.
 * Every value is the app's own data; a missing value is an empty cell, never "null".
 */
fun shareCsv(sym: String, p: P?, det: Detail?, dataDate: String?): String {
    val rows = mutableListOf<List<String?>>()
    fun row(section: String, item: String, value: String?, unit: String? = null, formula: String? = null, source: String? = null,
            url: String? = null, date: String? = null) { rows.add(listOf(section, item, value, unit, formula, source, url, date)) }
    row("stock", "Symbol", sym, date = dataDate)
    p?.n?.takeIf { it.isNotBlank() }?.let { row("stock", "Name", it) }
    p?.let { pk ->
        row("price", "Price", csvNum(pk.p), "₹", date = dataDate)
        row("price", "Change today", csvNum(pk.d1), "%", date = dataDate)
    }
    val dd = det?.decision?.d ?: p?.dc
    dd?.let { row("decision", "Decision", it, date = dataDate) }
    (det?.conviction?.level ?: p?.cv)?.let { row("decision", "Conviction", it) }
    det?.conviction?.score?.let { row("decision", "Conviction score", it.toString(), "/100") }
    p?.let { row("decision", "Overall score", csvNum(it.pr), "/100") }
    det?.metrics?.forEach { (k, el) ->
        when {
            k == "quarterly" -> Unit
            el is kotlinx.serialization.json.JsonObject -> det.m(k)?.let { m ->
                row("metric", (METRIC_NAMES[k] ?: k) + if (m.nm) " (not meaningful)" else "", csvNum(m.v), metricUnit(k, m).trim().ifEmpty { null },
                    m.f.ifBlank { null }, m.src.ifBlank { null }, m.url)
            }
            el is kotlinx.serialization.json.JsonPrimitive -> el.takeUnless { it is kotlinx.serialization.json.JsonNull }?.let { row("metric", METRIC_NAMES[k] ?: k, it.content) }
            k == "roce_fy" -> det.roceFy.forEach { (y, v) -> row("metric", "ROCE FY${y % 100}", csvNum(v), "%") }
            else -> Unit
        }
    }
    det?.levels?.forEach { (k, lv) ->
        row("level", "$k: tier", lv.name.ifBlank { null })
        lv.s?.let { row("level", "$k: score", it.toString(), "/100") }
        lv.items.forEach { i ->
            row("check ($k)", "${i.id} ${i.n}" + (MARK_WORD[i.m]?.let { " ($it)" } ?: ""), i.v ?: i.note, url = i.u)
        }
    }
    det?.let { d ->
        d.quarterly.zip(d.quarterNames).forEach { (r, q) ->
            row("quarterly", "Revenue", csvNum(r.getOrNull(1)), "₹ cr", date = q)
            row("quarterly", "Profit", csvNum(r.getOrNull(2)), "₹ cr", date = q)
            row("quarterly", "EBITDA margin", csvNum(r.getOrNull(3)), "%", date = q)
        }
    }
    det?.narrativ?.let { n ->
        n.oneLine?.let { row("story", "In one line", it, date = n.written) }
        n.what?.let { row("story", "Today: What they do", it) }
        n.going?.text?.takeIf { it.isNotBlank() }?.let { row("story", "Today: How it's going", it) }
        val nx = n.next
        if (nx != null) {
            nx.changing.forEach { row("story", "Next: What's changing", it.text, date = it.due) }
            nx.why?.let { row("story", "Next: Why it matters", it.text, source = it.quote, url = it.source) }
            nx.trust?.let { row("story", "Next: Can we trust it", it.text, source = it.quote, url = it.source) }
            nx.price?.let { row("story", "Next: Price", it) }
            nx.watch?.next?.let { row("story", "Next: Next check", it, date = nx.watch.due) }
            nx.watch?.breaks?.let { row("story", "Next: The story breaks if", it, date = nx.watch.breaksDue) }
        } else {
            n.plans.forEach { row("story", "Next: Plans to grow", it.text, date = it.due) }
            n.risks.forEach { row("story", "Next: What could go wrong", it) }
        }
    }
    return (listOf(CSV_HEADER) + rows.map { r -> r.joinToString(",") { csvCell(it) } }).joinToString("\r\n") + "\r\n"
}

private val exportJson = kotlinx.serialization.json.Json(from = json) { prettyPrint = true; encodeDefaults = true }

/** The stock's data as the app loaded it (the Detail, re-encoded, pretty-printed), with `symbol`, `exported` and `data_date` on top. */
fun shareJson(sym: String, det: Detail, dataDate: String?, exported: String): String {
    val body = exportJson.encodeToJsonElement(Detail.serializer(), det) as kotlinx.serialization.json.JsonObject
    val top = linkedMapOf<String, kotlinx.serialization.json.JsonElement>(
        "symbol" to kotlinx.serialization.json.JsonPrimitive(sym), "exported" to kotlinx.serialization.json.JsonPrimitive(exported),
        "data_date" to (dataDate?.let { kotlinx.serialization.json.JsonPrimitive(it) } ?: kotlinx.serialization.json.JsonNull))
    return exportJson.encodeToString(kotlinx.serialization.json.JsonObject.serializer(), kotlinx.serialization.json.JsonObject(top + body))
}

/** File name for the exports: "CAPLIPOINT.NS_2026-11-27". */
fun exportFileName(sym: String, dataDate: String?): String = sym + (dataDate?.let { "_$it" } ?: "")

/** Writes [text] as UTF-8 to [uri] (the place the person chose in the save dialog). */
fun writeText(ctx: Context, text: String, uri: Uri): Boolean = runCatching {
    ctx.contentResolver.openOutputStream(uri)?.use { it.write(text.toByteArray(Charsets.UTF_8)) } ?: error("no output stream")
}.isSuccess

/** The share options under the share button: the Summary, the story (only when the stock has one), image, PDF, CSV and JSON
 * (only when the stock page's data has loaded). */
@Composable
fun ShareOptionsSheet(code: String, hasStory: Boolean, onSummary: () -> Unit, onStory: () -> Unit, onImage: () -> Unit, onPdf: () -> Unit,
                      onCsv: (() -> Unit)?, onJson: (() -> Unit)?, onDismiss: () -> Unit) {
    BottomSheet(onDismiss, "Share $code", feedback = false) {
        ShareRow(Icons.Rounded.Summarize, "Share summary", "Decision, conviction, reasons and exit level as text", onSummary)
        if (hasStory) ShareRow(Icons.Rounded.AutoStories, "Share the story", "Today and Next: what they do, how it's going, what's changing", onStory)
        ShareRow(Icons.Rounded.Image, "Share as image", "A picture of this screen", onImage)
        ShareRow(Icons.Rounded.PictureAsPdf, "Save as PDF", "This screen as a PDF file", onPdf)
        onCsv?.let { ShareRow(Icons.Rounded.TableChart, "Export as CSV", "Every figure with its formula and source, for a spreadsheet", it) }
        onJson?.let { ShareRow(Icons.Rounded.DataObject, "Export as JSON", "The stock's full data as the app loaded it", it) }
    }
}

@Composable
private fun ShareRow(icon: ImageVector, title: String, sub: String, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clip(rr(10.dp)).clickable(onClick = onClick).padding(vertical = 10.dp, horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Icon(icon, null, tint = C.blue, modifier = Modifier.size(22.dp))
        Column(Modifier.weight(1f)) {
            T(title, 15.sp, weight = FontWeight.SemiBold, maxLines = 1)
            T(sub, 12.sp, C.dim, maxLines = 2)
        }
    }
}
