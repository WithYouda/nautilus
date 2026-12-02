package com.nautilus.compose.room

import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.*
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.ports.HostSessionSnapshot
import com.nautilus.compose.theme.LocalNautilusColors
import dev.chrisbanes.haze.*
import java.time.Instant
import java.util.Locale
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun StudyRoomScreen(model: StudyRoomViewModel, session: HostSessionSnapshot, close: () -> Unit,
                             full: () -> Unit, copy: (String) -> Unit) {
    val state by model.state.collectAsState()
    val c = LocalNautilusColors.current
    val haze = rememberHazeState(blurEnabled = Build.VERSION.SDK_INT >= 31)
    BackHandler(onBack = close)
    Box(Modifier.fillMaxSize().background(c.bg)) {
        Column(Modifier.fillMaxSize().statusBarsPadding()) {
            StudyRoomTopBar(state.title, close, full, model::refresh)
            // Shared inset boundary moves both siblings in the same IME layout frame.
            BoxWithConstraints(Modifier.fillMaxSize().navigationBarsPadding().imePadding()) {
                val density = LocalDensity.current
                val viewport = maxHeight
                val list = rememberLazyListState()
                val scope = rememberCoroutineScope()
                var dockPx by remember { mutableIntStateOf(0) }
                val dock = with(density) { dockPx.toDp() }
                val userIndex = state.messages.indexOfLast { it.role == "user" }
                var userPx by remember(state.pinTurnNonce) { mutableIntStateOf(0) }
                var answerPx by remember(state.pinTurnNonce) { mutableIntStateOf(0) }
                val spacer = if (state.pinTurnNonce == 0) 0.dp else
                    (viewport - dock - with(density) { (userPx + answerPx).toDp() }).coerceAtLeast(0.dp)
                var opened by remember { mutableStateOf(false) }
                val count = state.messages.size
                LaunchedEffect(state.ready, dockPx > 0) {
                    if (!opened && state.ready && dockPx > 0) {
                        opened = true
                        if (count > 0 && state.pinTurnNonce == 0) list.scrollToItem(count)
                    }
                }
                LaunchedEffect(state.pinTurnNonce) {
                    if (state.pinTurnNonce > 0 && userIndex >= 0) list.animateScrollToItem(userIndex)
                }
                val imeGesture = if (Build.VERSION.SDK_INT >= 30) Modifier.imeNestedScroll() else Modifier
                LazyColumn(Modifier.fillMaxSize().then(imeGesture).hazeSource(haze), state = list,
                    contentPadding = PaddingValues(start = 14.dp, end = 14.dp, bottom = dock)) {
                    itemsIndexed(state.messages, key = { _, m -> m.fields.stringOrNull("client_message_id") ?: m.id }) { index, m ->
                        Box(Modifier.fillMaxWidth().onSizeChanged {
                            if (index == userIndex) userPx = it.height
                            if (index == userIndex + 1) answerPx = it.height
                        }.padding(vertical = 8.dp)) {
                            MessageCard(m, index == count - 1 && !state.busy && state.ready, model::regenerate, copy)
                        }
                    }
                    item(key = "gemini_turn_spacer") { Spacer(Modifier.height(spacer)) }
                }
                if (state.ready && count == 0 && state.error == null)
                    Text("想学点什么？", Modifier.align(Alignment.Center).padding(bottom = dock), color = c.inkSecondary, fontSize = 22.sp)
                val moreBelow by remember(list, count, dockPx) {
                    derivedStateOf {
                        val info = list.layoutInfo
                        val last = info.visibleItemsInfo.lastOrNull { it.index < count }
                        last != null && (last.index < count - 1 || last.offset + last.size > info.viewportEndOffset - dockPx + 1)
                    }
                }
                androidx.compose.animation.AnimatedVisibility(moreBelow, Modifier.align(Alignment.BottomEnd).padding(end = 16.dp, bottom = dock + 6.dp),
                    enter = fadeIn(), exit = fadeOut()) {
                    Surface(shape = CircleShape, shadowElevation = 2.dp, color = c.card) {
                        IconButton(onClick = { scope.launch {
                            val visibleHeight = (list.layoutInfo.viewportEndOffset - dockPx).coerceAtLeast(0)
                            list.animateScrollToItem(count, -visibleHeight)
                        } }) { Icon(Icons.Default.ArrowDownward, "回到底部", tint = c.blue) }
                    }
                }
                Column(Modifier.align(Alignment.BottomCenter).onSizeChanged { dockPx = it.height }
                    .padding(start = 10.dp, end = 10.dp, bottom = 5.dp)) {
                    state.error?.let { message ->
                        Row(Modifier.fillMaxWidth().background(c.card), verticalAlignment = Alignment.CenterVertically) {
                            Text(message, Modifier.weight(1f).padding(start = 8.dp), color = c.red)
                            if (state.pendingInWeb) TextButton(onClick = full) { Text("在完整版打开") }
                            else TextButton(onClick = model::retry) { Text("重试") }
                        }
                    }
                    RoomComposer(state, session, haze, model::edit, model::send, model::stopGeneration, full)
                }
            }
        }
    }
}

@Composable
private fun StudyRoomTopBar(title: String, close: () -> Unit, full: () -> Unit, refresh: () -> Unit) {
    val c = LocalNautilusColors.current
    var menu by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().height(52.dp).background(c.bg.copy(alpha = .94f)),
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回", tint = c.ink) }
        Row(Modifier.weight(1f), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
            Text("/", Modifier.rotate(-18f), color = c.red, fontSize = 23.sp, fontWeight = FontWeight.Black)
            Text(title, Modifier.weight(1f, fill = false).padding(horizontal = 10.dp), color = c.ink, fontSize = 17.sp,
                fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text("/", Modifier.rotate(-18f), color = c.blue, fontSize = 23.sp, fontWeight = FontWeight.Black)
        }
        Box {
            IconButton(onClick = { menu = true }) { Icon(Icons.Default.MoreHoriz, "更多", tint = c.ink) }
            DropdownMenu(menu, { menu = false }, containerColor = c.card) {
                DropdownMenuItem(text = { Text("在完整版打开") }, onClick = { menu = false; full() })
                DropdownMenuItem(text = { Text("刷新对话") }, onClick = { menu = false; refresh() })
            }
        }
    }
}

@Composable
private fun RoomComposer(state: RoomState, session: HostSessionSnapshot, haze: HazeState, edit: (String) -> Unit,
                         send: () -> Unit, cancel: () -> Unit, full: () -> Unit) {
    val c = LocalNautilusColors.current
    val shape = RoundedCornerShape(8.dp, 8.dp, 26.dp, 26.dp)
    val alpha = session.composerGlassAlpha
    val brush = Brush.verticalGradient(listOf(c.composerGlassTop.copy(alpha = alpha), c.composerGlassBot.copy(alpha = alpha * .72f)))
    val glass = if (Build.VERSION.SDK_INT >= 31)
        Modifier.hazeEffect(haze, style = HazeStyle(backgroundColor = c.bg, tint = HazeTint(brush),
            blurRadius = session.composerGlassBlurDp.dp, noiseFactor = 0f))
        else Modifier.background(c.surface.copy(alpha = .76f)).background(brush)
    var tools by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().clip(shape).then(glass).border(1.dp, c.line, shape).padding(horizontal = 12.dp, vertical = 5.dp)) {
        BasicTextField(state.draft, edit, Modifier.fillMaxWidth().padding(6.dp).semantics { contentDescription = "消息" },
            textStyle = TextStyle(color = c.ink, fontSize = 16.sp, lineHeight = 23.sp), maxLines = 5,
            cursorBrush = SolidColor(c.blue), decorationBox = { field ->
                Box { if (state.draft.isEmpty()) Text("输入消息", color = c.muted); field() }
            })
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box {
                IconButton(onClick = { tools = true }) { Icon(Icons.Default.Add, "更多工具", Modifier.background(c.surface, CircleShape).padding(4.dp)) }
                DropdownMenu(tools, { tools = false }, containerColor = c.card) {
                    Text("附件、语音、模型与分支功能正在原生迁移中", Modifier.widthIn(max = 240.dp).padding(14.dp), color = c.inkSecondary)
                    DropdownMenuItem(text = { Text("在完整版打开") }, onClick = { tools = false; full() })
                }
            }
            val model = state.messages.lastOrNull { it.role == "assistant" }?.fields?.obj("model_config")
            Text(if (state.busy) "正在生成" else model?.stringOrNull("model_display_name") ?: "学习助手",
                Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, color = c.muted, fontSize = 12.sp)
            val enabled = if (state.busy) true else state.ready && state.draft.isNotBlank() && state.error == null
            IconButton(if (state.busy) cancel else send, enabled = enabled) {
                Box(Modifier.size(36.dp).background(if (state.busy) Color(0xFFD73520) else if (enabled) c.blue else c.line,
                    CircleShape), contentAlignment = Alignment.Center) {
                    Icon(if (state.busy) Icons.Default.Stop else Icons.Default.ArrowUpward,
                        if (state.busy) "停止生成" else "发送", tint = if (state.busy || !session.isNight) Color.White else c.bg)
                }
            }
        }
    }
}

@Composable
private fun MessageCard(message: RoomMessage, latest: Boolean, retry: () -> Unit, copy: (String) -> Unit) {
    val c = LocalNautilusColors.current
    if (message.role == "user") {
        BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
            val shape = RoundedCornerShape(4.dp)
            Box(Modifier.widthIn(max = maxWidth * .84f).padding(end = 3.dp, bottom = 3.dp)
                .drawBehind {
                    drawRoundRect(Brush.horizontalGradient(listOf(c.blue.copy(alpha = .32f), c.red.copy(alpha = .45f))),
                        topLeft = androidx.compose.ui.geometry.Offset(3.dp.toPx(), 3.dp.toPx()), size = size,
                        cornerRadius = androidx.compose.ui.geometry.CornerRadius(4.dp.toPx()))
                }.background(c.card, shape).border(1.dp, c.line, shape)
                .combinedClickable(onClick = {}, onLongClickLabel = "复制全文", onLongClick = { copy(message.content) }).padding(12.dp)) {
                Text(message.content, color = c.ink, fontSize = 16.sp)
            }
        }
    } else Column(Modifier.fillMaxWidth()) {
        StudyProcessCard(message)
        if (message.content.isNotEmpty()) StudyTextBlocks(message.content, copy)
        if (message.showsActions) {
            when (message.status) {
                "failed" -> Text("这次回答未能完成。", color = c.red)
                "canceled", "interrupted" -> Text("生成已停止。", color = c.muted)
            }
            Row {
                CopyAction(cleanResponse(message.content), copy)
                if (latest) TextButton(retry) { Text("重新生成") }
            }
        }
    }
}

@Composable
private fun StudyProcessCard(message: RoomMessage) {
    val c = LocalNautilusColors.current
    val trace = message.fields.obj("generation_trace")
    val steps = remember(trace, message.reasoningContent.isBlank()) {
        trace?.getAsJsonArray("parts")?.mapNotNull { p ->
            val part = p.asJsonObject
            when (part.stringOrNull("type")) {
                "tool" -> if (part.stringOrNull("name")?.contains("search") == true) "搜索网页" else "调用工具"
                "reasoning" -> part.stringOrNull("text")?.takeIf { message.reasoningContent.isBlank() }
                "activity" -> part.stringOrNull("message")
                "code" -> "编写代码"
                else -> null
            }
        }.orEmpty()
    }
    val thinking = message.status == "streaming" && message.content.isEmpty()
    if (!thinking && message.reasoningContent.isBlank() && steps.isEmpty()) return
    var expanded by remember(thinking) { mutableStateOf(thinking) }
    val started = remember(message.id) { runCatching { Instant.parse(message.fields.stringOrNull("created_at")).toEpochMilli() }
        .getOrDefault(System.currentTimeMillis()) }
    var elapsed by remember(message.id) { mutableLongStateOf(0L) }
    LaunchedEffect(thinking) {
        while (thinking) { elapsed = (System.currentTimeMillis() - started).coerceAtLeast(0); delay(100) }
    }
    val duration = if (thinking || elapsed > 0) elapsed else trace?.get("elapsed_ms")?.takeIf { it.isJsonPrimitive }?.asLong ?: 0L
    val label = (if (thinking) "正在思考…" else "思考了") + " " + String.format(Locale.ROOT, "%.1f 秒", duration / 1000.0)
    Column(Modifier.padding(bottom = 6.dp).clip(RoundedCornerShape(6.dp)).background(c.surface).animateContentSize()) {
        Text("$label  ${if (expanded) "⌃" else "∨"}", Modifier.clickable { expanded = !expanded }.padding(10.dp),
            color = c.inkSecondary, fontSize = 13.sp)
        if (expanded && (message.reasoningContent.isNotBlank() || steps.isNotEmpty())) {
            val scroll = rememberScrollState()
            var reading by remember { mutableStateOf(false) }
            val gesture = remember { object : NestedScrollConnection {
                override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
                    if (source == NestedScrollSource.UserInput && available.y > 0f) reading = true
                    return Offset.Zero
                }
            } }
            LaunchedEffect(scroll.maxValue, reading) { if (thinking && !reading) scroll.scrollTo(scroll.maxValue) }
            Text(cleanResponse((listOf(message.reasoningContent) + steps).filter(String::isNotBlank).joinToString("\n")),
                Modifier.fillMaxWidth().then(if (thinking) Modifier.height(144.dp) else Modifier.heightIn(max = 144.dp))
                    .nestedScroll(gesture).verticalScroll(scroll).padding(10.dp), color = c.inkSecondary)
            if (reading && thinking) TextButton(onClick = { reading = false }) { Text("回到最新") }
        }
    }
}
