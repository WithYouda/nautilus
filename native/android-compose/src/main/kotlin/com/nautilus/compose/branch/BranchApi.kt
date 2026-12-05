package com.nautilus.compose.branch

import com.google.gson.Gson
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.annotations.SerializedName
import com.nautilus.compose.data.ConversationDetail
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.data.detail
import com.nautilus.compose.room.StudyRoomTools

data class BranchSource(val id: String, @SerializedName("source_id") val sourceId: String,
                        val title: String, val available: Boolean)
data class BranchNode(val id: String, val title: String, val available: Boolean,
                      @SerializedName("parent_id") val parentId: String? = null,
                      @SerializedName("source_id") val sourceId: String? = null,
                      @SerializedName("source_excerpt") val excerpt: String? = null,
                      @SerializedName("merge_sources") val mergeSources: List<BranchSource>? = null)
data class BranchGraph(@SerializedName("current_id") val currentId: String, val nodes: List<BranchNode>)
data class ComparisonTurn(val id: String, @SerializedName("question_id") val questionId: String,
                          val question: String, val answer: String)
data class ComparisonSource(val id: String, @SerializedName("leaf_id") val leafId: String,
                            @SerializedName("last_question") val lastQuestion: String, val turns: List<ComparisonTurn>?)
data class MergeVariant(val id: String, val side: String, val text: String)
data class MergeCard(val id: String, val topic: String, val conflict: Boolean, val variants: List<MergeVariant>)
data class ComparisonPreview(@SerializedName("preview_id") val previewId: String?,
                             @SerializedName("empty_reason") val emptyReason: String?,
                             val sources: List<ComparisonSource>, val cards: List<MergeCard>)
data class MergeSelection(val id: String, val choice: String, val text: String)

internal fun ComparisonSource.original(messageId: String = leafId): ComparisonTurn? =
    turns.orEmpty().find { it.id == messageId || it.questionId == messageId }

internal fun BranchGraph.renamed(id: String, title: String): BranchGraph = copy(nodes = nodes.map { node ->
    node.copy(title = if (node.id == id) title else node.title, mergeSources = node.mergeSources?.map { source ->
        if (source.available && source.id == id) source.copy(title = title) else source
    })
})

internal fun ComparisonPreview.selections(choices: Map<String, MergeSelection>, editing: Set<String> = emptySet()): List<MergeSelection>? {
    if (previewId == null || cards.isEmpty() || editing.isNotEmpty()) return null
    return cards.map { card ->
        if (!card.conflict) {
            MergeSelection(card.id, "auto", card.variants.firstOrNull()?.text ?: return null)
        } else {
            val pick = choices[card.id] ?: return null
            if (pick.id != card.id || pick.text.isBlank() || (pick.choice != "manual" &&
                card.variants.none { it.side == pick.choice && it.text == pick.text })) return null
            pick
        }
    }
}

class BranchApi(private val gateway: GatewayRuntimeClient) {
    private val gson = Gson()
    suspend fun createBranch(conversationId: String, messageId: String, requestKey: String,
                             searchOverride: JsonElement? = null): ConversationDetail {
        val created = gateway.exchange("ai", "conversations", conversationId, "branches", method = "POST", json = JsonObject().apply {
            addProperty("message_id", messageId)
            addProperty("request_key", requestKey)
        }).asJsonObject.detail()
        val id = created.conversation.id
        val selection = gateway.getSelection(id)
        val inherited = created.fields.getAsJsonObject("branch_source_scope")
        if (!selection["initialized"].asBoolean && inherited != null) {
            val initial = selection.deepCopy().apply { add("search_override", searchOverride) }
            StudyRoomTools(gateway).selection(id, "source_scope", inherited, initial)
        }
        return created
    }

    suspend fun getBranchMap(id: String, kind: String = "conversation"): BranchGraph {
        require(kind == "conversation" || kind == "discussion")
        val result = if (kind == "conversation") gateway.exchange("ai", "conversations", id, "branch-map")
            else gateway.exchange("learning", "discussions", id, "branch-map")
        return gson.fromJson(result, BranchGraph::class.java)
    }
    suspend fun renameNode(id: String, title: String, kind: String): String {
        val body = JsonObject().apply { addProperty("title", title.trim()) }
        val saved = when (kind) {
            "conversation" -> gateway.exchange("ai", "conversations", id, method = "PATCH", json = body)
                .asJsonObject.getAsJsonObject("conversation")
            "discussion" -> gateway.exchange("learning", "discussions", id, "title", method = "PATCH", json = body).asJsonObject
            else -> error("Unknown branch kind")
        }
        check(saved["id"].asString == id)
        return saved["title"].asString
    }

    suspend fun previewComparison(leftId: String, rightId: String, initiatorId: String, kind: String = "conversation"): ComparisonPreview =
        gson.fromJson(gateway.exchange("branch-comparisons", kind, leftId, "previews", method = "POST", readTimeoutSeconds = 90L, json = JsonObject().apply {
            addProperty("other_id", rightId); addProperty("initiator_id", initiatorId)
        }), ComparisonPreview::class.java)

    suspend fun confirmComparison(previewId: String, title: String, selected: List<MergeSelection>): String =
        gateway.exchange("branch-comparisons", "confirm", method = "POST", json = JsonObject().apply {
            addProperty("preview_id", previewId); addProperty("title", title.trim()); add("selected", gson.toJsonTree(selected))
        }).asJsonObject["id"].asString
}
