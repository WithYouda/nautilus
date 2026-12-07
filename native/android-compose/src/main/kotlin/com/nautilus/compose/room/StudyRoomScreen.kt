package com.nautilus.compose.room

import com.nautilus.compose.media.ArtifactStudioLayer
import com.nautilus.compose.media.roomArtifactPool
import com.nautilus.compose.theme.roomMaterialBackground
import com.nautilus.compose.theme.LocalStudyRoomMaterial
import com.nautilus.compose.ports.NativeRoomRequest
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.geometry.Rect
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.ui.input.pointer.PointerEventPass
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.input.nestedscroll.nestedScroll
import com.nautilus.compose.home.reducedMotion
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.scrollBy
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
import androidx.compose.foundation.interaction.DragInteraction
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.launch

private data class LiftedMessage(val id: String, val originPx: Int)

@Composable
internal fun StudyRoomScreen(model: StudyRoomViewModel, session: HostSessionSnapshot, detail: ConversationDetail?,
                             targetMessage: String?, navigate: (String, String?, String?) -> Unit, close: () -> Unit,
                             onToggleImmersive: (Boolean) -> Unit, openProviders: () -> Unit,
                             onRoomRequest: (NativeRoomRequest) -> Unit, onSection: (RoomSection) -> Unit, copy: (String) -> Unit) {
    val state by model.state.collectAsState()
    val c = LocalNautilusColors.current
    val haze = rememberHazeState(blurEnabled = Build.VERSION.SDK_INT >= 31)
    val gateway = LocalGateway.current
    var contextOpen by rememberSaveable(model) { mutableStateOf(false) }
    var contextEditing by rememberSaveable(model) { mutableStateOf(false) }
    var contextRefresh by remember(model) { mutableIntStateOf(0) }
    var contextCreationError by remember(model) { mutableStateOf(false) }
    val contextLeaf = if (state.busy && state.runId == null) state.selectionState?.stringOrNull("leaf_id")
        else state.messages.lastOrNull()?.id
    val context = remember(gateway, state.id, contextLeaf, state.contextModelKey, state.selectionState?.obj("source_scope")) {
        RoomContext(gateway, state.id, contextLeaf)
    }
    val trace = state.messages.lastOrNull()?.fields?.obj("generation_trace")
    val compressionStage = if (state.busy) trace?.getAsJsonArray("parts")?.firstOrNull {
        it.isJsonObject && it.asJsonObject.stringOrNull("name") == "context_compaction"
    }?.asJsonObject?.stringOrNull("status") else null
    LaunchedEffect(context, state.ready, state.busy, compressionStage, contextRefresh) {
        if (state.ready && state.id != null) context.load()
    }
    LaunchedEffect(model, contextOpen, contextRefresh) {
        if (contextOpen && state.id == null) {
            contextCreationError = false
            try { model.ensureId() } catch (e: CancellationException) { throw e }
            catch (_: Exception) { contextCreationError = true }
        }
    }
    fun openContext(editor: Boolean) {
        contextEditing = editor
        contextOpen = true
        if (state.id != null && !context.loading) contextRefresh++
    }
    var sidebar by remember { mutableStateOf(false) }
    var clockSheet by rememberSaveable { mutableStateOf(false) }
    val clock = rememberRoomClock(gateway, onStarted = { clockSheet = false }, onError = { clockSheet = true })
    var controls by remember { mutableStateOf(false) }
    var timerBounds by remember { mutableStateOf(Rect.Zero) }
    var roomBounds by remember { mutableStateOf(Rect.Zero) }
    val material = LocalStudyRoomMaterial.current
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
    BackHandler(enabled = controls) { controls = false }
    val pool = remember(model) { roomArtifactPool() }
    DisposableEffect(pool) { onDispose { pool.close() } }
    var lifted by remember(state.id, session.immersiveMode) { mutableStateOf<LiftedMessage?>(null) }
    var editingMessageId by rememberSaveable(state.id) { mutableStateOf<String?>(null) }
    var editValue by rememberSaveable(state.id, stateSaver = TextFieldValue.Saver) { mutableStateOf(TextFieldValue()) }
    BackHandler(enabled = editingMessageId != null) { editingMessageId = null }
    val anchor = lifted
    val selected = anchor?.let { target -> state.messages.firstOrNull { it.id == target.id && (it.role == "user" || it.showsActions) } }
    var closing by remember(lifted) { mutableStateOf(false) }
    val dimmed = selected != null && !closing
    val reduce = reducedMotion()
    val focus = LocalFocusManager.current
    val canRegenerate = !state.busy && state.ready && state.error == null
    val canBranch = canRegenerate && !branching
    val recede = animateFloatAsState(if (dimmed) 1f else 0f,
        tween(if (reduce) 0 else 300, easing = overlayEase), label = "学习室背景")
    var roomTop by remember { mutableFloatStateOf(0f) }
    ArtifactStudioLayer(pool) {
        Box(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
            val backdrop = if (selected != null) Modifier.clearAndSetSemantics { } else Modifier
            Column(Modifier.fillMaxSize().onGloballyPositioned { roomTop = it.positionInWindow().y }
                .then(backdrop)
                .graphicsLayer {
                    val depth = recede.value
                    scaleX = 1f - .014f * depth
                    scaleY = scaleX
                    alpha = 1f - .62f * depth
                }) {
                BoxWithConstraints(Modifier.fillMaxSize().onGloballyPositioned { roomBounds = it.boundsInRoot() }
                    .pointerInput(controls) {
                        if (controls) awaitEachGesture {
                            val down = awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                            if (!timerBounds.contains(down.position + roomBounds.topLeft)) controls = false
                        }
                    }) {
                    val density = LocalDensity.current
                    val imeBottomPx = WindowInsets.ime.getBottom(density)
                    val navPx = WindowInsets.navigationBars.getBottom(density)
                    val imeBottom = with(density) { (imeBottomPx - navPx).coerceAtLeast(0).toDp() }
                    val topBarClearance = 56.dp
                    val list = rememberLazyListState()
                    val scope = rememberCoroutineScope()
                    var dockPx by remember { mutableIntStateOf(0) }
                    val dock = with(density) { dockPx.toDp() }
                    var editBottom by remember(editingMessageId) { mutableFloatStateOf(0f) }
                    var lastEditImePx by remember(editingMessageId) { mutableIntStateOf(imeBottomPx) }
                    val editing = editingMessageId != null
                    val viewportBottom = roomTop + constraints.maxHeight
                    val marginPx = with(density) { 16.dp.toPx() }
                    LaunchedEffect(editingMessageId, viewportBottom, imeBottomPx, navPx, editBottom) {
                        if (editing && editBottom > 0f) {
                            val delta = editScrollOverflow(editBottom, viewportBottom, (imeBottomPx - navPx).coerceAtLeast(0), marginPx)
                            val followsKeyboard = imeBottomPx != lastEditImePx
                            lastEditImePx = imeBottomPx
                            if (delta > .5f) {
                                // Match each inset frame. For a taller field, ease the remaining
                                // distance on successive row placements until its actions are clear.
                                list.scrollBy(if (reduce || followsKeyboard || delta < 3f) delta else delta * .36f)
                            }
                        }
                    }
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
                    var dragged by rememberSaveable { mutableStateOf(false) }
                    LaunchedEffect(list) {
                        list.interactionSource.interactions.first { it is DragInteraction.Start }
                        dragged = true
                    }
                    LaunchedEffect(state.ready, dockPx > 0, count, state.pinTurnNonce, targetMessage, dragged) {
                        if (!state.ready || dockPx == 0 || opened) return@LaunchedEffect
                        if (targetMessage != null && targetIndex < 0 && state.busy) return@LaunchedEffect
                        val landing = roomOpeningIndex(count, state.pinTurnNonce, targetIndex, dragged) ?: return@LaunchedEffect
                        list.scrollToItem(landing, 0)
                        opened = true
                        if (targetMessage == null) {
                            // Images and inline works can settle after the text is measured.
                            // A touch drag or newly submitted turn cancels this opening window.
                            withTimeoutOrNull(2500) {
                                snapshotFlow { list.canScrollForward }.collect { more ->
                                    if (more) list.scrollToItem(count, 0)
                                }
                            }
                        }
                    }
                    LaunchedEffect(state.pinTurnNonce) {
                        if (state.pinTurnNonce > 0 && userIndex >= 0) list.animateScrollToItem(userIndex)
                    }
                    LazyColumn(Modifier.fillMaxSize().hazeSource(haze).roomMaterialBackground(material).nestedScroll(connection)
                        .pointerInput(focus) { detectTapGestures(onTap = { focus.clearFocus() }) }, state = list, userScrollEnabled = selected == null,
                        contentPadding = PaddingValues(top = topBarClearance, start = 14.dp, end = 14.dp, bottom = imeBottom + if (editing) 16.dp else dock)) {
                        studyTurns(state.messages, userIndex, visibleBand) { m ->
                            Column(Modifier.fillMaxWidth().padding(vertical = 8.dp)) {
                                MessageCard(m, session.isNight, canRegenerate, { model.regenerate(m.id) }, copy,
                                    canBranch, { fork(m) }, session.immersiveMode, selected?.id == m.id,
                                    state.selectionState?.obj("model_config")?.stringOrNull("model_id"),
                                    !state.busy && editingMessageId == null,
                                    editValue.takeIf { editingMessageId == m.id }, { editValue = it },
                                    { focus.clearFocus(); editingMessageId = null }, {
                                        if (canRegenerate && editValue.text.isNotBlank()) {
                                            editingMessageId = null
                                            focus.clearFocus()
                                            model.editMessage(m.id, editValue.text.trim())
                                        }
                                    }, { editBottom = it }) { top ->
                                    focus.clearFocus()
                                    lifted = LiftedMessage(m.id, (top - roomTop).roundToInt())
                                }
                                if (showContextDivider(session.immersiveMode, m.id, context.status?.checkpoint?.anchor))
                                    CompactionDivider { openContext(true) }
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
                    androidx.compose.animation.AnimatedVisibility(moreBelow && !editing, Modifier.align(Alignment.BottomEnd).imePadding().padding(end = 16.dp, bottom = dock + 6.dp),
                        enter = fadeIn(), exit = fadeOut()) {
                        Surface(shape = CircleShape, shadowElevation = 2.dp, color = c.card) {
                            IconButton(onClick = { scope.launch {
                                val visibleHeight = (list.layoutInfo.viewportEndOffset - dockPx - (imeBottomPx-navPx).coerceAtLeast(0)).coerceAtLeast(0)
                                list.animateScrollToItem(contentItemCount, -visibleHeight)
                            } }) { Icon(StudyIcons.ArrowDown, "回到底部", tint = c.blue) }
                        }
                    }
                    LaunchedEffect(header.hidden, clock.reading?.status) {
                        if (!showRoomTimer(clock.reading?.status, header.hidden)) controls = false
                    }
                    StudyRoomTopBar(state, detail, model, close, header.hidden, clock, controls,
                        { controls = !controls }, { timerBounds = it }, haze, { focus.clearFocus(); sidebar = true },
                        context.status, { focus.clearFocus(); openContext(false) }, Modifier.align(Alignment.TopCenter), session.immersiveMode, onToggleImmersive) { mapOpen = true }
                    val dockVisibility by animateFloatAsState(if (editing) 0f else 1f,
                        tween(if (reduce) 0 else 180, easing = overlayEase), label = "输入栏")
                    Box(Modifier.align(Alignment.BottomCenter).imePadding().clipToBounds()) {
                        Column(Modifier.graphicsLayer { translationY = size.height * (1f - dockVisibility); alpha = dockVisibility }
                            .then(if (editing) Modifier.clearAndSetSemantics { } else Modifier).onSizeChanged { dockPx = it.height }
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
                            val scrollGlint by remember(list) {
                                derivedStateOf {
                                    val first = list.layoutInfo.visibleItemsInfo.firstOrNull()
                                    ((list.firstVisibleItemIndex + list.firstVisibleItemScrollOffset.toFloat() /
                                        (first?.size ?: 1).coerceAtLeast(1)) / list.layoutInfo.totalItemsCount.coerceAtLeast(1)).coerceIn(0f, 1f)
                                }
                            }
                            StudyQuestionDock(state) { enabled -> RoomComposer(state, session, haze, model, enabled, openProviders,
                                clock, { clockSheet = true }, scrollGlint) }
                        }
                    }
                }
            }
            RoomSidebar(sidebar, state.id, state.title, { sidebar = false }, onSection, onRoomRequest)
            if (anchor != null && selected != null) key(selected.id) {
                if (selected.role == "user") ImmersiveUserBubbleOverlay(selected, anchor.originPx, session.isNight,
                    canRegenerate, copy, onEdit = {
                        lifted = null
                        editValue = TextFieldValue(selected.content, TextRange(selected.content.length))
                        editingMessageId = selected.id
                    }, onClosing = { closing = true }, onDismiss = { lifted = null })
                else ImmersiveAnswerOverlay(selected, anchor.originPx, canRegenerate, { model.regenerate(selected.id) },
                    copy, canBranch, { fork(selected) }, onClosing = { closing = true }, onDismiss = { lifted = null })
            }
        }
    }
    if (contextOpen) ContextSheet(context, contextEditing, { contextEditing = it }, state.busy, { contextRefresh++ },
        contextCreationError, close = { contextOpen = false })
    if (clockSheet) StudyClockSheet(clock) { clockSheet = false }
    val id = state.id
    if (mapOpen && id != null) androidx.compose.ui.window.Dialog(
        onDismissRequest = { mapOpen = false },
        properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false)
    ) {
        BranchMapScreen(gateway, id, onNavigate = { destination, message ->
            mapOpen = false
            navigate(destination, message, null)
        }, onBack = { mapOpen = false }, onRenamed = model::renamed)
    }
}

@Composable
private fun StudyRoomTopBar(state: RoomState, detail: ConversationDetail?, model: StudyRoomViewModel, close: () -> Unit, hidden: Boolean,
                            clock: RoomClock, controls: Boolean, toggle: () -> Unit, bounds: (Rect) -> Unit,
                            haze: HazeState, openSidebar: () -> Unit,
                            context: ContextStatus?, openContext: () -> Unit, modifier: Modifier, immersiveMode: Boolean, onToggleImmersive: (Boolean) -> Unit, showMap: () -> Unit) {
    val c = LocalNautilusColors.current
    var menu by remember { mutableStateOf(false) }
    val reduce = reducedMotion()
    val translate by animateFloatAsState(if (hidden) -1.18f else 0f,
        tween(if (reduce) 0 else 320, easing = CubicBezierEasing(.22f, 1f, .36f, 1f)))
    val fade by animateFloatAsState(if (hidden) 0f else 1f, tween(if (reduce) 0 else 220, easing = FastOutSlowInEasing))
    val scale by animateFloatAsState(if (hidden) .92f else 1f, tween(if (reduce) 0 else 220, easing = FastOutSlowInEasing))
    LaunchedEffect(hidden) { if (hidden) menu = false }
    val gradient = Brush.verticalGradient(0f to c.bg.copy(alpha = .97f),
        .70f to c.bg.copy(alpha = if (LocalStudyRoomMaterial.current.night) .88f else .90f),
        1f to c.bg.copy(alpha = 0f))
    Box(modifier.fillMaxWidth().height(66.dp).graphicsLayer { translationY = size.height * translate; alpha = fade }
        .background(gradient).padding(start = 8.dp, end = 8.dp, bottom = 14.dp)) {
        Box(Modifier.align(Alignment.CenterStart)) { SidebarGlassButton(haze, !hidden, openSidebar) }
        Box(Modifier.align(Alignment.Center).graphicsLayer { scaleX = scale; scaleY = scale }) {
            if (clock.reading?.status in listOf("running", "paused")) {
                TopRoomTimer(clock, haze, controls, !hidden, toggle, Modifier.onGloballyPositioned { bounds(it.boundsInRoot()) })
            }
        }
        Row(Modifier.align(Alignment.CenterEnd), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            ContextRingPill(context, haze, !hidden, openContext)
            Box(Modifier.size(38.dp)) {
                IconButton(onClick = { menu = true }, enabled = !hidden, modifier = Modifier.fillMaxSize()) {
                    Icon(StudyIcons.Ellipsis, "更多", tint = c.ink)
                }
                if (menu && !hidden) StudyRoomMenu(state, detail, model, immersiveMode, onToggleImmersive,
                    onExit = close, dismiss = { menu = false }, showMap = { menu = false; showMap() })
            }
        }
    }
}

@Composable
private fun MessageCard(message: RoomMessage, night: Boolean, canRegenerate: Boolean, retry: () -> Unit, copy: (String) -> Unit,
                        canBranch: Boolean, createBranch: () -> Unit, immersiveMode: Boolean,
                        lifted: Boolean, selectedModelId: String?, canLiftUser: Boolean,
                        editing: TextFieldValue?, onEditChange: (TextFieldValue) -> Unit,
                        cancelEdit: () -> Unit, sendEdit: () -> Unit, reportBottom: (Float) -> Unit, awaken: (Float) -> Unit) {
    val c = LocalNautilusColors.current
    if (message.role == "user") {
        UserMessageRow(message, night, lifted, canLiftUser, editing, onEditChange, cancelEdit, sendEdit, copy, reportBottom, awaken)
    } else {
        val minimal = immersiveMode && message.showsActions
        var top by remember(message.id) { mutableFloatStateOf(0f) }
        val onAwaken by rememberUpdatedState(awaken)
        val gestures = if (minimal) Modifier.onGloballyPositioned { top = it.positionInWindow().y }
            .pointerInput(message.id) { detectTapGestures(onDoubleTap = { onAwaken(top) }) }
            .semantics { customActions = listOf(CustomAccessibilityAction("展开回答") { onAwaken(top); true }) }
        else Modifier
        Column(Modifier.fillMaxWidth().then(gestures).then(if (lifted) Modifier.alpha(0f) else Modifier)) {
            if (!immersiveMode) StudyProcessCard(message)
            val reduced = reducedMotion()
            AnimatedVisibility(visible = showImmersiveBrand(immersiveMode, message.status),
                enter = expandVertically(tween(if (reduced) 0 else 280, easing = overlayEase), expandFrom = Alignment.Top) +
                    fadeIn(tween(if (reduced) 0 else 220)),
                exit = shrinkVertically(tween(if (reduced) 0 else 420, easing = overlayEase), shrinkTowards = Alignment.Top) +
                    fadeOut(tween(if (reduced) 0 else 260)) +
                    scaleOut(tween(if (reduced) 0 else 380, easing = overlayEase), targetScale = .74f)) {
                Box(Modifier.fillMaxWidth().padding(bottom = 12.dp), contentAlignment = Alignment.Center) {
                    val modelId = message.fields.obj("model_config")?.stringOrNull("model_id") ?: selectedModelId
                    StudyBrand(modelId, playing = true, Modifier.size(40.dp))
                }
            }
            if (message.content.isNotEmpty()) StudyMarkdown(message, immersiveMode, copy = copy)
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

// studyTurns appends a zero-height boundary at messages.size, after even a very tall last reply.
internal fun roomOpeningIndex(count: Int, pinNonce: Int, targetIndex: Int, dragged: Boolean): Int? = when {
    count == 0 || pinNonce != 0 || dragged -> null
    targetIndex in 0 until count -> targetIndex
    else -> count
}

internal fun editScrollOverflow(rowBottom: Float, viewportBottom: Float, ime: Int, margin: Float) =
    (rowBottom - (viewportBottom - ime - margin)).coerceAtLeast(0f)

internal fun showImmersiveBrand(immersive: Boolean, status: String) = immersive && status == "streaming"
