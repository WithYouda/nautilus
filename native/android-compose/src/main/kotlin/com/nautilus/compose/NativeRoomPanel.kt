package com.nautilus.compose

import androidx.compose.runtime.*
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.google.gson.JsonObject
import com.google.gson.JsonPrimitive
import com.nautilus.compose.data.*
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.*
import com.nautilus.compose.theme.NautilusTheme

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
fun NativeRoomPanel(request: NativeRoomRequest, host: HostSessionPort, navigation: HostNavigationPort,
                    drafts: HostDraftPort, clipboard: HostClipboardPort, voice: HostVoicePort, files: HostFilePort,
                    browser: HostBrowserPort, export: HostExportPort) {
    val session by host.session.collectAsState()
    val gateway = remember(host, session.generation) { GatewayRuntimeClient(host) }
    key(request, gateway) {
        val history = remember { mutableStateListOf<RoomDestination>() }
        var current by remember { mutableStateOf(RoomDestination(request)) }
        var changed by remember { mutableStateOf(false) }
        key(current) {
            val scope = rememberCoroutineScope()
            val source = remember { DestinationGateway(gateway, current.messageId) }
            val model = remember { StudyRoomViewModel(current.request, source, host, drafts, scope) }
            LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { model.flushDraft() }
            fun leave() {
                model.flushDraft()
                changed = changed || model.state.value.changed
            }
            fun close() {
                leave()
                if (history.isEmpty()) navigation.closeNativeRoom(changed)
                else current = history.removeAt(history.lastIndex)
            }
            fun navigate(id: String, message: String?, returnMessage: String?) {
                val old = model.state.value
                leave()
                changed = true
                val next = current.request.copy(conversationId = id, title = null, newConversation = false, initialDraft = null)
                val previous = history.indexOfLast { it.request.conversationId == id }
                if (previous >= 0) {
                    while (history.size > previous) history.removeAt(history.lastIndex)
                } else if (old.id != id) {
                    history.add(RoomDestination(current.request.copy(conversationId = old.id, title = old.title,
                        newConversation = false, initialDraft = null), returnMessage ?: current.messageId))
                }
                current = RoomDestination(next, message)
            }
            val full = {
                leave()
                val id = model.state.value.id
                navigation.openInWebRoom(id, source.detail?.conversation?.scope ?: current.request.scope, current.request.targetId, id == null)
            }
            NautilusTheme(session.isNight) {
                CompositionLocalProvider(LocalGateway provides gateway, LocalHost provides host, LocalBrowser provides browser,
                    LocalExport provides export, LocalClipboard provides clipboard, LocalVoice provides voice, LocalFiles provides files,
                    LocalPreviews provides remember { PagePreviews(gateway, scope) }, LocalPrivateLoader provides privateLoader(host, session),
                    LocalPictureRoom provides model) {
                    StudyRoomScreen(model, session, source.detail, current.messageId, ::navigate, ::close, full) {
                        clipboard.copyText("学习室", it)
                    }
                }
            }
        }
    }
}
