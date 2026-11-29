package com.narrativ.app

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.descriptors.StructureKind
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.serializer
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** Decodes the pipeline's real output with the app's models (catches field/type mismatches before release). */
class DecodeTest {
    private val docs = generateSequence(File("").absoluteFile) { it.parentFile }.map { File(it, "docs/data") }.first { it.exists() || it.path == "/docs/data" }

    @Test fun picks() {
        val f = File(docs, "picks.json")
        if (!f.exists()) return
        val txt = f.readText()
        if (!txt.startsWith("{\"v\":")) { println("picks.json is pre-v2 data; skipped"); return }
        val p = json.decodeFromString<PicksFile>(txt)
        assertTrue("v2 file", p.v >= 2)
        assertTrue("has picks", p.picks.isNotEmpty())
        assertTrue("tiers", p.picks.all { it.t.size == 7 })
        if (txt.contains("\"research_updated\"")) assertTrue("research_updated", p.researchUpdated?.startsWith("20") == true)
        println("picks ${p.picks.size}, mood ${p.mood?.score} ${p.mood?.zone}, funnel ${p.funnel.levels}")
    }

    @Test fun details() {
        val dir = File(docs, "fin")
        val files = dir.listFiles()?.filter { it.extension == "json" }.orEmpty()
        var n = 0
        files.forEach { f ->
            val txt = f.readText()
            if (!txt.contains("\"levels\"")) return@forEach  // pre-v2 file
            val d = json.decodeFromString<Detail>(txt)
            assertTrue("${f.name} levels", d.levels.size == 7)
            assertTrue("${f.name} statement", d.statement.isNotBlank())
            d.m("pe"); d.quarterly; d.roceFy
            n++
        }
        println("details decoded $n")
    }

    @Test fun rotation() {
        val f = File(docs, "rotation.json")
        if (f.exists()) json.decodeFromString<RotationFile>(f.readText())
    }

    /**
     * Silent defaults (see scripts/check_contract.py): a non-nullable field with a default decodes as that
     * default (0, "", false, empty) when its key is missing or null, so a key the pipeline renames or drops is not an error.
     * Fails when such a field is carried by no object of its model in the main files. [SOMETIMES_ABSENT]: fields the
     * pipeline writes only in some states, so a day's files may lack them everywhere.
     */
    @Test fun noSilentDefaults() {
        val p = Presence()
        fun scan(path: String, d: SerialDescriptor) = File(docs, path).takeIf { it.exists() }?.let { p.walk(d, json.parseToJsonElement(it.readText())) }
        scan("picks.json", serializer<PicksFile>().descriptor)
        scan("health.json", serializer<Health>().descriptor)
        scan("calls.json", serializer<CallsFile>().descriptor)
        scan("research_done.json", serializer<DoneFile>().descriptor)
        scan("queue.json", serializer<QueueFile>().descriptor)
        scan("feed.json", serializer<QueueFile>().descriptor)
        File(docs, "fin").listFiles()?.filter { it.extension == "json" }?.forEach { p.walk(serializer<Detail>().descriptor, json.parseToJsonElement(it.readText())) }
        if (p.seen.isEmpty()) return
        val silent = p.silent() - SOMETIMES_ABSENT
        println("silent-default fields carried by no object today: ${p.silent().sorted()}")
        assertTrue("fields that would always decode as their default (renamed or dropped by the pipeline?): $silent", silent.isEmpty())
    }

    private companion object {
        /** narrativ/requeue.py: requested only on an owner-requested review; overdue / targets only on items with such entries. */
        val SOMETIMES_ABSENT = setOf("QItem.requested", "QItem.overdue", "QItem.targets")
    }
}

/** Per model (class serial name without package) the objects seen and, per field, how many carry it (non-null). */
@OptIn(ExperimentalSerializationApi::class)
private class Presence {
    val seen = HashMap<String, Int>()
    private val has = HashMap<String, HashMap<String, Int>>()
    private val models = LinkedHashMap<String, SerialDescriptor>()
    private fun name(d: SerialDescriptor) = d.serialName.removeSuffix("?").substringAfterLast('.')

    fun walk(d: SerialDescriptor, e: JsonElement) {
        when (d.kind) {
            StructureKind.CLASS -> {
                val o = e as? JsonObject ?: return
                val m = name(d)
                models.putIfAbsent(m, d)
                seen.merge(m, 1, Int::plus)
                val h = has.getOrPut(m) { HashMap() }
                for (i in 0 until d.elementsCount) {
                    val v = o[d.getElementName(i)] ?: continue
                    if (v is JsonNull) continue
                    h.merge(d.getElementName(i), 1, Int::plus)
                    walk(d.getElementDescriptor(i), v)
                }
            }
            StructureKind.LIST -> (e as? JsonArray)?.forEach { walk(d.getElementDescriptor(0), it) }
            StructureKind.MAP -> (e as? JsonObject)?.values?.forEach { walk(d.getElementDescriptor(1), it) }
            else -> Unit
        }
    }

    /** "Model.field" of every non-nullable field with a default that no seen object of its model carries. */
    fun silent(): Set<String> = models.flatMap { (m, d) ->
        (0 until d.elementsCount).filter { i -> d.isElementOptional(i) && !d.getElementDescriptor(i).isNullable && has[m]?.get(d.getElementName(i)) == null }
            .map { "$m.${d.getElementName(it)}" }
    }.toSet()
}
