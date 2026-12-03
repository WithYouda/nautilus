package com.nautilus.compose.room

import androidx.lifecycle.ViewModel
import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.data.*
import com.nautilus.compose.ports.*
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.sync.withLock

internal fun JsonObject.stringOrNull(key: String) = get(key)?.takeIf { it.isJsonPrimitive }?.asString
internal fun JsonObject.obj(key: String) = get(key)?.takeIf { it.isJsonObject }?.asJsonObject
internal val RoomMessage.showsActions get() = role == "assistant" && status != "streaming"

internal data class RoomState(
    val id: String?, val title: String, val draft: String, val messages: List<RoomMessage> = emptyList(),
    val selectionState: JsonObject? = null, val attachments: Map<String,String> = emptyMap(),
    val unselectedAttachments: Set<String> = emptySet(),
    val ready: Boolean = false, val busy: Boolean = false, val runId: String? = null,
    val pendingInWeb: Boolean = false, val pinTurnNonce: Int = 0, val changed: Boolean = false, val error: String? = null,
)

private fun pathTo(messages: List<RoomMessage>, leaf: String?): List<RoomMessage> {
    val byId = messages.associateBy { it.id }
    val path = mutableListOf<RoomMessage>()
    val seen = mutableSetOf<String>()
    var node = byId[leaf] ?: messages.lastOrNull()
    while (node != null && seen.add(node.id)) {
        path.add(node)
        node = byId[node.fields.stringOrNull("parent_message_id")]
    }
    return path.asReversed()
}

internal class StudyRoomViewModel(
    private val request: NativeRoomRequest, private val gateway: RoomGateway, private val host: HostSessionPort,
    private val drafts: HostDraftPort, private val scope: CoroutineScope,
    private val storageDispatcher: CoroutineDispatcher = Dispatchers.IO,
) : ViewModel(scope) {
    private val identity = host.session.value
    private val initialId = request.conversationId.takeUnless { request.newConversation }
    private fun draftKey(id: String?): String {
        val key = JsonArray().apply {
            add(identity.ownerId)
            if (id != null) { add("conversation"); add(id) }
            else { add("entry"); add(false); add(request.scope); add(request.targetId); add(com.google.gson.JsonNull.INSTANCE) }
        }
        return "nautilus.device-draft:$key"
    }
    private fun document(key: String) = runCatching {
        JsonParser.parseString(drafts.readDraft(key) ?: "null").asJsonObject
    }.getOrElse { JsonObject() }
    private val stored = document(draftKey(initialId))
    private val mutable = MutableStateFlow(RoomState(initialId, request.title ?: "学习室",
        stored.stringOrNull("text") ?: request.initialDraft.orEmpty(), ready = initialId == null))
    val state = mutable.asStateFlow()
    private val now get() = mutable.value
    private var selection: JsonObject?
        get() = now.selectionState
        set(value) { mutable.value = now.copy(selectionState = value) }

    fun selected(value: JsonObject) { mutable.value = now.copy(selectionState = value, changed = true) }
    fun markChanged() { mutable.value = now.copy(changed = true) }
    private fun attachmentKey(id: String) = "nautilus.device-draft:" + listOf(identity.ownerId.orEmpty(),"attachments-conversation",id).jsonArray()
    private fun persistAttachments(id: String, ids: Set<String>, unselected: Set<String>) = host.withCurrent(identity) {
        val key = attachmentKey(id)
        val data = document(key)
        data.add("ids",ids.filterNot(unselected::contains).jsonArray())
        data.add("unselected",unselected.jsonArray())
        if (!drafts.writeDraft(key,if (ids.isEmpty() && unselected.isEmpty()) "null" else data.toString()))
            throw IOException("附件草稿保存失败")
    }
    fun attachment(id: String, title: String?, pending: Boolean = false) {
        val items = if (title == null) now.attachments - id else now.attachments + (id to title)
        val unselected = if (pending) now.unselectedAttachments + id else now.unselectedAttachments - id
        now.id?.let { persistAttachments(it,items.keys,unselected) }
        mutable.value = now.copy(attachments = items,unselectedAttachments = unselected)
    }
    private val creation = kotlinx.coroutines.sync.Mutex()
    suspend fun ensureId(): String = creation.withLock {
        now.id ?: gateway.createConversation(request.scope, request.targetId).conversation.let {
            mutable.value = now.copy(id = it.id, title = it.title, changed = true)
            draftVersion++
            if (storeText(draftKey(it.id), now.draft)) storeText(draftKey(null), "")
            it.id
        }
    }
    private var operation: Job? = null
    private var draftWrite: Job? = null
    @Volatile private var draftVersion = 0L
    private var cancelJob: Job? = null
    private var stopWhenAccepted = false
    private var retryAction: () -> Unit = ::refresh

    init {
        if (initialId != null) refresh()
        if (stored.stringOrNull("text") == null && !request.initialDraft.isNullOrEmpty()) flushDraft()
    }

    private fun fail(text: String, retry: () -> Unit) {
        interruptedDraft = null
        mutable.value = now.copy(error = text)
        retryAction = retry
    }
    fun retry() {
        val action = retryAction
        mutable.value = now.copy(error = null)
        action()
    }

    private fun storeText(key: String, value: String): Boolean = host.withCurrent(identity) {
        val doc = document(key)
        doc.addProperty("text", value)
        drafts.writeDraft(key, if (value.isEmpty() && doc.size() == 1) "null" else doc.toString())
    }
    fun edit(text: String) {
        mutable.value = now.copy(draft = text)
        draftWrite?.cancel()
        val version = ++draftVersion
        val key = draftKey(now.id)
        draftWrite = scope.launch {
            delay(180)
            val saved = withContext(storageDispatcher) {
                host.withCurrent(identity) { version != draftVersion || storeText(key, text) }
            }
            if (!saved && version == draftVersion) fail("草稿暂时无法保存。", ::flushDraft)
        }
    }
    fun flushDraft() {
        draftVersion++
        draftWrite?.cancel()
        if (!host.session.value.sameIdentity(identity)) return
        if (!storeText(draftKey(now.id), now.draft)) fail("草稿暂时无法保存。", ::flushDraft)
    }
    fun refresh() {
        if (now.busy && now.runId == null && now.error == null) return
        val id = now.id ?: return
        operation?.cancel()
        mutable.value = now.copy(ready = false, error = null)
        operation = scope.launch { guarded(::refresh) { load(id) } }
    }

    private suspend fun guarded(retry: () -> Unit, action: suspend () -> Unit) {
        try { action() }
        catch (e: CancellationException) { throw e }
        catch (e: Exception) {
            val auth = e is GatewayHttpException && e.status == 401
            fail(if (auth) "学习室连接已失效。" else "暂时无法完成操作，请重试。",
                if (auth) host::requestRecovery else retry)
        }
    }

    private suspend fun load(id: String) {
        val detail = gateway.getConversation(id)
        selection = gateway.getSelection(id)
        val key = draftKey(id)
        val doc = document(key)
        val pending = doc.obj("pending")
        val confirmed = pending != null && detail.messages.any { it.fields.stringOrNull("client_message_id") == pending.stringOrNull("clientMessageId") }
        if (confirmed) {
            if (doc["clearOnAccept"]?.asBoolean == true && now.draft.trim() == doc.stringOrNull("pendingText"))
                mutable.value = now.copy(draft = "")
        }
        val attachmentDoc = document(attachmentKey(id))
        val savedIds = attachmentDoc.strings("ids")
        val acceptedIds = if (confirmed) pending?.strings("attachmentVersionIds").orEmpty() else emptyList()
        val enabled = selection?.obj("source_scope")?.strings("version_ids").orEmpty()
        val waiting = attachmentDoc.strings("unselected").filterNot { it in acceptedIds }.toSet()
        val retained = savedIds.filter { it !in acceptedIds && it in enabled }.toSet() + waiting
        val unselected = waiting.filterNot { it in enabled }.toSet()
        if (acceptedIds.isNotEmpty() || unselected != waiting) persistAttachments(id,retained,unselected)
        if (confirmed) finishPending(key)
        val unresolved = pending != null && !confirmed
        val run = detail.activeRun
        mutable.value = now.copy(id = id, title = detail.conversation.title, ready = true, unselectedAttachments = unselected, attachments = retained.associateWith { now.attachments[it] ?: "附件" },
            messages = pathTo(detail.messages, run?.fields?.stringOrNull("response_message_id") ?: selection?.stringOrNull("leaf_id")),
            busy = run != null, runId = run?.id, pendingInWeb = unresolved,
            error = if (unresolved) "上次发送尚未确认，请在完整版中继续。" else null)
        if (run != null) follow(id, run)
        else {
            val draft = interruptedDraft
            interruptedDraft = null
            if (draft != null && draft == now.draft && !unresolved) send()
        }
    }

    private fun finishPending(key: String): Unit = host.withCurrent(identity) {
        draftVersion++
        val doc = document(key)
        for (field in listOf("pending", "pendingText", "clearOnAccept")) doc.remove(field)
        doc.addProperty("text", now.draft)
        if (!drafts.writeDraft(key, if (now.draft.isEmpty() && doc.size() == 1) "null" else doc.toString()))
            fail("草稿暂时无法保存。") { finishPending(key) }
    }

    fun send() = submit(now.draft.trim(), null)
    fun regenerate() {
        val answer = now.messages.lastOrNull()?.takeIf { it.showsActions } ?: return
        val question = now.messages.find { it.id == answer.fields.stringOrNull("parent_message_id") } ?: return
        submit(question.content, answer.id)
    }

    private fun submit(content: String, answer: String?) {
        if (content.isBlank() || now.unselectedAttachments.isNotEmpty() || !now.ready || now.busy || now.error != null) return
        stopWhenAccepted = false
        val before = now.messages
        val token = UUID.randomUUID().toString()
        val user = RoomMessage(token, "user", content, "", "complete", JsonObject())
        val pending = RoomMessage("$token-answer", "assistant", "", "", "streaming", JsonObject())
        val optimistic = if (answer == null) before + user + pending else before.dropLast(1) + pending
        val originalDraft = now.draft
        draftWrite?.cancel()
        flushDraft()
        val queued = now.copy(messages = optimistic, draft = originalDraft,
            pinTurnNonce = now.pinTurnNonce + if (answer == null) 1 else 0, busy = true, changed = true)
        mutable.value = queued
        var frozenSelection: JsonObject? = null
        fun transmit() {
            mutable.value = now.copy(error = null, busy = true, messages = optimistic)
            operation = scope.launch {
                var accepted = false
                guarded({ if (accepted) refresh() else transmit() }) {
                    val id = ensureId()
                    val sendState = frozenSelection ?: (queued.selectionState ?: gateway.getSelection(id)).deepCopy().apply {
                        if (obj("search_override") == null) add("search_override",gateway.defaultSearch())
                        if (answer == null && queued.attachments.isNotEmpty())
                            add("attachment_version_ids", JsonArray().apply { queued.attachments.keys.forEach { add(it) } })
                    }
                    frozenSelection = sendState
                    val key = draftKey(id)
                    val pending = JsonObject().apply {
                        addProperty("conversationId", id)
                        addProperty("contextScope", request.scope)
                        addProperty("targetId", request.targetId)
                        addProperty("clientMessageId", token)
                        if (answer != null) addProperty("regenerateMessageId", answer)
                        else sendState.get("leaf_id")?.let { add("parentMessageId", it) }
                        sendState.get("attachment_version_ids")?.let { add("attachmentVersionIds", it) }
                        sendState.get("source_scope")?.let { add("sourceScope", it) }
                        sendState.get("search_override")?.let { add("search", it) }
                    }
                    host.withCurrent(identity) {
                        draftVersion++
                        val doc = document(key)
                        doc.add("pending", pending)
                        doc.addProperty("pendingText", content)
                        doc.addProperty("clearOnAccept", answer == null)
                        doc.addProperty("text", now.draft)
                        if (!drafts.writeDraft(key, doc.toString())) throw IOException("Draft write failed")
                    }
                    try {
                        val result = gateway.sendMessage(id, content, token, true, answer, sendState)
                        accepted = true
                        val run = result.run
                        mutable.value = now.copy(messages = pathTo(result.messages, run.fields.stringOrNull("response_message_id")),
                            runId = run.id, attachments = if (answer == null) emptyMap() else now.attachments, draft = if (answer == null && now.draft == originalDraft) "" else now.draft)
                        if (answer == null && queued.attachments.isNotEmpty()) persistAttachments(id,emptySet(),emptySet())
                        finishPending(key)
                        if (stopWhenAccepted) stopGeneration()
                        follow(id, run)
                    } catch (e: GatewayHttpException) {
                        if (!accepted && e.status in listOf(400, 409, 422)) {
                            mutable.value = now.copy(messages = before, busy = false)
                            finishPending(key)
                            fail("消息未发送，请刷新对话后再试。", ::refresh)
                        } else throw e
                    }
                }
            }
        }
        transmit()
    }

    private var interruptedDraft: String? = null

    fun interruptAndSend() {
        if (now.runId == null || now.draft.isBlank() || !now.busy || now.error != null) return
        interruptedDraft = now.draft
        stopGeneration()
    }

    fun stopGeneration() {
        val run = now.runId ?: run {
            stopWhenAccepted = now.busy
            return
        }
        if (cancelJob?.isActive == true) return
        cancelJob = scope.launch {
            guarded(::stopGeneration) {
                gateway.cancelRun(run)
                if (now.runId == run) refresh()
            }
        }
    }

    private suspend fun follow(id: String, run: RoomRun) {
        val target = run.fields.stringOrNull("response_message_id") ?: now.messages.lastOrNull()?.id ?: error("Missing reply")
        var message = now.messages.first { it.id == target }
        val content = StringBuilder(message.content)
        val reasoning = StringBuilder(message.reasoningContent)
        var dirty = false
        var terminal = false
        fun snapshot(s: RunState) {
            content.setLength(0); content.append(s.content)
            reasoning.setLength(0); reasoning.append(s.reasoningContent)
            s.fields.obj("generation_trace")?.let { trace ->
                message = message.copy(fields = message.fields.deepCopy().apply { add("generation_trace", trace) })
            }
        }
        fun publish() {
            if (!dirty) return
            dirty = false
            message = message.copy(content = content.toString(), reasoningContent = reasoning.toString())
            mutable.value = now.copy(messages = now.messages.map { if (it.id == target) message else it })
        }
        coroutineScope {
            var painter: Job? = null
            try {
                gateway.streamRunEvents(run.id).transformWhile {
                    emit(it)
                    it !is RunEvent.Done && it !is RunEvent.Error
                }.collect { event ->
                    when (event) {
                        is RunEvent.Start -> snapshot(event.state)
                        is RunEvent.Delta -> (if (event.kind == RunEvent.Kind.CONTENT) content else reasoning).append(event.text)
                        is RunEvent.Search -> message = message.copy(fields = message.fields.deepCopy().apply { add("search_trace", event.trace) })
                        is RunEvent.Process -> message = message.copy(fields = message.fields.deepCopy().apply { add("generation_trace", event.trace) })
                        is RunEvent.Done -> { snapshot(event.state); terminal = true }
                        is RunEvent.Error -> { snapshot(event.state); terminal = true }
                        else -> return@collect
                    }
                    dirty = true
                    if (painter?.isActive != true) painter = launch { delay(32); publish() }
                }
            } finally { painter?.cancel(); publish() }
        }
        if (!terminal) throw IOException("Stream interrupted")
        load(id)
    }
}
