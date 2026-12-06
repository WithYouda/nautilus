package com.nautilus.compose

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.CutCornerShape
import androidx.compose.material3.*
import com.nautilus.compose.theme.LocalStudyReadingStyle
import com.nautilus.compose.theme.readingStyle
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.branch.BranchMapScreen
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.home.*
import com.nautilus.compose.hub.ConversationHubScreen
import com.nautilus.compose.library.LearningLibraryScreen
import com.nautilus.compose.library.LibraryApi
import com.nautilus.compose.library.RecordDetailScreen
import com.nautilus.compose.plans.LearningPlansScreen
import com.nautilus.compose.plans.Loaded
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.*
import com.nautilus.compose.settings.setRoomImmersiveMode
import com.nautilus.compose.settings.SettingsScreen
import com.nautilus.compose.settings.TransitionKey
import com.nautilus.compose.settings.SettingsTransferHost
import com.nautilus.compose.theme.NautilusTheme
import com.nautilus.compose.theme.LocalNautilusColors
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

private class OpenRoom(val request: NativeRoomRequest, val messageId: String? = null)

// A cold mount has no authenticated session for live reads.
// A cold snapshot needs no authenticated session. Cancel live reads before constructing an HTTP request.
internal fun shellGateway(host: HostSessionPort, ready: Boolean): GatewayRuntimeClient {
    val connection = if (ready) host else object : HostSessionPort by host {
        override val session: StateFlow<HostSessionSnapshot>
            get() = throw CancellationException("Waiting for the local learning service")
    }
    return GatewayRuntimeClient(connection)
}

internal suspend fun openHomeCoach(gateway: GatewayRuntimeClient, requestKey: String): NativeRoomRequest {
    val detail = gateway.exchange("learning/coach", "conversations", method = "POST",
        json = JsonObject().apply { addProperty("request_key", requestKey) }).asJsonObject
    val conversation = detail.getAsJsonObject("conversation")
    return NativeRoomRequest(conversation["id"].asString, conversation["title"].asString,
        conversation["context_scope"].asString, null, false, null)
}

private class HomeIdentity(var previous: HostSessionSnapshot, var epoch: Long = 0)

internal fun resetHomeIdentity(previous: HostSessionSnapshot, next: HostSessionSnapshot) =
    previous.resetEpoch != next.resetEpoch ||
        (previous.ownerId != null && previous.ownerId != next.ownerId) ||
        (previous.profileId != null && previous.profileId != next.profileId)

@Composable
fun NautilusRootApp(
    host: HostSessionPort,
    home: HostHomePort,
    appControl: HostAppControlPort,
    drafts: HostDraftPort,
    clipboard: HostClipboardPort,
    voice: HostVoicePort,
    files: HostFilePort,
    browser: HostBrowserPort,
    export: HostExportPort,
    runtimeReady: Boolean,
    runtimeFailed: Boolean,
) {
    val session by host.session.collectAsState()
    var transition by remember(appControl) {
        mutableStateOf(ThemeTransitionMode.fromPreference(appControl.readNativePreference(TransitionKey)))
    }
    val settingsControl = remember(appControl) {
        val preferences = object : HostAppControlPort by appControl {
            override fun writeNativePreference(key: String, value: String?) {
                appControl.writeNativePreference(key, value)
                if (key == TransitionKey) transition = ThemeTransitionMode.fromPreference(value)
            }
        }
        if (appControl is SettingsTransferHost) object : HostAppControlPort by preferences, SettingsTransferHost by appControl {}
        else preferences
    }
    val ready = runtimeReady && session.origin.isNotBlank() && session.ownerId != null
    var showRuntimeStatus by remember { mutableStateOf(false) }
    var pendingAction by remember { mutableStateOf<(() -> Unit)?>(null) }
    LaunchedEffect(ready) {
        if (ready) {
            showRuntimeStatus = false
            pendingAction?.let { pending ->
                pendingAction = null
                pending()
            }
        }
    }

    val identity = remember(host) { HomeIdentity(session) }
    val uiEpoch = identity.epoch + if (resetHomeIdentity(identity.previous, session)) 1 else 0
    SideEffect { identity.previous = session; identity.epoch = uiEpoch }
    key(host, uiEpoch) {
        NautilusTheme(session.isNight) {
            ThemeTransitionHost(session.isNight, transition, appControl::setTheme) { toggle ->
                val gateway = remember(ready) { shellGateway(host, ready) }
                val scope = rememberCoroutineScope()
                var tab by rememberSaveable { mutableStateOf(DockTab.Home) }
                var plan by rememberSaveable { mutableStateOf<String?>(null) }
                var action by rememberSaveable { mutableStateOf<String?>(null) }
                var discussion by rememberSaveable { mutableStateOf<String?>(null) }
                var record by rememberSaveable { mutableStateOf<String?>(null) }
                var map by rememberSaveable { mutableStateOf<String?>(null) }
                var settings by rememberSaveable { mutableStateOf<String?>(null) }
                var room by remember { mutableStateOf<OpenRoom?>(null) }
                val holder = rememberSaveableStateHolder()
                var openingCoach by remember { mutableStateOf(false) }
                var coachRequest by remember { mutableStateOf<String?>(null) }
                var coachFailed by remember { mutableStateOf(false) }

                if (tab != DockTab.Home || settings != null || map != null || discussion != null || record != null) {
                    LaunchedEffect(home) { home.firstContentReady() }
                }

                fun withRuntime(action: () -> Unit) {
                    if (ready) action() else {
                        pendingAction = action
                        showRuntimeStatus = true
                    }
                }
                fun openRoom(id: String?, title: String?, scope: String, target: String?, new: Boolean) {
                    withRuntime {
                        if (scope == "discussion" && id != null) discussion = id
                        else room = OpenRoom(NativeRoomRequest(id, title, scope, target, new, null))
                    }
                }
                fun openSession(id: String, title: String?, brief: JsonObject?) {
                    withRuntime { room = OpenRoom(NativeRoomRequest(id, title, "independent", null, false, null, brief)) }
                }
                fun openCoach() {
                    if (openingCoach) return
                    withRuntime {
                        openingCoach = true
                        coachFailed = false
                        val token = coachRequest ?: UUID.randomUUID().toString().also { coachRequest = it }
                        scope.launch {
                            try {
                                val coach = openHomeCoach(gateway, token)
                                if (tab == DockTab.Home && room == null && settings == null) room = OpenRoom(coach)
                                coachRequest = null
                            } catch (cancelled: CancellationException) { throw cancelled }
                            catch (_: Exception) { coachFailed = true }
                            finally { openingCoach = false }
                        }
                    }
                }

                // Children install their own handlers for sheets, record details and settings subpages.
                BackHandler(tab != DockTab.Home && room == null && settings == null && map == null && record == null && discussion == null) { tab = DockTab.Home }
                CompositionLocalProvider(LocalStudyReadingStyle provides session.readingStyle(), com.nautilus.compose.room.LocalAppControl provides settingsControl, LocalPreviews provides remember(gateway) { PagePreviews(gateway, scope) },
                    LocalGateway provides gateway, LocalFiles provides files, LocalVoice provides voice) {
                    CompositionLocalProvider(LocalHost provides host, LocalBrowser provides browser,
                        LocalClipboard provides clipboard, LocalExport provides export,
                        LocalPrivateLoader provides privateLoader(host, session)) {
                        Box(Modifier.fillMaxSize()) {
                            val current = room
                            val mapId = map
                            val recordId = record
                            val discussionId = discussion
                            if (settings == null && current == null && mapId == null && recordId == null && discussionId == null) {
                                val listModifier = Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(bottom = 80.dp)
                                holder.SaveableStateProvider(tab.name) {
                                    when (tab) {
                                        DockTab.Home -> {
                                            HomeScreen(gateway, home, session.isNight, toggle,
                                                onOpenSettings = { withRuntime { settings = "index" } },
                                                onOpenPlans = { planId, actionId -> withRuntime {
                                                    holder.removeState(DockTab.Plans.name)
                                                    plan = planId; action = actionId; tab = DockTab.Plans
                                                } },
                                                onOpenRoom = ::openRoom, onOpenMentor = ::openCoach, ready = ready, runtimeFailed = runtimeFailed)
                                        }
                                        DockTab.Plans -> LearningPlansScreen(gateway, plan, action, ::openRoom,
                                            onOpenRecord = { record = it }, modifier = listModifier, onOpenSession = ::openSession)
                                        DockTab.Room -> ConversationHubScreen(gateway, session.deleteSpeed, ::openRoom,
                                            onOpenBranchMap = { map = it }, modifier = listModifier)
                                        DockTab.Library -> LearningLibraryScreen(gateway, onOpenRoom = ::openRoom, modifier = listModifier, onOpenSession = ::openSession)
                                    }
                                }
                                NautilusBottomDock(tab, { next ->
                                    if (next == DockTab.Home) tab = next else withRuntime { tab = next }
                                }, session.isNight, Modifier.align(Alignment.BottomCenter))
                            }
                            if ((recordId != null || discussionId != null) && current == null && settings == null) {
                                val api = remember(gateway) { LibraryApi(gateway) }
                                fun closeRecord() { record = null; discussion = null }
                                BackHandler(onBack = ::closeRecord)
                                Box(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp)) {
                                    if (recordId != null) RecordDetailScreen(api, recordId, null, ::openSession, ::closeRecord)
                                    else if (discussionId != null) Loaded(discussionId, load = {
                                        val discussion = api.read("discussions", discussionId)
                                        val verification = api.read("verifications", discussion["verification_id"].asString)
                                        verification.getAsJsonObject("verification")["delegation_id"].asString
                                    }) { id -> RecordDetailScreen(api, id, null, ::openSession, ::closeRecord) }
                                }
                            }
                            if (mapId != null && current == null && settings == null) {
                                BranchMapScreen(gateway, mapId, onNavigate = { id, message ->
                                    room = OpenRoom(NativeRoomRequest(id, null, "independent", null, false, null), message)
                                }, onBack = { map = null }, modifier = Modifier.safeDrawingPadding())
                            }
                            if (current != null) key(current) {
                                CompositionLocalProvider(LocalOpenSearchSettings provides { settings = "search" }) {
                                    NativeRoomPanel(current.request, current.messageId, gateway, host, drafts, session,
                                        onToggleImmersive = { setRoomImmersiveMode(appControl, session, it) },
                                        onRoomRequest = { request ->
                                            if (request.scope == "discussion") {
                                                room = null
                                                record = null
                                                map = null
                                                discussion = request.conversationId
                                            } else room = OpenRoom(request)
                                        },
                                        onSection = { section ->
                                            room = null
                                            record = null
                                            discussion = null
                                            map = null
                                            when (section) {
                                                RoomSection.Home -> tab = DockTab.Home
                                                RoomSection.Plans -> {
                                                    plan = null
                                                    action = null
                                                    holder.removeState(DockTab.Plans.name)
                                                    tab = DockTab.Plans
                                                }
                                                RoomSection.Library -> tab = DockTab.Library
                                                RoomSection.Settings -> settings = "index"
                                            }
                                        },
                                        visible = settings == null, onClose = { room = null }, openProviders = { settings = "provider" })
                                }
                            }
                            settings?.let { section ->
                                SettingsScreen(gateway, session, settingsControl, files, export, { settings = null }, toggle, section)
                            }
                            val notice = Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 90.dp)
                            val colors = LocalNautilusColors.current
                            if (runtimeFailed) {
                                Surface(modifier = notice.padding(horizontal = 16.dp), color = colors.card,
                                    shape = CutCornerShape(topStart = 10.dp, bottomEnd = 10.dp), border = BorderStroke(1.dp, colors.line)) {
                                    Row(Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
                                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                                        Text("学习服务启动失败", color = colors.ink)
                                        TextButton({ showRuntimeStatus = true; appControl.restartRuntime() }) { Text("重新启动") }
                                    }
                                }
                            } else if (showRuntimeStatus && !ready) {
                                Surface(modifier = notice, color = colors.surface, shape = CircleShape, border = BorderStroke(1.dp, colors.line)) {
                                    Text("学习服务正在启动", Modifier.padding(horizontal = 12.dp, vertical = 5.dp),
                                        color = colors.inkSecondary, style = MaterialTheme.typography.labelMedium)
                                }
                            } else if (coachFailed && tab == DockTab.Home && room == null && settings == null) {
                                Snackbar(modifier = Modifier.align(Alignment.BottomCenter).navigationBarsPadding()
                                    .padding(start = 12.dp, end = 12.dp, bottom = 90.dp),
                                    action = { TextButton(::openCoach) { Text("重试") } },
                                    dismissAction = { TextButton({ coachFailed = false }) { Text("收起") } }) {
                                    Text("暂时无法打开教练对话")
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
