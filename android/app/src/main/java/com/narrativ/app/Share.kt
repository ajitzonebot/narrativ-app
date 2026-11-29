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
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Summarize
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
 * feedback #316: the share button on the stock page, between the watch heart and feedback. Four options: the Summary as
 * text, the Narrativ story as text, the screen as an image, the screen as a PDF. Every line of the texts comes from the same
 * data the Summary and the Narrativ sheet show (picks.json P, fin/<SYM>.json Detail); nothing is written here.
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

/** The Narrativ story as text, in the sheet's order and with its limits (two plans, two risks); null when the stock has no story. */
fun shareStoryText(sym: String, p: P?, n: NarrativSheet?): String? {
    if (n == null) return null
    val parts = mutableListOf<String>()
    fun part(heading: String, body: List<String>) { if (body.isNotEmpty()) parts.add((listOf(heading) + body).joinToString("\n")) }
    part("What they do", listOfNotNull(n.what?.takeIf { it.isNotBlank() }))
    part("How they make money", listOfNotNull(n.money?.takeIf { it.isNotBlank() }))
    part("How it's going", listOfNotNull(n.going?.text?.takeIf { it.isNotBlank() }))
    part("Plans to grow", n.plans.filter { it.text.isNotBlank() }.take(2).map { pl ->
        val due = narrDue(pl.due)?.takeIf { d -> !pl.text.contains(d, ignoreCase = true) }
        "• " + pl.text + (due?.let { " (by $it)" } ?: "")
    })
    part("What could go wrong", n.risks.filter { it.isNotBlank() }.take(2).map { "• $it" })
    part("In one line", listOfNotNull(n.oneLine?.takeIf { it.isNotBlank() }))
    if (parts.isEmpty()) return null
    val code = p?.c?.ifBlank { null } ?: sym.substringBeforeLast(".")
    val head = "$code's Narrativ" + companyName(p?.n).takeIf { it.isNotBlank() && !it.equals(code, true) }?.let { " ($it)" }.orEmpty()
    val foot = listOfNotNull(n.written?.let { "Written ${skDay(it, true)}" }, SHARE_DISCLAIMER)
    return (listOf(head) + parts + foot.joinToString("\n")).joinToString("\n\n")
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

/** The share options under the share button: the Summary, the story (only when the stock has one), image, PDF. */
@Composable
fun ShareOptionsSheet(code: String, hasStory: Boolean, onSummary: () -> Unit, onStory: () -> Unit, onImage: () -> Unit, onPdf: () -> Unit,
                      onDismiss: () -> Unit) {
    BottomSheet(onDismiss, "Share $code", feedback = false) {
        ShareRow(Icons.Rounded.Summarize, "Share summary", "Decision, conviction, reasons and exit level as text", onSummary)
        if (hasStory) ShareRow(Icons.Rounded.AutoStories, "Share the Narrativ story", "What they do, how they make money, plans and risks", onStory)
        ShareRow(Icons.Rounded.Image, "Share as image", "A picture of this screen", onImage)
        ShareRow(Icons.Rounded.PictureAsPdf, "Save as PDF", "This screen as a PDF file", onPdf)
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
