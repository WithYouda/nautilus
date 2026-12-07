package com.nautilus.compose.room

import com.google.gson.*
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.PickedFile

internal fun JsonObject.rows(key: String) = get(key)?.takeIf { it.isJsonArray }?.asJsonArray
    ?.filter { it.isJsonObject }?.map { it.asJsonObject }.orEmpty()
internal fun JsonObject.strings(key: String) = get(key)?.takeIf { it.isJsonArray }?.asJsonArray
    ?.filter { it.isJsonPrimitive }?.map { it.asString }.orEmpty()
internal fun Iterable<String>.jsonArray() = JsonArray().also { a -> forEach { a.add(it) } }
internal fun fields(vararg entries: Pair<String,String?>) = JsonObject().apply { entries.forEach { (k,v) -> addProperty(k,v) } }

internal class StudyRoomTools(val gateway: GatewayRuntimeClient) {
    suspend fun config(id: String?) = gateway.exchange("model-config",if (id == null) "global" else "conversation",id ?: "default").asJsonObject
    suspend fun providers() = gateway.exchange("ai","providers").asJsonArray.map { it.asJsonObject }
    suspend fun model(id: String, provider: String?, model: String?, snapshot: JsonObject) {
        val override = snapshot.getAsJsonObject("override").deepCopy().apply {
            add("model", if (provider != null && model != null) fields("provider_profile_id" to provider,"provider_model_id" to model) else JsonNull.INSTANCE)
            add("reasoning",JsonNull.INSTANCE)
            add("reasoning_model",JsonNull.INSTANCE)
        }
        gateway.exchange("model-config","conversation",id,method = "PUT",json = JsonObject().apply {
            add("override",override)
            add("expected_revision",snapshot["revision"])
        })
    }
    suspend fun reasoning(id: String, config: JsonObject, choice: JsonObject, asDefault: Boolean) {
        val effective = config.getAsJsonObject("effective")
        val provider = effective["provider_profile_id"].asString
        val model = effective["provider_model_id"].asString
        if (asDefault && choice.stringOrNull("mode") != "default") {
            val path = arrayOf("providers",provider,"models",model,"reasoning-support")
            val support = gateway.exchange("ai",*path).asJsonObject
            val body = fields("expected_revision" to support["revision"].asString,
                "profile_id" to support.stringOrNull("configured_profile_id")).apply { add("default_choice", choice) }
            gateway.exchange("ai",*path,method = "PUT",json = body)
            if (config.obj("sources")?.obj("reasoning")?.stringOrNull("kind") == "conversation") {
                val fresh = config(id)
                val target = fresh.obj("effective")
                if (target?.stringOrNull("provider_profile_id") == provider && target.stringOrNull("provider_model_id") == model &&
                    fresh.obj("override")?.get("reasoning") == config.obj("override")?.get("reasoning")) {
                    saveConversationReasoning(id, fresh, fields("mode" to "default"))
                }
            }
        } else {
            saveConversationReasoning(id, config, choice)
        }
    }

    private suspend fun saveConversationReasoning(id: String, config: JsonObject, choice: JsonObject) {
        val effective = config.getAsJsonObject("effective")
        val override = config.getAsJsonObject("override").deepCopy().apply {
            add("reasoning", choice)
            add("reasoning_model", fields("provider_profile_id" to effective.stringOrNull("provider_profile_id"),
                "provider_model_id" to effective.stringOrNull("provider_model_id")))
        }
        gateway.exchange("model-config", "conversation", id, method = "PUT",
            json = fields("expected_revision" to config["revision"].asString).apply { add("override", override) })
    }
    suspend fun selection(id: String, field: String, value: JsonElement, current: JsonObject): JsonObject {
        val body = JsonObject()
        listOf("leaf_id","paths","source_scope","search_override").forEach { body.add(it,current[it]) }
        body.add(field,value)
        body.add("expected_revision",current["revision"])
        return gateway.exchange("conversation-state","conversation",id,method = "PUT",json = body).asJsonObject
    }
    suspend fun materials(id: String) = gateway.exchange("materials","conversation",id).asJsonObject.rows("versions")
        .filter { it.stringOrNull("purged_at") == null }
    suspend fun upload(id: String,file: PickedFile) =
        gateway.exchange("materials","conversation",id,"upload",method = "POST",file = file).asJsonObject
    suspend fun questions(id: String) =
        gateway.exchange("study-questions",query = mapOf("kind" to "conversation","scope_id" to id)).asJsonObject.rows("items")
    suspend fun answer(id: String,choices: List<String>,text: String) {
        gateway.exchange("study-questions",id,"answer",method = "POST",
            json = fields("text" to text.trim()).apply { add("selections",choices.jsonArray()) })
    }
}

internal fun materialScope(snapshot: JsonObject, version: String, enabled: Boolean): JsonObject {
    val scope = snapshot.getAsJsonObject("source_scope").deepCopy()
    val ids = scope.strings("version_ids").toMutableSet()
    if (enabled) ids.add(version) else ids.remove(version)
    scope.add("version_ids",ids.jsonArray())
    if (scope.has("image_version_ids")) scope.add("image_version_ids",scope.strings("image_version_ids").filter(ids::contains).jsonArray())
    val mode = when {
        ids.isEmpty() && scope.obj("knowledge_base") == null -> "unspecified"
        scope.stringOrNull("mode") == "unspecified" -> "reference"
        else -> scope.stringOrNull("mode")
    }
    scope.addProperty("mode",mode)
    return scope
}

internal fun reasoningLabel(choice: JsonObject?): String = when(choice?.stringOrNull("mode")) {
    "off" -> "关闭"
    "on" -> "开启"
    "budget" -> (choice.stringOrNull("budget_tokens") ?: "—") + " Token"
    "effort" -> when(val effort = choice.stringOrNull("effort")) {
        "minimal" -> "极低"; "low" -> "低"; "medium" -> "中等"; "high" -> "高"; "xhigh" -> "极高"; "max" -> "最高"; else -> effort ?: "—"
    }
    else -> "模型默认"
}
