package com.nautilus.compose

import androidx.compose.runtime.*
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.*
import com.nautilus.compose.theme.NautilusTheme

@Composable
fun NativeRoomPanel(request: NativeRoomRequest, host: HostSessionPort, navigation: HostNavigationPort,
                    drafts: HostDraftPort, clipboard: HostClipboardPort, voice: HostVoicePort, files: HostFilePort, browser: HostBrowserPort) {
    val session by host.session.collectAsState()
    val scope = rememberCoroutineScope()
    val gateway = remember(host, session.generation) { GatewayRuntimeClient(host) }
    val model = remember(request, session.generation) {
        StudyRoomViewModel(request, gateway, host, drafts, scope)
    }
    LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { model.flushDraft() }
    val close = { model.flushDraft(); navigation.closeNativeRoom(model.state.value.changed) }
    val full = {
        model.flushDraft()
        val id = model.state.value.id
        navigation.openInWebRoom(id, request.scope, request.targetId, id == null)
    }
    NautilusTheme(session.isNight) {
        CompositionLocalProvider(LocalGateway provides gateway, LocalHost provides host, LocalBrowser provides browser,
            LocalPreviews provides remember(gateway,scope) { PagePreviews(gateway,scope) }, LocalVoice provides voice, LocalFiles provides files, LocalPrivateLoader provides privateLoader(host,session)) {
            StudyRoomScreen(model, session, close, full) { clipboard.copyText("学习室", it) }
        }
    }
}
