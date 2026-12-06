package com.nautilus.compose

import com.nautilus.compose.theme.LocalStudyReadingStyle
import com.nautilus.compose.theme.readingStyle
import androidx.compose.runtime.*
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.google.gson.JsonObject
import com.google.gson.JsonPrimitive
import com.nautilus.compose.data.*
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.*
import androidx.compose.runtime.saveable.rememberSaveableStateHolder

internal val LocalExport = staticCompositionLocalOf<HostExportPort> { error("Missing export port") }
internal val LocalClipboard = staticCompositionLocalOf<HostClipboardPort> { error("Missing clipboard") }

private data class RoomDestination(val request: NativeRoomRequest, val messageId: String? = null)

// Share the room's existing detail read with the origin banner. When a source is on
// another answer path, select that path before the model restores the visible turns.
private class DestinationGateway(private val client: GatewayRuntimeClient, private var target: String?) : RoomGateway by client {
    var detail by mutableStateOf<ConversationDetail?>(null)
        private set

    override suspend fun getConversation(id: String) = client.getConversation(id).also { detail = it }

    override suspend fun getSelection(id: String): JsonObject {
        val selection = client.getSelection(id)
        val message = target ?: return selection
        val messages = detail?.messages.orEmpty().associateBy { it.id }
        if (message !in messages) return selection
        val leaf = detail?.activeRun?.fields?.stringOrNull("response_message_id")
            ?: selection.stringOrNull("leaf_id") ?: detail?.messages?.lastOrNull()?.id
        var cursor = leaf
        val seen = mutableSetOf<String>()
        while (cursor != null && seen.add(cursor)) {
            if (cursor == message) { target = null; return selection }
            cursor = messages[cursor]?.fields?.stringOrNull("parent_message_id")
        }
        if (detail?.activeRun != null) return selection
        val selectedLeaf = selection.obj("paths")?.stringOrNull(message) ?: message
        return StudyRoomTools(client).selection(id, "leaf_id", JsonPrimitive(selectedLeaf), selection).also { target = null }
    }
}

@Composable
internal fun NativeRoomPanel(request: NativeRoomRequest, initialMessage: String?, gateway: GatewayRuntimeClient,
                             host: HostSessionPort, drafts: HostDraftPort, session: HostSessionSnapshot,
                             onToggleImmersive: (Boolean) -> Unit, visible: Boolean, onRoomRequest: (NativeRoomRequest) -> Unit,
                             onSection: (RoomSection) -> Unit, onClose: () -> Unit, openProviders: () -> Unit) {
    key(request, gateway) {
        val history = remember { mutableStateListOf<RoomDestination>() }
        var current by remember { mutableStateOf(RoomDestination(request, initialMessage)) }
        key(current) {
            val scope = rememberCoroutineScope()
            val source = remember { DestinationGateway(gateway, current.messageId) }
            val model = remember { StudyRoomViewModel(current.request, source, host, drafts, scope) }
            LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { model.flushDraft() }
            fun close() {
                model.flushDraft()
                if (history.isEmpty()) onClose()
                else current = history.removeAt(history.lastIndex)
            }
            fun navigate(id: String, message: String?, returnMessage: String?) {
                val old = model.state.value
                model.flushDraft()
                val next = current.request.copy(conversationId = id, title = null, newConversation = false, initialDraft = null, learningBrief = null)
                val previous = history.indexOfLast { it.request.conversationId == id }
                if (previous >= 0) {
                    while (history.size > previous) history.removeAt(history.lastIndex)
                } else if (old.id != id) {
                    history.add(RoomDestination(current.request.copy(conversationId = old.id, title = old.title,
                        newConversation = false, initialDraft = null), returnMessage ?: current.messageId))
                }
                current = RoomDestination(next, message)
            }
            val holder = rememberSaveableStateHolder()
            if (visible) holder.SaveableStateProvider("room") {
                val clipboard = LocalClipboard.current
                CompositionLocalProvider(LocalStudyReadingStyle provides session.readingStyle(), LocalPictureRoom provides model) {
                    com.nautilus.compose.theme.StudyRoomMaterialTheme(com.nautilus.compose.theme.studyRoomMaterial(session)) {
                        StudyRoomScreen(model, session, source.detail, current.messageId, ::navigate, ::close,
                        onToggleImmersive = onToggleImmersive,
                        openProviders = { model.flushDraft(); openProviders() },
                        onRoomRequest = { model.flushDraft(); onRoomRequest(it) },
                        onSection = { model.flushDraft(); onSection(it) },
                        copy = { clipboard.copyText("学习室", it) })
                    }
                }
            }
        }
    }
}
