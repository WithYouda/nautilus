package com.nautilus.compose.room

import android.os.Build
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.*
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import androidx.compose.ui.window.*
import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayHttpException
import com.nautilus.compose.ports.*
import com.nautilus.compose.theme.LocalNautilusColors
import dev.chrisbanes.haze.*
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

internal val LocalOpenSearchSettings = staticCompositionLocalOf<() -> Unit> { error("Missing settings navigation") }

internal fun RoomState.canConfigure(visible: Boolean) = visible && ready && error == null

private enum class Panel { Plus, Model, Reasoning, Search, Materials, Uploaded, Clock }

// A second reasoning tick can arrive while the previous choice is still being saved.
internal class RoomSettingWrites {
    private val mutex = Mutex()
    private var pending by mutableIntStateOf(0)
    val saving get() = pending > 0

    suspend fun bindAttachment(action: suspend () -> Unit) = mutex.withLock { action() }

    fun enqueue(scope: CoroutineScope, action: suspend () -> Unit) {
        pending++
        scope.launch(start = CoroutineStart.UNDISPATCHED) {
            try {
                mutex.withLock { action() }
            } finally {
                pending--
            }
        }
    }
}

@Composable internal fun RoomComposer(state: RoomState,session: HostSessionSnapshot,haze: HazeState,
                                      model: StudyRoomViewModel,visible: Boolean,openProviders: () -> Unit) {
    val c = LocalNautilusColors.current
    val gateway = LocalGateway.current; val files = LocalFiles.current; val mic = LocalVoice.current
    val api = remember(gateway) { StudyRoomTools(gateway) }; val scope = rememberCoroutineScope()
    val catalog = remember(api,state.id) { RoomModelCatalog(api) }
    LaunchedEffect(catalog) { catalog.refresh() }
    var panel by remember(model) { mutableStateOf<Panel?>(null) }
    var config by remember { mutableStateOf<JsonObject?>(null) }
    var defaults by remember { mutableStateOf<JsonObject?>(null) }
    var versions by remember(api,state.id) { mutableStateOf<List<JsonObject>?>(if (state.id == null) emptyList() else null) }
    var versionsRefresh by remember(api,model) { mutableIntStateOf(0) }
    val writes = remember(model) { RoomSettingWrites() }
    val openSearchSettings = LocalOpenSearchSettings.current
    val uploadingAttachments = remember(model) { mutableStateListOf<PickedFile>() }
    val saving = writes.saving
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    LaunchedEffect(state.id,reload) {
        try {
            config = api.config(state.id)
            model.composerModelId = config?.obj("effective")?.stringOrNull("model_id")
            defaults = gateway.defaultSearch()

        } catch (e: CancellationException) { throw e } catch (_: Exception) { error = "暂时无法读取学习室设置" }
    }
    LaunchedEffect(api,state.id,state.attachments.keys) {
        val cached = versions ?: return@LaunchedEffect
        if (state.attachments.keys.any { id -> cached.none { it.stringOrNull("id") == id } }) versionsRefresh++
    }
    LaunchedEffect(api,state.id,versionsRefresh,reload) {
        val id = state.id ?: return@LaunchedEffect
        val requested = versionsRefresh
        try {
            val fresh = api.materials(id)
            if (versionsRefresh == requested) {
                versions = fresh
                if (error == "暂时无法读取对话资料") error = null
            }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            if (versionsRefresh == requested && (panel == Panel.Materials || panel == Panel.Uploaded))
                error = "暂时无法读取对话资料"
        }
    }
    val effective = config?.obj("effective")
    val chosen = state.selectionState?.obj("search_override") ?: defaults
    val serviceId = chosen?.stringOrNull("service_id")
    val serviceName by produceState<String?>(null, serviceId, chosen?.stringOrNull("mode")) {
        value = null
        if (serviceId != null && chosen?.stringOrNull("mode") == "external") {
            try { value = gateway.exchange("search","settings").asJsonObject.rows("services")
                .find { it.stringOrNull("id") == serviceId }?.stringOrNull("name") }
            catch (e: CancellationException) { throw e } catch (_: Exception) { }
        }
    }
    val selected = state.selectionState?.obj("source_scope")?.strings("version_ids").orEmpty()
    val canConfigure = state.canConfigure(visible)
    val enabled = canConfigure && !state.busy && !saving && uploadingAttachments.isEmpty()
    val voice = remember(mic,model) { StudyVoice(mic,scope,model::edit,model::send) }
    val voiceState by voice.state.collectAsState()
    LaunchedEffect(voice) { mic.events.collect(voice::receive) }
    LaunchedEffect(enabled) { if (!enabled) voice.cancel() }
    DisposableEffect(voice) { onDispose { voice.cancel() } }
    fun work(close: Boolean = true, queue: Boolean = false, allowWhileBusy: Boolean = false, action: suspend () -> Unit) {
        if (!canConfigure || (!allowWhileBusy && state.busy) || (!queue && writes.saving)) return
        voice.cancel()
        writes.enqueue(scope) {
            error = null
            try {
                if (allowWhileBusy) model.awaitRunSubmission()
                action()
                if (close) panel = null
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                error = when {
                    model.state.value.unselectedAttachments.isNotEmpty() -> "文件已上传，点附件即可加入本次消息"
                    e is GatewayHttpException && e.status == 409 -> "设置已变化，请重选"
                    e is SecurityException -> "未取得读取权限，请重选"
                    else -> "操作未完成，请重试"
                }
                if (e is GatewayHttpException && e.status == 409) {
                    if (!model.state.value.busy) model.refresh()
                    reload++
                }
            }
        }
    }
    suspend fun setMaterial(id: String,v: JsonObject,on: Boolean,attach: Boolean) {
        val version = v["id"].asString
        val snapshot = model.state.value.selectionState ?: gateway.getSelection(id)
        model.selected(api.selection(id,"source_scope",materialScope(snapshot,version,on),snapshot))
        if (attach || !on) model.attachment(version,if (on) v.stringOrNull("title") ?: "附件" else null)
    }
    fun pick(kind: FileKind) {
        panel = null
        voice.cancel()
        scope.launch {
            error = null
            try {
                files.select(kind) { file ->
                    uploadingAttachments.add(file)
                    try {
                        val id = model.ensureId()
                        val version = withContext(Dispatchers.IO) { api.upload(id, file) }
                        val versionId = version["id"].asString
                        versions = listOf(version) + versions.orEmpty().filterNot { it.stringOrNull("id") == versionId }
                        writes.bindAttachment {
                            try {
                                setMaterial(id, version, true, true)
                            } catch (e: Exception) {
                                model.attachment(versionId, version.stringOrNull("title") ?: file.name, pending = true)
                                throw e
                            }
                        }
                        versionsRefresh++
                    } finally {
                        uploadingAttachments.remove(file)
                    }
                }
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                error = when {
                    model.state.value.unselectedAttachments.isNotEmpty() -> "文件已上传，点附件即可加入本次消息"
                    e is SecurityException -> "未取得读取权限，请重选"
                    else -> "附件未能加入，请重试"
                }
            }
        }
    }
    fun setSearch(choice: JsonElement) = work(close = false, allowWhileBusy = true) {
        val id = model.ensureId()
        val snapshot = gateway.getSelection(id)
        model.selected(api.selection(id, "search_override", choice, snapshot))
    }
    val clock = rememberRoomClock(gateway, onStarted = { panel = null }, onError = { panel = Panel.Clock })
    val shape = RoundedCornerShape(5.dp,5.dp,28.dp,28.dp)
    val alpha = session.composerGlassAlpha
    val brush = Brush.verticalGradient(listOf(c.composerGlassTop.copy(alpha = alpha),c.composerGlassBot.copy(alpha = alpha*.72f)))
    val glass = if (Build.VERSION.SDK_INT >= 31) Modifier.hazeEffect(haze,style = HazeStyle(backgroundColor = c.bg,
        tint = HazeTint(brush),blurRadius = session.composerGlassBlurDp.dp,noiseFactor = 0f))
        else Modifier.background(c.surface.copy(alpha = .76f)).background(brush)
    fun show(p: Panel) {
        voice.cancel()
        if (p == Panel.Model) scope.launch { catalog.refresh() }
        if (p == Panel.Materials || p == Panel.Uploaded) versionsRefresh++
        panel = p
    }
    Box(Modifier.fillMaxWidth()) {
        Box(Modifier.fillMaxWidth().clip(shape).then(glass).border(1.dp,c.line,shape)) {
            if (state.busy && session.composerGlow != "off") ComposerGlow(session.composerGlow,Modifier.matchParentSize())
            Spacer(Modifier.fillMaxWidth().padding(horizontal = 4.dp).height(1.dp).background(Color.White.copy(alpha = .4f)))
            Column(Modifier.fillMaxWidth().padding(horizontal = 10.dp,vertical = 5.dp)) {
                if (error != null) Text(error.orEmpty()+" · 重试",Modifier.clickable { reload++; error = null },color = c.red,fontSize = 13.sp)
                if (saving) LinearProgressIndicator(Modifier.fillMaxWidth())
                if (state.attachments.isNotEmpty() || uploadingAttachments.isNotEmpty()) Row(Modifier.horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    for (file in uploadingAttachments) {
                        Row(Modifier.clip(RoundedCornerShape(9.dp)).background(c.surface).padding(4.dp),
                            horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
                            Box(Modifier.size(26.dp), contentAlignment = Alignment.Center) {
                                if (file.previewUri != null) coil3.compose.AsyncImage(file.previewUri, null, Modifier.fillMaxSize(),
                                    contentScale = androidx.compose.ui.layout.ContentScale.Crop)
                                else Icon(if (file.isImage) StudyIcons.Image else StudyIcons.FileText, null, Modifier.size(16.dp))
                                CircularProgressIndicator(Modifier.size(14.dp), color = c.blue, strokeWidth = 1.5.dp)
                            }
                            Text(file.name, Modifier.widthIn(max = 150.dp), maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 12.sp)
                        }
                    }
                    for ((id,label) in state.attachments) {
                        val v = versions.orEmpty().firstOrNull { it.stringOrNull("id") == id }
                        val pending = id in state.unselectedAttachments
                        val item = v ?: fields("id" to id,"title" to label)
                        Row(Modifier.clip(RoundedCornerShape(9.dp)).background(c.surface),verticalAlignment = Alignment.CenterVertically) {
                            Row(Modifier.clickable(enabled && pending) {
                                work(false) { setMaterial(model.ensureId(),item,true,true) }
                            }.padding(start = 7.dp),verticalAlignment = Alignment.CenterVertically) {
                                if (v?.obj("attachment")?.stringOrNull("kind") == "image")
                                    RoomImage("/api/materials/conversation/"+state.id+"/versions/"+id+"/preview/1?max_edge=320","",Modifier.size(26.dp))
                                else Icon(StudyIcons.FileText,null,Modifier.size(16.dp))
                                Text((if (pending) "点此加入 · " else "")+(v?.stringOrNull("title") ?: label),maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,modifier = Modifier.widthIn(max = 150.dp),fontSize = 12.sp)
                            }
                            Box(Modifier.rotate(45f)) { CompactAction(StudyIcons.Plus,"移除附件",enabled) { work(false) {
                                if (pending && id !in selected) model.attachment(id,null)
                                else setMaterial(model.ensureId(),item,false,false)
                            } } }
                        }
                    }
                }
                VoiceStrip(voiceState,{ voice.cancel() },{ if (voiceState.settings) voice.settings() else voice.start(state.draft) })
                BasicTextField(state.draft,{ voice.cancel(); model.edit(it) },Modifier.fillMaxWidth().padding(6.dp).semantics { contentDescription = "消息" },
                    readOnly = !visible,textStyle = TextStyle(color = c.ink,fontSize = 16.sp,lineHeight = 23.sp),maxLines = 5,cursorBrush = SolidColor(c.blue),
                    decorationBox = { field -> Box { if (state.draft.isEmpty()) Text("输入消息",color = c.muted); field() } })
                Row(Modifier.fillMaxWidth(),verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    val plusOpen = panel == Panel.Plus
                    val angle by animateFloatAsState(if (plusOpen) 45f else 0f,tween(200),label = "工具")
                    val pale = c.blue.copy(alpha = if (session.isNight) .12f else .08f)
                    Box(Modifier.size(34.dp).clip(CircleShape).background(if (plusOpen) c.blue else pale)
                        .clickable(visible) { if (plusOpen) panel = null else show(Panel.Plus) },contentAlignment = Alignment.Center) {
                        Icon(StudyIcons.Plus,"更多工具",Modifier.size(19.dp).rotate(angle),tint = if (plusOpen) c.bg else c.blue)
                    }
                    val modelId = effective?.stringOrNull("model_id")
                    val turn = remember { Animatable(0f) }
                    var previous by remember { mutableStateOf(modelId) }
                    LaunchedEffect(modelId) {
                        if (previous != null && previous != modelId) { turn.snapTo(0f); turn.animateTo(360f,tween(450)) }
                        previous = modelId
                    }
                    Box(Modifier.size(34.dp).clickable(canConfigure) { show(Panel.Model) }.semantics { contentDescription = "选择模型" },
                        contentAlignment = Alignment.Center) {
                        StaticBrandIcon(modelId,Modifier.size(21.dp).graphicsLayer { rotationY = turn.value })
                    }
                    Box(Modifier.size(34.dp).clickable(canConfigure) { show(Panel.Reasoning) }.semantics { contentDescription = "思考强度" },
                        contentAlignment = Alignment.Center) { ReasoningDial(effective?.obj("reasoning")) }
                    ClockToolbar(clock) { show(Panel.Clock) }
                    Spacer(Modifier.weight(1f))
                    Box(Modifier.drawBehind {
                        if (voiceState.phase == VoicePhase.Listening) drawCircle(c.blue.copy(alpha = .14f+.24f*voiceState.level),
                            radius = (16.dp+6.dp*voiceState.level).toPx())
                    }.size(32.dp).clip(CircleShape).background(pale).clickable(enabled && state.unselectedAttachments.isEmpty() && mic.available) {
                        if (voiceState.phase in setOf(VoicePhase.Starting,VoicePhase.Listening)) voice.stop() else voice.start(state.draft)
                    },contentAlignment = Alignment.Center) { Icon(StudyIcons.Mic,"语音输入",Modifier.size(16.dp),tint = c.blue) }
                    val canSend = visible && (state.busy || enabled && state.unselectedAttachments.isEmpty() && state.draft.isNotBlank())
                    val interrupt = state.busy && state.draft.isNotBlank() && state.runId != null &&
                        !saving && uploadingAttachments.isEmpty() && state.unselectedAttachments.isEmpty()
                    val color = if (interrupt) Color(0xFFD73520) else if (session.isNight) Color(0xFF66A3D2) else Color(0xFF203445)
                    Box(Modifier.size(34.dp).alpha(if (canSend) 1f else .48f).clip(CircleShape).background(color).clickable(canSend) {
                        voice.cancel()
                        when { interrupt -> model.interruptAndSend(); state.busy -> model.stopGeneration(); else -> model.send() }
                    },contentAlignment = Alignment.Center) {
                        Icon(if (interrupt) StudyIcons.Zap else if (state.busy) StudyIcons.SquareFilled else StudyIcons.ArrowUp,
                            if (interrupt) "立即打断并发送" else if (state.busy) "停止生成" else "发送",
                            Modifier.size(if (interrupt) 18.dp else if (state.busy) 15.dp else 21.dp),tint = Color.White)
                    }
                }
            }
        }
        CompositionLocalProvider(LocalToolError provides error) { when(panel) {
            Panel.Plus -> Popup(alignment = Alignment.BottomStart,onDismissRequest = { panel = null },properties = PopupProperties(focusable = true)) {
                Surface(Modifier.width(244.dp),shape = RoundedCornerShape(20.dp,20.dp,20.dp,26.dp),shadowElevation = 8.dp,color = c.card,contentColor = c.ink,border = BorderStroke(1.dp,c.line)) {
                    Column(Modifier.padding(10.dp)) {
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            for ((kind,icon,label) in listOf(Triple(FileKind.Camera,StudyIcons.Camera,"拍照"),
                                Triple(FileKind.Photos,StudyIcons.Image,"图片"),Triple(FileKind.Document,StudyIcons.FileText,"文件"))) {
                                Column(Modifier.weight(1f).clip(RoundedCornerShape(13.dp)).background(c.surface)
                                    .clickable(enabled) { pick(kind) }.padding(vertical = 8.dp),horizontalAlignment = Alignment.CenterHorizontally) {
                                    Icon(icon,null,Modifier.size(19.dp),tint = c.blue); Text(label,fontSize = 13.sp)
                                }
                            }
                        }
                        HorizontalDivider(Modifier.padding(vertical = 6.dp),color = c.line)
                        PlusRow(when (chosen?.stringOrNull("mode")) { "native" -> StudyIcons.Sparkles; "external" -> StudyIcons.Globe2; else -> StudyIcons.Search },
                            "联网搜索",serviceName ?: searchLabel(chosen?.stringOrNull("mode")),canConfigure) { show(Panel.Search) }
                        PlusRow(StudyIcons.Files,"对话资料",if (selected.isEmpty()) "0 份" else "已选 ${selected.size} 份",enabled) { show(Panel.Materials) }
                        PlusRow(StudyIcons.History,"已上传附件","",enabled) { show(Panel.Uploaded) }
                    }
                }
            }
            Panel.Model -> RoomModelPicker(catalog, config, saving, { panel = null }, {
                panel = null
                openProviders()
            }) { provider,id -> work(allowWhileBusy = true) {
                val conv = model.ensureId()
                api.model(conv,provider,id, config?.takeIf { it.stringOrNull("scope_id") == conv } ?: api.config(conv)); model.markChanged(); reload++
            } }
            Panel.Reasoning -> ReasoningSheet(effective,false,{ panel = null }) { choice,asDefault -> work(close = false, queue = true, allowWhileBusy = true) {
                val conv = model.ensureId()
                val current = api.config(conv)
                check(listOf("provider_profile_id", "provider_model_id").all {
                    current.obj("effective")?.stringOrNull(it) == effective?.stringOrNull(it)
                })
                api.reasoning(conv,current,choice,asDefault); model.markChanged(); reload++
            } }
            Panel.Search -> SearchModeSheet(api, chosen, effective, saving, state.selectionState?.obj("search_override") != null,
                { panel = null }, { panel = null; model.flushDraft(); openSearchSettings() },
                { setSearch(JsonNull.INSTANCE) }, ::setSearch)
            Panel.Materials, Panel.Uploaded -> {
                val uploaded = panel == Panel.Uploaded
                val items = remember(versions,uploaded) {
                    if (uploaded) versions?.let(::latestUploadedVersions) else versions
                }
                ConversationMaterialsSheet(if (uploaded) "已上传附件" else "对话资料",state.id,items,selected,saving,{ panel = null }) { item,on ->
                    work(false) { setMaterial(model.ensureId(),item,on,item.stringOrNull("id") in state.unselectedAttachments) }
                }
            }
            Panel.Clock -> StudyClockSheet(clock) { panel = null }
            null -> Unit
        } }
    }
}

@Composable private fun PlusRow(icon: androidx.compose.ui.graphics.vector.ImageVector,label: String,badge: String,enabled: Boolean,action: () -> Unit) {
    val c = LocalNautilusColors.current
    Row(Modifier.fillMaxWidth().clickable(enabled,onClick = action).height(39.dp).padding(horizontal = 5.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Icon(icon,null,Modifier.padding(end = 9.dp).size(17.dp),tint = c.blue)
        Text(label,Modifier.weight(1f),fontSize = 14.sp)
        if (badge.isNotEmpty()) Text(badge,Modifier.background(c.surface,CircleShape).padding(horizontal = 8.dp),fontSize = 12.sp,color = c.blue)
    }
}

@Composable private fun VoiceStrip(state: VoiceState,cancel: () -> Unit,retry: () -> Unit) {
    val c = LocalNautilusColors.current
    if (state.phase == VoicePhase.Idle) return
    Column {
        Row(Modifier.fillMaxWidth().clickable { if (state.phase == VoicePhase.Error) retry() else cancel() }
            .padding(horizontal = 6.dp,vertical = 4.dp),verticalAlignment = Alignment.CenterVertically) {
            val label = when(state.phase) {
                VoicePhase.Countdown -> "即将发送"
                VoicePhase.Error -> state.message
                VoicePhase.Starting -> "正在启动麦克风…"
                else -> "● 正在听…"
            }
            Text(label,Modifier.weight(1f),color = c.blue,fontSize = 13.sp,maxLines = 1,overflow = TextOverflow.Ellipsis)
            Text(when(state.phase) { VoicePhase.Countdown -> "点击修改"; VoicePhase.Error -> if (state.settings) "设置" else "重试"; else -> "取消" },
                color = c.muted,fontSize = 12.sp)
        }
        if (state.phase == VoicePhase.Countdown) {
            val progress = remember { Animatable(1f) }
            LaunchedEffect(Unit) { progress.animateTo(0f,tween(1500,easing = LinearEasing)) }
            LinearProgressIndicator(progress = { progress.value },modifier = Modifier.fillMaxWidth().height(2.dp))
        }
    }
}
