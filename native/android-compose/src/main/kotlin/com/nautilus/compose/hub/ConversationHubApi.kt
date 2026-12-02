package com.nautilus.compose.hub

import com.google.gson.Gson
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.annotations.SerializedName
import com.nautilus.compose.data.GatewayRuntimeClient

data class HubRow(
    val id: String, val source: String, val title: String, val kind: String,
    val collection: String, val status: String,
    @SerializedName("created_at") val createdAt: String,
    @SerializedName("last_at") val lastAt: String,
    @SerializedName("category_id") val categoryId: String?,
    val pinned: Boolean, val rank: Int?,
    @Transient val confirmedPurgeDigest: String? = null,
) {
    val key get() = "$source:$id"
}

data class HubCategory(val id: String, val name: String)
data class HubFilters(
    val categories: List<String> = emptyList(), val types: List<String> = emptyList(),
    val days: Int = 0, val sort: String = "recent",
)
data class HubList(val items: List<HubRow>, val categories: List<HubCategory>, val filters: HubFilters?)

data class HubDestination(val scope: String, @SerializedName("target_id") val targetId: String?)
data class HubPurgeScope(val enabled: Boolean, val digest: String?,
                         @SerializedName("target_devices") val targetDevices: List<String>?)

class ConversationHubApi(private val gateway: GatewayRuntimeClient) {
    private val gson = Gson()
    private suspend fun request(vararg segments: String, method: String = "GET", body: JsonObject? = null,
                                headers: Map<String, String> = emptyMap()) =
        gateway.exchange("learning/home/conversation-hub", *segments, method = method, json = body, headers = headers)

    suspend fun list(): HubList = gson.fromJson(request(), HubList::class.java)
    suspend fun destination(row: HubRow): HubDestination {
        if (row.kind in listOf("coach", "discussion")) return HubDestination(row.kind, null)
        return gson.fromJson(gateway.exchange("learning/home", "resume", row.id), HubDestination::class.java)
    }
    suspend fun purgeScope(row: HubRow): HubPurgeScope {
        val kind = when {
            row.source == "discussion" -> "question_discussion"
            row.kind == "coach" -> "coach_conversation"
            else -> "ordinary_conversation"
        }
        return gson.fromJson(gateway.exchange("sync", "purges", kind, row.id, "preview"), HubPurgeScope::class.java)
    }
    suspend fun saveCategory(name: String, id: String? = null): String {
        val body = JsonObject().apply { addProperty("name", name.trim()) }
        val response = if (id == null) request("categories", method = "POST", body = body)
            else request("categories", id, method = "PATCH", body = body)
        return response.asJsonObject["id"].asString
    }
    suspend fun deleteCategory(id: String) { request("categories", id, method = "DELETE") }
    suspend fun filters(value: HubFilters) { request("filters", method = "PUT", body = gson.toJsonTree(value).asJsonObject) }
    suspend fun order(rows: List<HubRow>) {
        val refs = rows.map { mapOf("source" to it.source, "id" to it.id) }
        request("order", method = "PUT", body = JsonObject().apply { add("items", gson.toJsonTree(refs)) })
    }
    suspend fun organize(row: HubRow, operation: String, value: Any?) {
        request(row.source, row.id, method = "PATCH", body = JsonObject().apply {
            addProperty("operation", operation)
            add("value", if (value == null) JsonNull.INSTANCE else gson.toJsonTree(value))
        })
    }
    suspend fun move(row: HubRow, action: String) {
        request(row.source, row.id, "move", method = "POST", body = JsonObject().apply { addProperty("action", action) })
    }
    suspend fun purge(row: HubRow): String {
        require(row.collection == "trash")
        return request(row.source, row.id, "purge", method = "POST",
            headers = row.confirmedPurgeDigest?.let { mapOf("X-Nautilus-Purge-Scope" to it) }.orEmpty(),
            body = JsonObject().apply { addProperty("confirm", true) }).asJsonObject["status"].asString
    }
}
