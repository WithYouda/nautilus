package com.nautilus.compose.room

import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.ports.HostSessionSnapshot
import com.nautilus.compose.theme.LocalNautilusColors
import dev.chrisbanes.haze.*
import kotlinx.coroutines.launch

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
                LazyColumn(Modifier.fillMaxSize().hazeSource(haze), state = list,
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
                    StudyQuestionDock(state) { enabled -> RoomComposer(state,session,haze,model,enabled,full) }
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
            Spacer(Modifier.size(3.dp, 17.dp).rotate(18f).background(c.red))
            Text(title, Modifier.weight(1f, fill = false).padding(horizontal = 10.dp), color = c.ink, fontSize = 17.sp,
                fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.size(2.2.dp, 17.dp).rotate(18f).background(c.blue))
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
        if (message.content.isNotEmpty()) StudyMarkdown(message.content, copy)
        if (message.showsActions) {
            when (message.status) {
                "failed" -> Text("这次回答未能完成。", color = c.red)
                "canceled", "interrupted" -> Text("生成已停止。", color = c.muted)
            }
            ReplyActions(message,latest,retry,copy)
        }
    }
}
