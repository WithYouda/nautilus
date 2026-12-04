package com.nautilus.compose.room

import com.nautilus.compose.media.LocalArtifactPool
import com.nautilus.compose.media.roomArtifactPool
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.input.nestedscroll.nestedScroll
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.theme.LocalStudyReadingStyle
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInWindow
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.toggleableState
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import kotlin.math.roundToInt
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

private data class LiftedAnswer(val id: String, val originPx: Int)

@Composable
internal fun StudyRoomScreen(model: StudyRoomViewModel, session: HostSessionSnapshot, detail: ConversationDetail?,
                             targetMessage: String?, navigate: (String, String?, String?) -> Unit, close: () -> Unit,
                             onToggleImmersive: (Boolean) -> Unit, openProviders: () -> Unit, copy: (String) -> Unit) {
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
    var lifted by remember(state.id, session.immersiveMode) { mutableStateOf<LiftedAnswer?>(null) }
    val anchor = lifted
    val selected = anchor?.let { target -> state.messages.firstOrNull { it.id == target.id && it.showsActions } }
    var closing by remember(lifted) { mutableStateOf(false) }
    val dimmed = selected != null && !closing
    val reduce = reducedMotion()
    val focus = LocalFocusManager.current
    val canRegenerate = !state.busy && state.ready && state.error == null
    val canBranch = canRegenerate && !branching
    val blur by animateDpAsState(if (dimmed) 2.5.dp else 0.dp, tween(if (reduce) 0 else 260))
    val roomAlpha by animateFloatAsState(if (dimmed) .30f else 1f, tween(if (reduce) 0 else 260))
    var roomTop by remember { mutableFloatStateOf(0f) }
    CompositionLocalProvider(LocalArtifactPool provides pool) {
        Box(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
            val backdrop = if (selected != null) Modifier.clearAndSetSemantics { } else Modifier
            Column(Modifier.fillMaxSize().onGloballyPositioned { roomTop = it.positionInWindow().y }
                .then(backdrop)
                .then(if (Build.VERSION.SDK_INT >= 31 && blur > 0.dp) Modifier.blur(blur) else Modifier)
                .then(if (roomAlpha < 1f) Modifier.alpha(roomAlpha) else Modifier)) {
                BoxWithConstraints(Modifier.fillMaxSize()) {
                    val density = LocalDensity.current
                    val imeBottomPx = WindowInsets.ime.getBottom(density)
                    val navPx = WindowInsets.navigationBars.getBottom(density)
                    val imeBottom = with(density) { (imeBottomPx - navPx).coerceAtLeast(0).toDp() }
                    val topBarClearance = 56.dp
                    val list = rememberLazyListState()
                    val scope = rememberCoroutineScope()
                    var dockPx by remember { mutableIntStateOf(0) }
                    val dock = with(density) { dockPx.toDp() }
                    val userIndex = pinnedUserIndex(state.messages, state.pinTurnNonce)
                    val pinActive = userIndex >= 0
                    val visibleBand = (maxHeight - topBarClearance - dock - imeBottom).coerceAtLeast(0.dp)
                    val threshold = with(density) { 18.dp.toPx() }
                    val header = remember(threshold) { StudyHeaderScrollTracker(threshold) }
                    val connection = rememberHeaderConnection(list, header)
                    LaunchedEffect(state.id, state.pinTurnNonce) { header.reset() }
                    var opened by rememberSaveable { mutableStateOf(false) }
                    val count = state.messages.size
                    val contentItemCount = if (pinActive) userIndex + 1 else count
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
                    LazyColumn(Modifier.fillMaxSize().hazeSource(haze).nestedScroll(connection), state = list, userScrollEnabled = selected == null,
                        contentPadding = PaddingValues(top = topBarClearance, start = 14.dp, end = 14.dp, bottom = dock + imeBottom)) {
                        studyTurns(state.messages, userIndex, visibleBand) { m ->
                            Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                                MessageCard(m, session.isNight, canRegenerate, { model.regenerate(m.id) }, copy,
                                    canBranch, { fork(m) }, session.immersiveMode, selected?.id == m.id) { top ->
                                    focus.clearFocus()
                                    lifted = LiftedAnswer(m.id, (top - roomTop).roundToInt())
                                }
                                if (detail != null) BranchOriginBanner(detail, m) { id, message -> navigate(id, message, m.id) }
                            }
                        }
                    }
                    if (state.ready && count == 0 && state.error == null)
                        Text("想学点什么？", Modifier.align(Alignment.Center).padding(bottom = dock), color = c.inkSecondary, fontSize = 22.sp)
                    val moreBelow by remember(list, contentItemCount, dockPx, imeBottomPx, navPx) {
                        derivedStateOf {
                            val info = list.layoutInfo
                            val last = info.visibleItemsInfo.lastOrNull { it.index < contentItemCount }
                            last != null && (last.index < contentItemCount - 1 || last.offset + last.size > info.viewportEndOffset - dockPx - (imeBottomPx-navPx).coerceAtLeast(0) + 4)
                        }
                    }
                    androidx.compose.animation.AnimatedVisibility(moreBelow, Modifier.align(Alignment.BottomEnd).imePadding().padding(end = 16.dp, bottom = dock + 6.dp),
                        enter = fadeIn(), exit = fadeOut()) {
                        Surface(shape = CircleShape, shadowElevation = 2.dp, color = c.card) {
                            IconButton(onClick = { scope.launch {
                                val visibleHeight = (list.layoutInfo.viewportEndOffset - dockPx - (imeBottomPx-navPx).coerceAtLeast(0)).coerceAtLeast(0)
                                list.animateScrollToItem(contentItemCount, -visibleHeight)
                            } }) { Icon(StudyIcons.ArrowDown, "回到底部", tint = c.blue) }
                        }
                    }
                    StudyRoomTopBar(state.title, close, model::refresh, state.id != null, header.hidden,
                        Modifier.align(Alignment.TopCenter), session.immersiveMode, onToggleImmersive) { mapOpen = true }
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
            if (anchor != null && selected != null) key(selected.id) {
                ImmersiveAnswerOverlay(selected, anchor.originPx, canRegenerate, { model.regenerate(selected.id) },
                    copy, canBranch, { fork(selected) }, onClosing = { closing = true }, onDismiss = { lifted = null })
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
private fun StudyRoomTopBar(title: String, close: () -> Unit, refresh: () -> Unit, hasConversation: Boolean, hidden: Boolean,
                            modifier: Modifier, immersiveMode: Boolean, onToggleImmersive: (Boolean) -> Unit, showMap: () -> Unit) {
    val c = LocalNautilusColors.current
    var menu by remember { mutableStateOf(false) }
    val reduce = reducedMotion()
    val translate by animateFloatAsState(if (hidden) -1.18f else 0f,
        tween(if (reduce) 0 else 320, easing = CubicBezierEasing(.22f, 1f, .36f, 1f)))
    val fade by animateFloatAsState(if (hidden) 0f else 1f, tween(if (reduce) 0 else 220, easing = FastOutSlowInEasing))
    val scale by animateFloatAsState(if (hidden) .92f else 1f, tween(if (reduce) 0 else 220, easing = FastOutSlowInEasing))
    LaunchedEffect(hidden) { if (hidden) menu = false }
    Row(modifier.fillMaxWidth().height(52.dp).graphicsLayer { translationY = size.height * translate; alpha = fade }.background(c.bg.copy(alpha = .94f)),
        verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = close, enabled = !hidden) { Icon(StudyIcons.ArrowLeft, "返回", tint = c.ink) }
        Row(Modifier.weight(1f).graphicsLayer { scaleX = scale; scaleY = scale }, horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
            Spacer(Modifier.size(3.dp, 17.dp).rotate(18f).background(c.red))
            Text(title, Modifier.weight(1f, fill = false).padding(horizontal = 10.dp), color = c.ink, fontSize = 17.sp,
                fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.size(2.2.dp, 17.dp).rotate(18f).background(c.blue))
        }
        Box {
            IconButton(onClick = { menu = true }, enabled = !hidden) { Icon(StudyIcons.Ellipsis, "更多", tint = c.ink) }
            DropdownMenu(menu && !hidden, { menu = false }, containerColor = c.card) {
                DropdownMenuItem(text = { Text("沉浸简洁模式") },
                    modifier = Modifier.semantics {
                        role = Role.Switch
                        toggleableState = ToggleableState(immersiveMode)
                    },
                    trailingIcon = { Switch(checked = immersiveMode, onCheckedChange = null) },
                    onClick = { onToggleImmersive(!immersiveMode); menu = false })
                HorizontalDivider(color = c.line)
                if (hasConversation) DropdownMenuItem(text = { Text("分支图") }, onClick = { menu = false; showMap() })
                DropdownMenuItem(text = { Text("刷新对话") }, onClick = { menu = false; refresh() })
            }
        }
    }
}

@Composable
private fun MessageCard(message: RoomMessage, night: Boolean, canRegenerate: Boolean, retry: () -> Unit, copy: (String) -> Unit,
                        canBranch: Boolean, createBranch: () -> Unit, immersiveMode: Boolean,
                        lifted: Boolean, awaken: (Float) -> Unit) {
    val c = LocalNautilusColors.current
    if (message.role == "user") {
        BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
            val reading = LocalStudyReadingStyle.current
            val shape = RoundedCornerShape(3.dp)
            val shadowColor = if (night) Color(0x66000000) else Color(0x24162A40)
            Box(Modifier.widthIn(max = maxWidth * .84f).padding(end = 5.dp, bottom = 5.dp)
                .drawBehind {
                    val offset = Offset(5.dp.toPx(), 5.dp.toPx())
                    // CSS 130deg is measured clockwise from the upward vertical.
                    val direction = Offset(.76604444f, .6427876f)
                    val radius = direction * ((size.width * direction.x + size.height * direction.y) / 2f)
                    val middle = center + offset
                    val gradient = Brush.linearGradient(
                        0f to if (night) Color(0x5CEF442D) else Color(0x29EF442D),
                        .52f to if (night) Color(0x567886C4) else Color(0x2E7886C4),
                        1f to if (night) Color(0x597CBAE8) else Color(0x3825557A),
                        start = middle - radius, end = middle + radius)
                    drawRoundRect(gradient, topLeft = offset, size = size, cornerRadius = CornerRadius(3.dp.toPx()))
                }) {
                Box(Modifier.shadow(6.dp, shape, ambientColor = shadowColor, spotColor = shadowColor)
                    .background(if (night) Color(0xFF1C2A3C) else Color.White, shape)
                    .border(1.dp, if (night) Color.White.copy(alpha = .14f) else Color(0x1725557A), shape)
                    .combinedClickable(onClick = {}, onLongClickLabel = "复制全文", onLongClick = { copy(message.content) })
                    .padding(horizontal = 16.dp, vertical = 12.dp)) {
                    Text(message.content, color = c.ink, fontFamily = reading.fontFamily, fontSize = reading.sizeSp.sp,
                        letterSpacing = reading.trackSp.sp, lineHeight = (reading.sizeSp * reading.leading).sp)
                }
            }
        }
    } else {
        val minimal = immersiveMode && message.showsActions
        var top by remember(message.id) { mutableFloatStateOf(0f) }
        val onAwaken by rememberUpdatedState(awaken)
        val gestures = if (minimal) Modifier.onGloballyPositioned { top = it.positionInWindow().y }
            .pointerInput(message.id) { detectTapGestures(onDoubleTap = { onAwaken(top) }) }
            .semantics { customActions = listOf(CustomAccessibilityAction("展开回答") { onAwaken(top); true }) }
        else Modifier
        Column(Modifier.fillMaxWidth().then(gestures).then(if (lifted) Modifier.alpha(0f) else Modifier)) {
            if (!minimal) StudyProcessCard(message)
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
                if (!minimal) ReplyActions(message, canRegenerate, retry, copy, canBranch, createBranch)
            }
        }
    }
}
