package com.nautilus.compose.room

import android.os.Build
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.*
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.automirrored.filled.InsertDriveFile
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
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
import com.google.gson.JsonObject
import android.os.SystemClock
import java.util.Locale
import java.util.UUID
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.data.GatewayHttpException
import com.nautilus.compose.ports.*
import com.nautilus.compose.theme.LocalNautilusColors
import dev.chrisbanes.haze.*
import kotlinx.coroutines.*

private enum class Panel { Plus, Model, Reasoning, Search, Materials, Clock }

@Composable internal fun RoomComposer(state: RoomState,session: HostSessionSnapshot,haze: HazeState,
                                      model: StudyRoomViewModel,visible: Boolean,openProviders: () -> Unit) {
    val c = LocalNautilusColors.current
    val gateway = LocalGateway.current; val files = LocalFiles.current; val mic = LocalVoice.current
    val api = remember(gateway) { StudyRoomTools(gateway) }; val scope = rememberCoroutineScope()
    var panel by remember { mutableStateOf<Panel?>(null) }
    var config by remember { mutableStateOf<JsonObject?>(null) }
    var defaults by remember { mutableStateOf<JsonObject?>(null) }
    var versions by remember(state.id) { mutableStateOf(emptyList<JsonObject>()) }
    var saving by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    LaunchedEffect(state.id,reload) {
        try {
            config = api.config(state.id)
            defaults = gateway.defaultSearch()

        } catch (e: CancellationException) { throw e } catch (_: Exception) { error = "暂时无法读取学习室设置" }
    }
    val needVersions = panel == Panel.Materials || state.attachments.isNotEmpty()
    LaunchedEffect(state.id,needVersions,reload) {
        val id = state.id
        if (id != null && needVersions) try { versions = api.materials(id) }
        catch (e: CancellationException) { throw e } catch (_: Exception) { error = "暂时无法读取对话资料" }
    }
    val effective = config?.obj("effective")
    val chosen = state.selectionState?.obj("search_override") ?: defaults
    val selected = state.selectionState?.obj("source_scope")?.strings("version_ids").orEmpty()
    val enabled = visible && state.ready && !state.busy && !saving && state.error == null
    val voice = remember(mic,model) { StudyVoice(mic,scope,model::edit,model::send) }
    val voiceState by voice.state.collectAsState()
    LaunchedEffect(voice) { mic.events.collect(voice::receive) }
    LaunchedEffect(enabled) { if (!enabled) voice.cancel() }
    DisposableEffect(voice) { onDispose { voice.cancel() } }
    fun work(close: Boolean = true, action: suspend () -> Unit) {
        if (!enabled || saving) return
        saving = true; error = null; voice.cancel()
        scope.launch {
            try {
                action()
                if (close) panel = null
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                error = when {
                    model.state.value.unselectedAttachments.isNotEmpty() -> "文件已上传，点附件即可加入本次消息"
                    e is GatewayHttpException && e.status == 409 -> "设置已变化，请重选"
                    e is SecurityException -> "未取得读取权限，请重选"
                    else -> "操作未完成，请重试"
                }
                if (e is GatewayHttpException && e.status == 409) { model.refresh(); reload++ }
            } finally { saving = false }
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
        work {
            files.select(kind) { file ->
                val id = model.ensureId()
                val v = api.upload(id,file)
                model.attachment(v["id"].asString,v.stringOrNull("title") ?: file.name,pending = true)
                versions = listOf(v) + versions.filter { it.stringOrNull("id") != v.stringOrNull("id") }
                setMaterial(id,v,true,true)
            }
        }
    }
    val shape = RoundedCornerShape(8.dp,8.dp,26.dp,26.dp)
    val alpha = session.composerGlassAlpha
    val brush = Brush.verticalGradient(listOf(c.composerGlassTop.copy(alpha = alpha),c.composerGlassBot.copy(alpha = alpha*.72f)))
    val glass = if (Build.VERSION.SDK_INT >= 31) Modifier.hazeEffect(haze,style = HazeStyle(backgroundColor = c.bg,
        tint = HazeTint(brush),blurRadius = session.composerGlassBlurDp.dp,noiseFactor = 0f))
        else Modifier.background(c.surface.copy(alpha = .76f)).background(brush)
    fun show(p: Panel) { voice.cancel(); panel = p }
    Box(Modifier.fillMaxWidth()) {
        Column(Modifier.fillMaxWidth().clip(shape).then(glass).border(1.dp,c.line,shape).padding(horizontal = 10.dp,vertical = 5.dp)) {
            if (error != null) Text(error.orEmpty()+" · 重试",Modifier.clickable { reload++; error = null },color = c.red,fontSize = 13.sp)
            if (saving) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (state.attachments.isNotEmpty()) Row(Modifier.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                for ((id,label) in state.attachments) {
                    val v = versions.firstOrNull { it.stringOrNull("id") == id }
                    val pending = id in state.unselectedAttachments
                    val item = v ?: fields("id" to id,"title" to label)
                    Row(Modifier.clip(RoundedCornerShape(9.dp)).background(c.surface),verticalAlignment = Alignment.CenterVertically) {
                        Row(Modifier.clickable(enabled && pending) {
                            work(false) { setMaterial(model.ensureId(),item,true,true) }
                        }.padding(start = 7.dp),verticalAlignment = Alignment.CenterVertically) {
                            if (v?.obj("attachment")?.stringOrNull("kind") == "image")
                                RoomImage("/api/materials/conversation/"+state.id+"/versions/"+id+"/preview/1","",Modifier.size(26.dp))
                            else Icon(Icons.Default.AttachFile,null,Modifier.size(16.dp))
                            Text((if (pending) "点此加入 · " else "")+(v?.stringOrNull("title") ?: label),maxLines = 1,
                                overflow = TextOverflow.Ellipsis,modifier = Modifier.widthIn(max = 150.dp),fontSize = 12.sp)
                        }
                        CompactAction(Icons.Default.Close,"移除附件",enabled) { work(false) {
                            if (pending && id !in selected) model.attachment(id,null)
                            else setMaterial(model.ensureId(),item,false,false)
                        } }
                    }
                }
            }
            VoiceStrip(voiceState,{ voice.cancel() },{ if (voiceState.settings) voice.settings() else voice.start(state.draft) })
            BasicTextField(state.draft,{ voice.cancel(); model.edit(it) },Modifier.fillMaxWidth().padding(6.dp).semantics { contentDescription = "消息" },
                readOnly = !visible,textStyle = TextStyle(color = c.ink,fontSize = 16.sp,lineHeight = 23.sp),maxLines = 5,cursorBrush = SolidColor(c.blue),
                decorationBox = { field -> Box { if (state.draft.isEmpty()) Text("输入消息",color = c.muted); field() } })
            Row(verticalAlignment = Alignment.CenterVertically) {
                CompactAction(Icons.Default.Add,"更多工具",visible) { show(Panel.Plus) }
                IconButton({ show(Panel.Model) },Modifier.size(40.dp).semantics { contentDescription = "选择模型" },enabled = enabled) {
                    StudyBrand(effective?.stringOrNull("model_id"),false,Modifier.size(24.dp))
                }
                Row(Modifier.widthIn(max = 74.dp).clickable(enabled) { show(Panel.Reasoning) }.padding(3.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Default.Psychology,"思考强度",Modifier.size(18.dp))
                    Text(reasoningLabel(effective?.obj("reasoning")),maxLines = 1,fontSize = 11.sp,overflow = TextOverflow.Ellipsis)
                }
                CompactAction(Icons.Default.Timer,"计时",visible) { show(Panel.Clock) }
                Spacer(Modifier.weight(1f))
                Box(Modifier.drawBehind {
                    if (voiceState.phase == VoicePhase.Listening) drawCircle(c.blue.copy(alpha = .14f + .24f*voiceState.level),
                        radius = (14.dp + 6.dp*voiceState.level).toPx())
                }) { CompactAction(Icons.Default.Mic,"语音输入",enabled && state.unselectedAttachments.isEmpty() && mic.available) {
                    if (voiceState.phase in setOf(VoicePhase.Starting,VoicePhase.Listening)) voice.stop() else voice.start(state.draft)
                } }
                val canSend = visible && (state.busy || enabled && state.unselectedAttachments.isEmpty() && state.draft.isNotBlank())
                IconButton({ voice.cancel(); if (state.busy) model.stopGeneration() else model.send() },Modifier.size(42.dp),enabled = canSend) {
                    Box(Modifier.size(36.dp).background(if (state.busy) c.red else if (canSend) c.blue else c.line,CircleShape),
                        contentAlignment = Alignment.Center) { Icon(if (state.busy) Icons.Default.Stop else Icons.Default.ArrowUpward,
                        if (state.busy) "停止生成" else "发送",tint = if (!canSend) c.muted else if (session.isNight && !state.busy) c.bg else Color.White) }
                }
            }
        }
        CompositionLocalProvider(LocalToolError provides error) { when(panel) {
            Panel.Plus -> Popup(alignment = Alignment.BottomStart,onDismissRequest = { panel = null },properties = PopupProperties(focusable = true)) {
                Surface(Modifier.width(244.dp),shape = RoundedCornerShape(16.dp),shadowElevation = 8.dp,color = c.card,contentColor = c.ink,border = BorderStroke(1.dp,c.line)) {
                    Column(Modifier.padding(10.dp)) {
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            for ((kind,icon,label) in listOf(Triple(FileKind.Camera,Icons.Default.PhotoCamera,"拍照"),
                                Triple(FileKind.Photos,Icons.Default.Image,"图片"),Triple(FileKind.Document,Icons.AutoMirrored.Filled.InsertDriveFile,"文件"))) {
                                Column(Modifier.weight(1f).clip(RoundedCornerShape(9.dp)).background(c.surface)
                                    .clickable(enabled) { pick(kind) }.padding(vertical = 8.dp),horizontalAlignment = Alignment.CenterHorizontally) {
                                    Icon(icon,null,Modifier.size(20.dp)); Text(label,fontSize = 13.sp)
                                }
                            }
                        }
                        HorizontalDivider(Modifier.padding(vertical = 6.dp),color = c.line)
                        PlusRow("联网搜索",searchLabel(chosen?.stringOrNull("mode")),enabled) { show(Panel.Search) }
                        PlusRow("对话资料","已选 "+selected.size+" 份",enabled) { show(Panel.Materials) }
                    }
                }
            }
            Panel.Model -> RoomModelPicker(api, effective, saving, { panel = null }, {
                panel = null
                openProviders()
            }) { provider,id -> work {
                val conv = model.ensureId()
                api.model(conv,provider,id); model.markChanged(); reload++
            } }
            Panel.Reasoning -> ReasoningSheet(effective,saving,{ panel = null }) { choice,asDefault -> work {
                val conv = model.ensureId()
                val current = api.config(conv)
                check(current.obj("effective")?.stringOrNull("provider_model_id") == effective?.stringOrNull("provider_model_id"))
                api.reasoning(conv,current,choice,asDefault); model.markChanged(); reload++
            } }
            Panel.Search -> SearchModeSheet(api,chosen,effective,saving,{ panel = null }) { choice -> work {
                val id = model.ensureId(); val snapshot = model.state.value.selectionState ?: gateway.getSelection(id)
                model.selected(api.selection(id,"search_override",choice,snapshot))
            } }
            Panel.Materials -> ConversationMaterialsSheet(versions,selected,saving,{ panel = null }) { item,on -> work(false) {
                setMaterial(model.ensureId(),item,on,item.stringOrNull("id") in state.unselectedAttachments)
            } }
            Panel.Clock -> StudyClockSheet(gateway) { panel = null }
            null -> Unit
        } }
    }
}

@Composable private fun PlusRow(label: String,badge: String,enabled: Boolean,action: () -> Unit) {
    val c = LocalNautilusColors.current
    Row(Modifier.fillMaxWidth().clickable(enabled,onClick = action).height(39.dp).padding(horizontal = 5.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(label,Modifier.weight(1f),fontSize = 14.sp)
        if (badge.isNotEmpty()) Text(badge,Modifier.background(c.surface,CircleShape).padding(horizontal = 8.dp),fontSize = 12.sp,color = c.blue)
        Icon(Icons.Default.ChevronRight,null,Modifier.size(15.dp))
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

internal data class ClockChange(
    val operation: String,
    val revision: Long,
    val durationSeconds: Int? = null,
    val requestKey: String = UUID.randomUUID().toString(),
)

internal data class ClockReading(val revision: Long, val status: String?, val seconds: Double, val durationSeconds: Int?)

internal suspend fun studyClock(gateway: GatewayRuntimeClient, change: ClockChange? = null): ClockReading {
    val result = if (change == null) gateway.exchange("learning/home", "clock")
    else gateway.exchange("learning/home", "clock", method = "POST", json = JsonObject().apply {
        addProperty("operation", change.operation)
        addProperty("expected_revision", change.revision)
        addProperty("request_key", change.requestKey)
        change.durationSeconds?.let { addProperty("duration_seconds", it) }
    })
    val state = result.asJsonObject
    val period = state.obj("period")
    return ClockReading(state["revision"].asLong, period?.stringOrNull("status"),
        period?.get("seconds")?.asDouble ?: 0.0, period?.stringOrNull("duration_seconds")?.toInt())
}

@Composable
private fun StudyClockSheet(gateway: GatewayRuntimeClient, close: () -> Unit) {
    var reading by remember { mutableStateOf<ClockReading?>(null) }
    var receivedAt by remember { mutableLongStateOf(0L) }
    var tick by remember { mutableLongStateOf(0L) }
    var busy by remember { mutableStateOf(true) }
    var pending by remember { mutableStateOf<ClockChange?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var attempt by remember { mutableIntStateOf(0) }
    var countdown by remember { mutableStateOf(false) }
    var minutes by remember { mutableStateOf("25") }
    fun retry() { busy = true; attempt++ }
    fun accept(result: ClockReading) {
        receivedAt = SystemClock.elapsedRealtime()
        tick = receivedAt
        reading = result
    }
    LaunchedEffect(gateway, attempt) {
        error = null
        try {
            accept(studyClock(gateway, pending))
            pending = null
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) {
            if (e is GatewayHttpException && e.status == 409) {
                pending = null
                reading = null
                try {
                    accept(studyClock(gateway))
                    error = "计时状态已更新，请重新选择。"
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (_: Exception) { error = "暂时无法读取计时。" }
            } else if (pending == null) {
                reading = null
                error = "暂时无法读取计时。"
            } else error = "操作尚未确认，请重试。"
        } finally { busy = false }
    }
    val state = reading
    LaunchedEffect(state, receivedAt, busy, pending) {
        if (state?.status != "running" || busy || pending != null) return@LaunchedEffect
        while (true) {
            tick = SystemClock.elapsedRealtime()
            val duration = state.durationSeconds
            if (duration != null && state.seconds + (tick - receivedAt) / 1000.0 >= duration) {
                // Only the server closes a countdown and records the completed interval.
                retry()
                return@LaunchedEffect
            }
            delay(1000)
        }
    }
    fun change(operation: String, duration: Int? = null) {
        if (state == null || busy || pending != null) return
        pending = ClockChange(operation, state.revision, duration)
        retry()
    }
    StudySheet("学习计时", close) {
        if (busy && state == null) LinearProgressIndicator(Modifier.fillMaxWidth())
        if (state != null) {
            val elapsed = state.seconds + if (state.status == "running") (tick - receivedAt) / 1000.0 else 0.0
            val seconds = state.durationSeconds?.let { kotlin.math.ceil(it - elapsed) } ?: elapsed
            val s = seconds.toLong().coerceAtLeast(0)
            Text(String.format(Locale.ROOT, "%02d:%02d:%02d", s / 3600, s / 60 % 60, s % 60),
                style = MaterialTheme.typography.headlineMedium)
            val enabled = !busy && pending == null
            if (state.status == null) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    FilterChip(!countdown, { countdown = false }, { Text("正计时") }, enabled = enabled)
                    FilterChip(countdown, { countdown = true }, { Text("倒计时") }, enabled = enabled)
                }
                val duration = minutes.toIntOrNull()?.takeIf { it in 1..1439 }?.times(60)
                if (countdown) OutlinedTextField(minutes, { if (it.length <= 4 && it.all(Char::isDigit)) minutes = it },
                    singleLine = true, enabled = enabled, label = { Text("时长（分钟）") },
                    keyboardOptions = androidx.compose.foundation.text.KeyboardOptions(
                        keyboardType = androidx.compose.ui.text.input.KeyboardType.Number))
                Button({ change("start", duration.takeIf { countdown }) }, enabled = enabled && (!countdown || duration != null)) {
                    Text("开始计时")
                }
            } else {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (state.status == "running") Button({ change("pause") }, enabled = enabled) { Text("暂停") }
                    else Button({ change("resume") }, enabled = enabled) { Text("继续") }
                    OutlinedButton({ change("finish") }, enabled = enabled) { Text("结束计时") }
                }
            }
        }
        error?.let { message ->
            Text(message, color = LocalNautilusColors.current.red)
            if (pending != null || state == null) TextButton(::retry, enabled = !busy) { Text("重试") }
        }
    }
}

@Composable private fun RoomModelPicker(api: StudyRoomTools,config: JsonObject?,busy: Boolean,
                                         close: () -> Unit, openProviders: () -> Unit, select: (String,String) -> Unit) {
    var providers by remember { mutableStateOf(emptyList<JsonObject>()) }
    var error by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    var filter by remember { mutableStateOf("") }
    val c = LocalNautilusColors.current
    LaunchedEffect(attempt) {
        try { providers = api.providers(); error = false }
        catch (e: CancellationException) { throw e } catch (_: Exception) { error = true }
    }
    StudySheet("选择模型",close) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(filter, { filter = it }, Modifier.weight(1f), singleLine = true, label = { Text("搜索模型") })
            IconButton(openProviders, enabled = !busy) { Icon(Icons.Default.Settings, "模型提供方", tint = c.blue) }
        }
        if (error) TextButton({ attempt++ }) { Text("读取失败，重试") }
        for (p in providers.filter { it["enabled"]?.asBoolean == true }) {
            val name = p["display_name"].asString
            val models = p.rows("models").filter { it["enabled"]?.asBoolean == true &&
                (filter.isBlank() || listOf(name,it.stringOrNull("display_name"),it.stringOrNull("model_id")).any { v -> v?.contains(filter,true) == true }) }
            if (models.isNotEmpty()) Text(name,color = c.muted,fontSize = 12.sp)
            for (m in models) {
                val selected = config?.stringOrNull("provider_profile_id") == p.stringOrNull("id") && config?.stringOrNull("provider_model_id") == m.stringOrNull("id")
                Row(Modifier.fillMaxWidth().clickable(!busy) { if (selected) close() else select(p["id"].asString,m["id"].asString) }.padding(vertical = 7.dp),
                    verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    StudyBrand(m.stringOrNull("model_id"),false,Modifier.size(24.dp))
                    Text(m.stringOrNull("display_name") ?: m["model_id"].asString,Modifier.weight(1f),overflow = TextOverflow.Ellipsis,maxLines = 2)
                    val caps = m.obj("capabilities")
                    for ((key,icon,label) in listOf(Triple("supports_reasoning",Icons.Default.Psychology,"思考"),
                        Triple("supports_image_input",Icons.Default.Image,"图片"),Triple("supports_file_input",Icons.Default.AttachFile,"文件"),
                        Triple("supports_web_search",Icons.Default.Language,"联网"))) {
                        if (caps?.stringOrNull(key) == "true") Icon(icon,label,Modifier.size(16.dp),tint = c.blue)
                    }
                    if (selected) Icon(Icons.Default.Check,"当前模型",Modifier.size(17.dp))
                }
            }
        }
    }
}
