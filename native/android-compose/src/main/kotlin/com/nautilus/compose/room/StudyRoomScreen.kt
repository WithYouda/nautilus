package com.nautilus.compose.room

import com.nautilus.compose.media.LocalArtifactPool
import com.nautilus.compose.media.roomArtifactPool
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.branch.BranchApi
import com.nautilus.compose.branch.BranchMapScreen
import com.nautilus.compose.branch.BranchOriginBanner
import com.nautilus.compose.data.ConversationDetail
import com.nautilus.compose.data.RoomMessage
import java.util.UUID
import kotlinx.coroutines.CancellationException
import com.nautilus.compose.ports.HostSessionSnapshot
import com.nautilus.compose.theme.LocalNautilusColors
import dev.chrisbanes.haze.*
import kotlinx.coroutines.launch

@Composable
internal fun StudyRoomScreen(model: StudyRoomViewModel, session: HostSessionSnapshot, detail: ConversationDetail?,
                             targetMessage: String?, navigate: (String, String?, String?) -> Unit, close: () -> Unit,
                             openProviders: () -> Unit, copy: (String) -> Unit) {
    val state by model.state.collectAsState()
    val c = LocalNautilusColors.current
    val haze = rememberHazeState(blurEnabled = Build.VERSION.SDK_INT >= 31)
    val gateway = LocalGateway.current
    val branch = remember(gateway) { BranchApi(gateway) }
    val roomScope = rememberCoroutineScope()
    val requestKeys = remember { mutableMapOf<String, String>() }
    var branching by remember { mutableStateOf(false) }
    var branchError by remember { mutableStateOf(false) }
    var mapOpen by remember { mutableStateOf(false) }
    fun fork(message: RoomMessage) {
        val id = state.id ?: return
        if (branching || state.busy || !state.ready || state.error != null) return
        branching = true
        branchError = false
        roomScope.launch {
            try {
                val requestKey = requestKeys.getOrPut(message.id) { UUID.randomUUID().toString() }
                val created = branch.createBranch(id, message.id, requestKey, state.selectionState?.get("search_override"))
                navigate(created.conversation.id, null, message.id)
            } catch (e: CancellationException) { throw e }
            catch (_: Exception) { branchError = true }
            finally { branching = false }
        }
    }
    BackHandler(onBack = close)
    val pool = remember(model) { roomArtifactPool() }
    DisposableEffect(pool) { onDispose { pool.close() } }
    CompositionLocalProvider(LocalArtifactPool provides pool) {
        Box(Modifier.fillMaxSize().background(c.bg)) {
            Column(Modifier.fillMaxSize().statusBarsPadding()) {
                StudyRoomTopBar(state.title, close, model::refresh, state.id != null) { mapOpen = true }
                BoxWithConstraints(Modifier.fillMaxSize().navigationBarsPadding()) {
                    val density = LocalDensity.current
                    val imeBottomPx = WindowInsets.ime.getBottom(density)
                    val navPx = WindowInsets.navigationBars.getBottom(density)
                    val imeBottom = with(density) { (imeBottomPx - navPx).coerceAtLeast(0).toDp() }
                    val viewport = maxHeight - imeBottom
                    val list = rememberLazyListState()
                    val scope = rememberCoroutineScope()
                    var dockPx by remember { mutableIntStateOf(0) }
                    val dock = with(density) { dockPx.toDp() }
                    val userIndex = state.messages.indexOfLast { it.role == "user" }
                    var userPx by remember(state.pinTurnNonce) { mutableIntStateOf(0) }
                    var answerPx by remember(state.pinTurnNonce) { mutableIntStateOf(0) }
                    val spacer = if (state.pinTurnNonce == 0) 0.dp else
                        (viewport - dock - with(density) { (userPx + answerPx).toDp() }).coerceAtLeast(0.dp)
                    var opened by rememberSaveable { mutableStateOf(false) }
                    val count = state.messages.size
                    val targetIndex = remember(state.messages, targetMessage, opened) {
                        if (opened || targetMessage == null) -1 else state.messages.indexOfFirst { it.id == targetMessage }
                    }
                    LaunchedEffect(state.ready, dockPx > 0, targetIndex, state.busy) {
                        if (!opened && state.ready && dockPx > 0) {
                            if (targetMessage != null && targetIndex < 0 && state.busy) return@LaunchedEffect
                            if (count > 0 && state.pinTurnNonce == 0) list.scrollToItem(targetIndex.takeIf { it >= 0 } ?: count)
                            opened = true
                        }
                    }
                    LaunchedEffect(state.pinTurnNonce) {
                        if (state.pinTurnNonce > 0 && userIndex >= 0) list.animateScrollToItem(userIndex)
                    }
                    LazyColumn(Modifier.fillMaxSize().hazeSource(haze), state = list,
                        contentPadding = PaddingValues(start = 14.dp, end = 14.dp, bottom = dock + imeBottom)) {
                        itemsIndexed(state.messages, key = { _, m -> m.fields.stringOrNull("client_message_id") ?: m.id }) { index, m ->
                            Column(Modifier.fillMaxWidth().onSizeChanged {
                                if (index == userIndex) userPx = it.height
                                if (index == userIndex + 1) answerPx = it.height
                            }.padding(vertical = 8.dp)) {
                                MessageCard(m, !state.busy && state.ready && state.error == null, { model.regenerate(m.id) }, copy,
                                    state.ready && !branching && !state.busy && state.error == null, { fork(m) })
                                if (detail != null) BranchOriginBanner(detail, m) { id, message -> navigate(id, message, m.id) }
                            }
                        }
                        item(key = "gemini_turn_spacer") { Spacer(Modifier.height(spacer)) }
                    }
                    if (state.ready && count == 0 && state.error == null)
                        Text("想学点什么？", Modifier.align(Alignment.Center).padding(bottom = dock), color = c.inkSecondary, fontSize = 22.sp)
                    val moreBelow by remember(list, count, dockPx, imeBottomPx, navPx) {
                        derivedStateOf {
                            val info = list.layoutInfo
                            val last = info.visibleItemsInfo.lastOrNull { it.index < count }
                            last != null && (last.index < count - 1 || last.offset + last.size > info.viewportEndOffset - dockPx - (imeBottomPx-navPx).coerceAtLeast(0) + 1)
                        }
                    }
                    androidx.compose.animation.AnimatedVisibility(moreBelow, Modifier.align(Alignment.BottomEnd).imePadding().padding(end = 16.dp, bottom = dock + 6.dp),
                        enter = fadeIn(), exit = fadeOut()) {
                        Surface(shape = CircleShape, shadowElevation = 2.dp, color = c.card) {
                            IconButton(onClick = { scope.launch {
                                val visibleHeight = (list.layoutInfo.viewportEndOffset - dockPx - (imeBottomPx-navPx).coerceAtLeast(0)).coerceAtLeast(0)
                                list.animateScrollToItem(count, -visibleHeight)
                            } }) { Icon(StudyIcons.ArrowDown, "回到底部", tint = c.blue) }
                        }
                    }
                    Column(Modifier.align(Alignment.BottomCenter).imePadding().onSizeChanged { dockPx = it.height }
                        .padding(start = 10.dp, end = 10.dp, bottom = 5.dp)) {
                        if (branchError) Text("分支创建失败，可点回答下方的分支按钮重试。", color = c.red)
                        state.error?.let { message ->
                            Row(Modifier.fillMaxWidth().background(c.card), verticalAlignment = Alignment.CenterVertically) {
                                val pending = state.pendingInWeb && state.ready
                                Text(if (pending) "上次发送尚未确认。" else message,
                                    Modifier.weight(1f).padding(start = 8.dp), color = c.red)
                                if (pending) TextButton(onClick = model::refresh) { Text("重新核对") }
                                else TextButton(onClick = model::retry) { Text("重试") }
                            }
                        }
                        StudyQuestionDock(state) { enabled -> RoomComposer(state,session,haze,model,enabled,openProviders) }
                    }
                }
            }
        }
    }
    val id = state.id
    if (mapOpen && id != null) androidx.compose.ui.window.Dialog(
        onDismissRequest = { mapOpen = false },
        properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false)
    ) {
        BranchMapScreen(gateway, id, onNavigate = { destination, message ->
            mapOpen = false
            navigate(destination, message, null)
        }, onBack = { mapOpen = false })
    }
}

@Composable
private fun StudyRoomTopBar(title: String, close: () -> Unit, refresh: () -> Unit, hasConversation: Boolean, showMap: () -> Unit) {
    val c = LocalNautilusColors.current
    var menu by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().height(52.dp).background(c.bg.copy(alpha = .94f)),
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = close) { Icon(StudyIcons.ArrowLeft, "返回", tint = c.ink) }
        Row(Modifier.weight(1f), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
            Spacer(Modifier.size(3.dp, 17.dp).rotate(18f).background(c.red))
            Text(title, Modifier.weight(1f, fill = false).padding(horizontal = 10.dp), color = c.ink, fontSize = 17.sp,
                fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.size(2.2.dp, 17.dp).rotate(18f).background(c.blue))
        }
        Box {
            IconButton(onClick = { menu = true }) { Icon(StudyIcons.Ellipsis, "更多", tint = c.ink) }
            DropdownMenu(menu, { menu = false }, containerColor = c.card) {
                if (hasConversation) DropdownMenuItem(text = { Text("分支图") }, onClick = { menu = false; showMap() })
                DropdownMenuItem(text = { Text("刷新对话") }, onClick = { menu = false; refresh() })
            }
        }
    }
}

@Composable
private fun MessageCard(message: RoomMessage, canRegenerate: Boolean, retry: () -> Unit, copy: (String) -> Unit,
                        canBranch: Boolean, createBranch: () -> Unit) {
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
        if (message.content.isNotEmpty()) StudyMarkdown(message, copy)
        if (message.showsActions) {
            when (message.status) {
                "failed" -> Text("这次回答未能完成。", color = c.red)
                "canceled", "interrupted" -> Row(
                    Modifier.fillMaxWidth().padding(vertical = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(7.dp, Alignment.CenterHorizontally),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(StudyIcons.Hand, null, Modifier.size(17.dp), tint = c.red)
                    Text("生成已停止", color = c.red, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                }
            }
            ReplyActions(message, canRegenerate, retry, copy, canBranch, createBranch)
        }
    }
}
