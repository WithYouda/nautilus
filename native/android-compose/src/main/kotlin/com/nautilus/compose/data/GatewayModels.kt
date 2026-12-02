package com.nautilus.compose.data

import com.google.gson.JsonObject
import com.google.gson.JsonParser

/** Retain optional tool, context and version metadata alongside the room's typed fields. */
data class Conversation(val id: String, val title: String, val scope: String, val fields: JsonObject)
data class RoomMessage(val id: String, val role: String, val content: String, val reasoningContent: String,
                       val status: String, val fields: JsonObject)
data class RoomRun(val id: String, val status: String, val fields: JsonObject)
data class ConversationDetail(val conversation: Conversation, val messages: List<RoomMessage>,
                              val activeRun: RoomRun?, val fields: JsonObject)
data class SendResult(val run: RoomRun, val created: Boolean, val messages: List<RoomMessage>)

sealed interface RunEvent {
    data class Start(val state: RunState) : RunEvent
    data class Progress(val runId: String, val progress: JsonObject) : RunEvent
    enum class Kind { CONTENT, REASONING }
    data class Delta(val kind: Kind, val text: String) : RunEvent
    data class Search(val trace: JsonObject, val fields: JsonObject) : RunEvent
    data class Process(val trace: JsonObject, val fields: JsonObject) : RunEvent
    data class Done(val state: RunState) : RunEvent
    data class Error(val state: RunState, val kind: String?, val message: String) : RunEvent
}
data class RunState(val runId: String, val status: String, val messageId: String?, val content: String,
                    val reasoningContent: String, val fields: JsonObject)

private fun JsonObject.string(key: String) = get(key).asString
private fun JsonObject.optionalString(key: String) = get(key)?.takeUnless { it.isJsonNull }?.asString
internal fun JsonObject.run() = RoomRun(string("id"), string("status"), this)
private fun JsonObject.messages() = getAsJsonArray("messages").map {
    with(it.asJsonObject) { RoomMessage(string("id"), string("role"), string("content"),
        string("reasoning_content"), string("status"), this) }
}
internal fun JsonObject.detail(): ConversationDetail {
    val conversation = with(getAsJsonObject("conversation")) {
        Conversation(string("id"), string("title"), string("context_scope"), this)
    }
    return ConversationDetail(conversation, messages(), get("active_run")?.takeUnless { it.isJsonNull }?.asJsonObject?.run(), this)
}
internal fun JsonObject.sent() = SendResult(getAsJsonObject("run").run(), get("created").asBoolean, messages())
private fun JsonObject.state() = RunState(string("run_id"), string("status"), optionalString("message_id"),
    string("content"), string("reasoning_content"), this)

internal fun parseEvent(type: String?, json: String): RunEvent? {
    if (type !in setOf("delta", "start", "progress", "process", "search", "done", "error")) return null
    val data = JsonParser.parseString(json).asJsonObject
    return when (type) {
        "delta" -> RunEvent.Delta(RunEvent.Kind.valueOf(data.string("kind").uppercase()), data.string("text"))
        "start" -> RunEvent.Start(data.state())
        "progress" -> RunEvent.Progress(data.string("run_id"), data.getAsJsonObject("progress"))
        "search" -> RunEvent.Search(data.getAsJsonObject("trace"), data)
        "process" -> RunEvent.Process(data.getAsJsonObject("trace"), data)
        "done" -> RunEvent.Done(data.state())
        "error" -> RunEvent.Error(data.state(), data.optionalString("kind"), data.string("message"))
        else -> null
    }
}
