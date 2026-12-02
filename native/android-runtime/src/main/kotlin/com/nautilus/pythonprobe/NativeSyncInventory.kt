package com.nautilus.pythonprobe

import android.content.Context
import com.google.gson.GsonBuilder
import com.google.gson.JsonElement
import com.google.gson.JsonPrimitive
import com.google.gson.Strictness
import com.google.gson.stream.JsonToken
import java.io.IOException
import java.io.StringReader

/** Sync V3 sends storage names and field paths only. Android display preferences live separately. */
object NativeSyncInventory {
    private val json = GsonBuilder().setStrictness(Strictness.STRICT).create()
    private val elementAdapter = json.getAdapter(JsonElement::class.java)
    private val sessionValues = mutableMapOf<String, String>()
    private const val ERROR = """{"inventory_error":true}"""

    @Synchronized
    fun putSession(key: String, value: String?) {
        if (value == null) sessionValues.remove(key) else sessionValues[key] = value
    }

    @JvmStatic
    @Synchronized
    fun clearSession() = sessionValues.clear()

    @JvmStatic
    @Synchronized
    fun collect(context: Context): String = try {
        val local = context.getSharedPreferences("nautilus-sync-local", Context.MODE_PRIVATE)
        fromStores(local.all, sessionValues)
    } catch (_: RuntimeException) {
        ERROR
    }

    internal fun fromStores(local: Map<String, *>, session: Map<String, *>): String = try {
        json.toJson(mapOf("local_storage" to inventory(local), "session_storage" to inventory(session)))
    } catch (_: IllegalArgumentException) {
        ERROR
    }

    private fun inventory(storage: Map<String, *>) = storage.mapValues { (_, raw) ->
        require(raw is String)
        val value = try {
            json.newJsonReader(StringReader(raw)).use { reader ->
                reader.nestingLimit = Int.MAX_VALUE
                val parsed = elementAdapter.read(reader)
                if (reader.peek() == JsonToken.END_DOCUMENT) parsed else JsonPrimitive(raw)
            }
        } catch (_: IOException) {
            JsonPrimitive(raw)
        }
        // Use a work list so a deeply nested setting cannot overflow the host thread's stack.
        val pending = ArrayDeque<Pair<JsonElement, String>>()
        val paths = sortedSetOf<String>()
        pending.add(value to "")
        while (pending.isNotEmpty()) {
            val (node, prefix) = pending.removeLast()
            if (prefix.isNotEmpty()) paths.add(prefix)
            when {
                node.isJsonArray -> node.asJsonArray.forEach { pending.add(it to "${prefix}[]") }
                node.isJsonObject -> for ((key, child) in node.asJsonObject.entrySet()) {
                    require(key.isNotEmpty() && key.none { it in ".[]" })
                    pending.add(child to if (prefix.isEmpty()) key else "$prefix.$key")
                }
                prefix.isEmpty() -> paths.add("$")
            }
        }
        paths
    }
}
