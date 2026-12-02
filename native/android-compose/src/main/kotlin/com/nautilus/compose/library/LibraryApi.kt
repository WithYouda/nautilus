package com.nautilus.compose.library

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.plans.*
import com.nautilus.compose.room.*
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope

internal val recordFilters = listOf("全部","进行中","待核验","已完成","已归档")
internal val materialFilters = listOf("全部","图片","文本笔记")

internal fun materialType(m: JsonObject): String {
    val mime = m.obj("original")?.stringOrNull("media_type")
    if (mime != null) return if (mime.startsWith("image/")) "图片" else "文本笔记"
    // Android's local projection can return the saved upload metadata without an original object.
    val metadata = m.obj("provenance") ?: m.stringOrNull("provenance_json")?.let {
        runCatching { JsonParser.parseString(it).asJsonObject }.getOrNull()
    }
    return if (metadata?.text("input_kind") == "image") "图片" else "文本笔记"
}

internal fun filterMaterials(items: List<JsonObject>, query: String, type: String): List<JsonObject> {
    val term = query.trim()
    return items.filter { item ->
        (type == "全部" || type == materialType(item)) && listOf(item.text("title"),item.text("content"),
            item.obj("original")?.text("filename").orEmpty()).any { it.contains(term, ignoreCase = true) }
    }
}

internal fun recordLabel(record: JsonObject, pending: Set<String>, archived: Set<String>) = when {
    record.id in archived || record.text("status") == "archived" -> "已归档"
    record.text("status") in listOf("completed","passed") -> "已完成"
    record.text("status") == "cancelled" -> "已取消"
    record.id in pending || record.text("status") == "submitted" -> "待核验"
    record.text("status") == "ready" -> "待开始"
    record.text("status") == "paused" -> "已暂停"
    else -> "进行中"
}
internal data class Records(val items: List<JsonObject>, val pending: Set<String>, val archived: Set<String>) {
    fun label(row: JsonObject) = recordLabel(row, pending, archived)
    fun filtered(filter: String) = items.filter { filter == "全部" || label(it) == filter }
}
internal class LibraryApi(val gateway: GatewayRuntimeClient) {
    suspend fun read(vararg path: String, query: Map<String,String> = emptyMap()) =
        gateway.exchange("learning", *path, query = query).asJsonObject
    suspend fun post(vararg path: String, body: JsonObject) =
        gateway.exchange("learning", *path, method = "POST", json = body).asJsonObject

    suspend fun records(): Records = coroutineScope {
        val items = gateway.exchange("learning","records").asJsonArray.map { it.asJsonObject }
        if (items.isEmpty()) return@coroutineScope Records(emptyList(),emptySet(),emptySet())
        val state = async { read("state") }
        val verifications = async {
            if (items.none { (it["verification_count"]?.asInt ?: 0) > 0 }) emptyList()
            else gateway.exchange("learning","verifications").asJsonArray.map { it.asJsonObject }
        }
        val facts = state.await()
        val goals = facts.rows("goals").filter { it.text("status") == "archived" }.map { it.id }.toSet()
        val plans = facts.rows("plans").filter { it.text("goal_id") in goals || it.text("status") == "archived" }.map { it.id }.toSet()
        val actions = facts.rows("action_links").filter { it.text("plan_id") in plans }.map { it.text("action_id") }.toSet()
        val pending = verifications.await().filter { it["verification_purged"]?.asBoolean != true && it["content_purged"]?.asBoolean != true &&
            it.text("status") in listOf("submitted","ready") && it.obj("result") == null }.map { it.text("delegation_id") }.toSet()
        Records(items, pending, items.filter { it.text("action_id") in actions }.map { it.id }.toSet())
    }
    suspend fun materials() = gateway.exchange("materials","library").asJsonObject
    suspend fun purgeScope(id: String) = gateway.exchange("sync","purges","material",id,"preview").asJsonObject
    suspend fun remove(id: String, purge: Boolean, digest: String?) =
        gateway.exchange("materials","library",id, if (purge) "purge" else "remove", method = "POST", json = JsonObject(),
            headers = digest?.let { mapOf("X-Nautilus-Purge-Scope" to it) }.orEmpty()).asJsonObject
}
