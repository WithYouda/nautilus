package com.nautilus.compose.room

import androidx.compose.runtime.*
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayHttpException
import com.nautilus.compose.data.GatewayRuntimeClient
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import java.util.Locale
import kotlin.math.roundToInt

internal fun contextTokens(n: Int, precise: Boolean = false): String = when {
    n >= 1_000_000 -> String.format(Locale.ROOT, if (precise) "%.2fM" else if (n % 1_000_000 == 0) "%.0fM" else "%.1fM", n / 1_000_000.0)
    n >= 10_000 && !precise -> "${(n / 1000.0).roundToInt()}k"
    n >= 1000 -> String.format(Locale.ROOT, "%.1fk", n / 1000.0)
    else -> n.toString()
}

private val tokenInput = Regex("""(\d+|\d{1,3}(?:,\d{3})+)(\.\d+)?([km]?)""")
internal fun parseContextLimit(input: String): Int? {
    val match = tokenInput.matchEntire(input.trim().lowercase(Locale.ROOT)) ?: return null
    val scale = when (match.groupValues[3]) { "k" -> 1000; "m" -> 1_000_000; else -> 1 }
    val number = (match.groupValues[1].replace(",", "") + match.groupValues[2]).toDoubleOrNull() ?: return null
    val tokens = number * scale
    return if (tokens in 10_000.0..Int.MAX_VALUE.toDouble()) tokens.roundToInt() else null
}

internal fun contextTone(window: Double?, trigger: Double?): String = when {
    (trigger ?: 0.0) >= .95 || (window ?: 0.0) >= .85 -> "high"
    (trigger ?: 0.0) >= .72 || (window ?: 0.0) >= .65 -> "warn"
    else -> "calm"
}

internal fun showContextDivider(immersive: Boolean, messageId: String, anchor: String?) =
    !immersive && messageId == anchor

internal data class CompactCheckpoint(val id: String, val anchor: String, val summary: String, val count: Int,
                                      val before: Int?, val after: Int?)
internal data class ContextStatus(val model: String?, val window: Int?, val total: Int, val system: Int, val summary: Int,
    val history: Int, val windowRatio: Double?, val triggerRatio: Double?, val tone: String, val calibrated: Boolean,
    val mode: String, val limitChoice: String, val configuredLimit: Int?, val effectiveLimit: Int?, val globalLimit: Int?,
    val clamped: Boolean, val keep: Int, val checkpoint: CompactCheckpoint?, val canCompact: Boolean)

private fun JsonObject.intOrNull(key: String) = stringOrNull(key)?.toIntOrNull()
internal fun limitChoice(mode: String?, tokens: Int?): String = when {
    mode == "off" -> "off"
    mode != "fixed" -> "inherit"
    tokens == 200000 || tokens == 560000 -> tokens.toString()
    else -> "custom"
}
internal fun parseContext(status: JsonObject): ContextStatus {
    val usage = requireNotNull(status.obj("usage"))
    val policy = requireNotNull(status.obj("policy"))
    val windowRatio = usage.stringOrNull("ratio_window")?.toDoubleOrNull()
    val triggerRatio = usage.stringOrNull("ratio_trigger")?.toDoubleOrNull()
    val configured = policy.intOrNull("configured_limit_tokens")
    val checkpoint = status.obj("active_checkpoint")?.let {
        CompactCheckpoint(it["id"].asString, it["anchor_message_id"].asString, it["summary"].asString,
            it["covered_message_count"].asInt, it.intOrNull("tokens_before"), it.intOrNull("tokens_after"))
    }
    val model = status.obj("model")
    return ContextStatus(model?.stringOrNull("display_name")?.takeIf(String::isNotBlank) ?: model?.stringOrNull("model_id"),
        status.intOrNull("context_window"), usage["total_tokens"].asInt, usage["system_and_materials_tokens"].asInt,
        usage["summary_tokens"].asInt, usage["history_tokens"].asInt, windowRatio, triggerRatio,
        usage.stringOrNull("tone") ?: contextTone(windowRatio, triggerRatio), usage["calibrated"]?.asBoolean == true,
        policy["mode"].asString, if (policy.stringOrNull("source") == "global") "inherit" else limitChoice(policy.stringOrNull("mode"), configured),
        configured, policy.intOrNull("effective_limit_tokens"), policy.intOrNull("global_limit_tokens"),
        policy["clamped"]?.asBoolean == true, policy["keep_recent_turns"].asInt, checkpoint, status["can_compact"]?.asBoolean == true)
}

internal fun contextLimitBody(choice: String, custom: String = ""): JsonObject = JsonObject().apply {
    val mode = when (choice) { "inherit", "off" -> choice; else -> "fixed" }
    addProperty("mode", mode)
    if (mode == "fixed") addProperty("tokens", requireNotNull(parseContextLimit(if (choice == "custom") custom else choice)))
}

internal class RoomContext(private val gateway: GatewayRuntimeClient, private val id: String?, private val leaf: String?) {
    var status by mutableStateOf<ContextStatus?>(null)
        private set
    var error by mutableStateOf<String?>(null)
        private set
    var loading by mutableStateOf(false)
        private set
    var working by mutableStateOf(false)
        private set
    private val query = leaf?.let { mapOf("leaf_id" to it) }.orEmpty()
    suspend fun load() {
        if (id == null || working) return
        loading = true
        error = null
        try {
            for (attempt in 0..3) {
                try {
                    status = parseContext(gateway.exchange("ai", "conversations", id, "context", query = query).asJsonObject)
                    return
                } catch (e: GatewayHttpException) {
                    if (e.status != 503 || attempt == 3) throw e
                    delay(700L * (attempt + 1))
                }
            }
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) { status = null; error = "暂时无法读取上下文" }
        finally { loading = false }
    }

    suspend fun change(method: String, vararg path: String, body: JsonObject? = null): Boolean {
        if (id == null || working || loading) return false
        working = true
        error = null
        return try {
            val payload = body?.deepCopy()?.apply { if (leaf != null) addProperty("leaf_id", leaf) }
            val result = gateway.exchange("ai", "conversations", id, "context", *path, method = method,
                query = if (method == "DELETE") query else emptyMap(), json = payload,
                readTimeoutSeconds = if (method == "POST") 600 else null)
            status = parseContext(result.asJsonObject)
            true
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) {
            error = when ((e as? GatewayHttpException)?.status) {
                409 -> "上下文已变化，请重新读取后再试"
                422 -> "当前内容无法按此设置压缩"
                else -> "操作未完成，请重新读取上下文"
            }
            false
        } finally { working = false }
    }
}
