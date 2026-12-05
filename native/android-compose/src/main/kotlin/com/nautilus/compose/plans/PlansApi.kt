package com.nautilus.compose.plans

import androidx.compose.runtime.*
import androidx.compose.material3.*
import androidx.compose.foundation.layout.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.data.GatewayHttpException
import com.nautilus.compose.room.*
import kotlinx.coroutines.*
import java.util.UUID
import kotlin.math.roundToInt

internal val JsonObject.id get() = get("id").asString
internal fun JsonObject.text(key: String) = stringOrNull(key).orEmpty()
internal fun requestId() = UUID.randomUUID().toString()
internal typealias OpenRoom = (String, String?, JsonObject?) -> Unit

internal val goalActions = linkedMapOf("completed" to "已达成", "paused" to "暂停目标", "archived" to "停止追踪")
internal fun goalLabel(status: String) = when (status) {
    "completed" -> "已达成"
    "paused" -> "已暂停"
    "archived" -> "已停止追踪"
    else -> "进行中"
}

internal fun planTasks(state: JsonObject, planId: String): List<JsonObject> {
    val ids = state.rows("action_links").filter { it.text("plan_id") == planId }.map { it.text("action_id") }.toSet()
    return state.rows("actions").filter { it.id in ids && it["deleted"]?.asBoolean != true && it.text("status") != "cancelled" }
        .sortedBy { it.text("created_at") }
}

internal data class TaskProgress(val completed: Int, val total: Int) {
    val percent get() = if (total == 0) 0 else (100.0 * completed / total).roundToInt()
}
internal fun progress(tasks: List<JsonObject>) = TaskProgress(tasks.count { it.text("status") == "completed" }, tasks.size)

internal class PlansApi(val gateway: GatewayRuntimeClient) {
    suspend fun read(vararg path: String) = gateway.exchange("learning", *path).asJsonObject
    suspend fun post(vararg path: String, body: JsonObject) =
        gateway.exchange("learning", *path, method = "POST", json = body).asJsonObject

    suspend fun start(delegation: String, open: OpenRoom) {
        val review = read("return-review")
        val choice = post("return-review", review.id, "choice", body = fields("kind" to "choose_other",
            "request_key" to "${review.id}:plan:$delegation", "delegation_id" to delegation))
        openSession(choice.get("session_id").asString, open, reviewId = review.id)
    }

    suspend fun openSession(session: String, open: OpenRoom, anchor: String? = null, reviewId: String? = null) {
        val room = read("sessions", session, "room")
        val title = room.obj("brief")?.stringOrNull("action_title")
        val conversation = anchor?.takeIf { it in room.strings("conversation_ids") }
            ?: room.stringOrNull("conversation_id") ?: gateway.createConversation("independent", null).conversation.id
        gateway.exchange("learning", "sessions", session, "room", method = "PUT", json = fields("conversation_id" to conversation))
        post("sessions", session, "room", "entered", body = JsonObject())
        val brief = room.obj("brief")?.deepCopy()
        if (reviewId != null && brief != null) {
            post("return-review", reviewId, "choice", body = fields("kind" to "entered", "session_id" to session,
                "request_key" to "entered:$reviewId:$session"))
            brief.addProperty("continuity_review_id", reviewId)
        }
        open(conversation, title, brief)
    }
}

internal fun failure(e: Exception) = when ((e as? GatewayHttpException)?.status) {
    409 -> "内容已有变化，请重新打开后重试。"
    404 -> "这项内容当前无法查看。"
    422 -> "请检查填写的内容。"
    else -> "操作未完成，请重试。"
}

internal class PageAction(private val scope: CoroutineScope) {
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
        private set
    fun run(block: suspend () -> Unit) {
        if (busy) return
        busy = true
        error = ""
        scope.launch {
            try { block() }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { error = failure(e) }
            finally { busy = false }
        }
    }
}
@Composable internal fun rememberAction(): PageAction {
    val scope = rememberCoroutineScope()
    return remember(scope) { PageAction(scope) }
}

@Composable internal fun <T : Any> Loaded(vararg identity: Any?, load: suspend () -> T, content: @Composable (T) -> Unit) {
    key(identity.toList()) {
        var value by remember { mutableStateOf<T?>(null) }
        var error by remember { mutableStateOf("") }
        var retry by remember { mutableIntStateOf(0) }
        LaunchedEffect(retry) {
            error = ""
            try { value = load() }
            catch (e: CancellationException) { throw e }
            catch (e: Exception) { error = failure(e) }
        }
        val result = value
        when {
            result != null -> content(result)
            error.isNotEmpty() -> Column { Text(error); TextButton({ retry++ }) { Text("重试") } }
            else -> LinearProgressIndicator(Modifier.fillMaxWidth().padding(vertical = 8.dp))
        }
    }
}
