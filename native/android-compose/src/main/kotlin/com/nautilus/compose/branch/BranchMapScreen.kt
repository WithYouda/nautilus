package com.nautilus.compose.branch

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.room.StudyIcons
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

@Composable
fun BranchMapScreen(gateway: GatewayRuntimeClient, conversationId: String,
                    onNavigate: (conversationId: String, sourceMessageId: String?) -> Unit, onBack: () -> Unit,
                    modifier: Modifier = Modifier, kind: String = "conversation",
                    onRenamed: (String, String) -> Unit = { _, _ -> }) {
    key(gateway, conversationId, kind) {
        val api = remember { BranchApi(gateway) }
        var graph by remember { mutableStateOf<BranchGraph?>(null) }
        var error by remember { mutableStateOf(false) }
        var retry by remember { mutableIntStateOf(0) }
        var detailId by remember { mutableStateOf<String?>(null) }
        var picking by remember { mutableStateOf(false) }
        var picks by remember { mutableStateOf(emptyList<String>()) }
        var comparing by remember { mutableStateOf(false) }
        var renaming by remember { mutableStateOf(false) }
        var savingTitle by remember { mutableStateOf(false) }
        var titleError by remember { mutableStateOf(false) }
        val scope = rememberCoroutineScope()
        val c = LocalNautilusColors.current
        LaunchedEffect(retry) {
            error = false
            try { graph = api.getBranchMap(conversationId, kind) }
            catch (cancel: CancellationException) { throw cancel }
            catch (_: Exception) { error = true }
        }
        fun select(id: String?) {
            detailId = id
            renaming = false
            titleError = false
        }
        fun cancelMerge() { comparing = false; picking = false; picks = emptyList(); select(null) }
        fun back() {
            when {
                savingTitle -> Unit
                renaming -> renaming = false
                picking -> cancelMerge()
                detailId != null -> select(null)
                else -> onBack()
            }
        }
        BackHandler(enabled = !comparing) { back() }
        val loaded = graph
        if (comparing && loaded != null) {
            val (left, right) = picks.map { id -> loaded.nodes.first { it.id == id } }
            BranchMergeScreen(api, left, right, conversationId, { onNavigate(it, null) }, ::cancelMerge,
                modifier, kind, onBack = { comparing = false })
        } else Column(modifier.fillMaxSize().background(c.bg)) {
            val heading = when {
                !picking -> "分支图"
                picks.isEmpty() -> "选择来源 A"
                picks.size == 1 -> "选择来源 B"
                else -> "已选两条来源"
            }
            BranchHeader(heading, ::back, !savingTitle) {
                if (picking) BranchButton("取消合并", ::cancelMerge)
                BranchButton(if (picking) "比较来源" else "合并对话", {
                    if (picking) comparing = true
                    else { select(null); picking = true }
                }, enabled = !savingTitle && (if (picking) picks.size == 2 else (loaded?.nodes?.count { it.available } ?: 0) > 1),
                    background = c.deep, tint = c.onDeep, icon = if (picking) null else branchMergeIcon)
            }
            if (loaded == null) {
                if (error) BranchButton("分支图读取失败，点此重试", { retry++ })
                else BranchText("正在读取分支图…", 14f, Modifier.padding(16.dp), c.muted)
            } else {
                val detail = loaded.nodes.find { it.id == detailId }
                GraphCanvas(loaded, detail, picking, picks, onTap = { node ->
                    if (!savingTitle) {
                        if (!picking) select(node?.id?.takeUnless { it == detailId })
                        else if (node?.available == true) picks = toggleSource(picks, node.id)
                    }
                }, onNavigate = onNavigate) { node ->
                    NodePopup(node, renaming, savingTitle, titleError, loaded.nodes.count { it.available } > 1,
                        onNavigate = onNavigate, startMerge = { select(null); picks = listOf(node.id); picking = true },
                        rename = { renaming = true }, cancelRename = { renaming = false; titleError = false },
                        save = { value ->
                            if (!savingTitle) {
                                savingTitle = true; titleError = false
                                scope.launch {
                                    try {
                                        val savedTitle = api.renameNode(node.id, value, kind)
                                        graph = graph?.renamed(node.id, savedTitle)
                                        renaming = false
                                        onRenamed(node.id, savedTitle)
                                    } catch (cancel: CancellationException) { throw cancel }
                                    catch (_: Exception) { titleError = true }
                                    finally { savingTitle = false }
                                }
                            }
                        }, parentAvailable = loaded.nodes.any { it.id == node.parentId && it.available })
                }
            }
        }
    }
}

internal fun toggleSource(picks: List<String>, id: String): List<String> = when {
    id in picks -> picks - id
    picks.size < 2 -> picks + id
    else -> listOf(picks.first(), id)
}

@Composable
private fun GraphCanvas(graph: BranchGraph, detail: BranchNode?, picking: Boolean, picks: List<String>,
                        onTap: (BranchNode?) -> Unit, onNavigate: (String, String?) -> Unit,
                        popup: @Composable (BranchNode) -> Unit) {
    val c = LocalNautilusColors.current
    BoxWithConstraints(Modifier.fillMaxSize().clipToBounds().background(c.board)) {
        val wide = maxWidth >= 600.dp && maxWidth > maxHeight
        val density = LocalDensity.current.density
        val width = maxWidth.value
        val height = maxHeight.value
        val edges = remember(graph) { links(graph.nodes) }
        val ids = remember(graph) { graph.nodes.map { it.id } }
        var positions by remember(ids, edges, wide) { mutableStateOf(layout(graph.nodes, wide)) }
        val wires = remember(edges, positions, wide) { edges.mapNotNull { wire(it, positions, wide) } }
        var scale by remember { mutableFloatStateOf(1f) }
        var pan by remember { mutableStateOf(Offset.Zero) }
        fun fit() {
            if (positions.isEmpty()) return
            val xmin = positions.values.minOf { it.x }
            val ymin = positions.values.minOf { it.y }
            val w = positions.values.maxOf { it.x } + nodeWidth - xmin
            val h = positions.values.maxOf { it.y } + nodeHeight - ymin
            scale = minOf((width - 32).coerceAtLeast(1f) / w, (height - 108).coerceAtLeast(1f) / h, 1f)
            pan = Offset((width - w * scale) / 2 - xmin * scale, 54 - ymin * scale)
        }
        LaunchedEffect(ids, edges, wide, width, height) { fit() }
        fun zoom(factor: Float, pivot: Offset) {
            val next = (scale * factor).coerceIn(minOf(scale, .035f), 3f)
            pan = pivot + (pan - pivot) * (next / scale)
            scale = next
        }
        fun hit(point: Offset): BranchNode? = graph.nodes.lastOrNull { n ->
            positions[n.id]?.let { bounds(it).contains((point / density - pan) / scale) } == true
        }
        val latestTap by rememberUpdatedState(onTap)
        val latestNavigate by rememberUpdatedState(onNavigate)
        val duplicateTitles = remember(graph) { graph.nodes.groupBy { it.title }.filterValues { it.size > 1 } }
        Box(Modifier.fillMaxSize().pointerInput(graph, wide, picking, density) {
            detectTapGestures(onTap = { latestTap(hit(it)) }, onDoubleTap = { point ->
                hit(point)?.takeIf { it.available }?.let { if (picking) latestTap(it) else latestNavigate(it.id, null) }
            })
        }.pointerInput(graph, wide, density) {
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = false)
                var node = hit(down.position)
                var moving = false
                var total = Offset.Zero
                do {
                    val event = awaitPointerEvent()
                    val delta = event.calculatePan()
                    total += delta
                    val pinch = event.changes.count { it.pressed } > 1
                    if (pinch) node = null
                    if (pinch || total.getDistance() > viewConfiguration.touchSlop) moving = true
                    if (moving && event.changes.any { it.pressed }) {
                        val id = node?.id
                        if (id != null) {
                            val next = positions.getValue(id) + delta / (density * scale)
                            if (positions.none { (other, p) -> other != id && bounds(p).inflate(18f).overlaps(bounds(next)) })
                                positions = positions + (id to next)
                        } else {
                            if (pinch) zoom(event.calculateZoom(), event.calculateCentroid(useCurrent = false) / density)
                            pan += delta / density
                        }
                        event.changes.forEach { it.consume() }
                    }
                } while (event.changes.any { it.pressed })
            }
        }) {
            WireCanvas(wires, pan, scale, wide)
            graph.nodes.forEach { node ->
                val pos = positions.getValue(node.id) * scale + pan
                val sourceIndex = detail?.mergeSources?.indexOfFirst { it.id == node.id } ?: -1
                val ticket = if (picking) picks.indexOf(node.id) else sourceIndex
                val sameTitle = duplicateTitles[node.title]
                val displayTitle = if (sameTitle != null && ticket < 0) "${('A'.code + sameTitle.indexOf(node)).toChar()} · ${node.title}" else node.title
                GraphNode(node, displayTitle, node.id == graph.currentId, node.id == detail?.id || node.id in picks, ticket, scale,
                    Modifier.offset(pos.x.dp, pos.y.dp).wrapContentSize(Alignment.TopStart, unbounded = true)
                        .semantics(mergeDescendants = true) { onClick(if (picking) "选择来源" else "查看对话详情") { latestTap(node); true } })
            }
        }
        GraphLegend(Modifier.align(Alignment.TopStart).padding(start = 14.dp, top = 12.dp))
        if (detail != null) key(detail.id) {
            val pos = positions.getValue(detail.id) * scale + pan
            var popupHeight by remember { mutableFloatStateOf(76f) }
            val cardWidth = minOf(224f, width - 16f).coerceAtLeast(1f)
            val below = pos.y + nodeHeight * scale + 10f
            val top = if (below + popupHeight < height - 54f) below else pos.y - popupHeight - 8f
            val shape = RoundedCornerShape(10.dp)
            Surface(Modifier.offset((pos.x - 16).coerceIn(8f, (width - cardWidth - 8).coerceAtLeast(8f)).dp,
                top.coerceIn(0f, (height - popupHeight - 54).coerceAtLeast(0f)).dp).width(cardWidth.dp)
                .onSizeChanged { popupHeight = it.height / density }, shape = shape, color = c.card,
                border = BorderStroke(1.dp, c.nodeLine), shadowElevation = 8.dp) {
                Column(Modifier.heightIn(max = (height - 54f).coerceAtLeast(48f).dp)
                    .verticalScroll(rememberScrollState()).padding(horizontal = 10.dp, vertical = 9.dp)) { popup(detail) }
            }
        }
        val toolShape = RoundedCornerShape(7.dp)
        Row(Modifier.align(Alignment.BottomCenter).padding(bottom = 12.dp).shadow(3.dp, toolShape)
            .background(c.card, toolShape).border(1.dp, c.line, toolShape), verticalAlignment = Alignment.CenterVertically) {
            BranchIconButton(branchMinusIcon, "缩小", { zoom(1f / 1.2f, Offset(width, height) / 2f) }, box = 34.dp)
            Box(Modifier.widthIn(min = 38.dp), contentAlignment = Alignment.Center) {
                BranchText("${(scale * 100).roundToInt()}%", 11.5f, color = c.inkSecondary, weight = FontWeight.SemiBold)
            }
            BranchIconButton(StudyIcons.Plus, "放大", { zoom(1.2f, Offset(width, height) / 2f) }, box = 34.dp)
            Spacer(Modifier.size(1.dp, 32.dp).background(c.line))
            BranchIconButton(branchFitIcon, "适应画布", ::fit, box = 34.dp)
        }
    }
}

@Composable
private fun NodePopup(node: BranchNode, editing: Boolean, saving: Boolean, error: Boolean, canMerge: Boolean,
                      onNavigate: (String, String?) -> Unit, startMerge: () -> Unit, rename: () -> Unit,
                      cancelRename: () -> Unit, save: (String) -> Unit, parentAvailable: Boolean) {
    val c = LocalNautilusColors.current
    if (editing) {
        val focus = remember { FocusRequester() }
        var draft by remember(node.id) { mutableStateOf(TextFieldValue(node.title, TextRange(0, node.title.length))) }
        BasicTextField(draft, { if (it.text.length <= 60) draft = it }, Modifier.fillMaxWidth().focusRequester(focus)
            .border(1.dp, c.blue, RoundedCornerShape(6.dp)).background(c.surface, RoundedCornerShape(6.dp)).padding(8.dp)
            .semantics { contentDescription = "对话标题" }, enabled = !saving, singleLine = true, cursorBrush = SolidColor(c.blue),
            textStyle = TextStyle(color = c.ink, fontSize = 13.sp))
        LaunchedEffect(Unit) { focus.requestFocus() }
        if (error) BranchText("标题保存失败，请重试。", 12f, color = c.red)
        Spacer(Modifier.height(7.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            BranchButton("保存标题", { save(draft.text.trim()) }, Modifier.weight(1f),
                enabled = !saving && draft.text.isNotBlank(), background = c.blueSoft)
            BranchButton("取消", cancelRename, enabled = !saving, tint = c.inkSecondary, outline = c.line)
        }
    } else {
        val merged = node.mergeSources.orEmpty()
        merged.forEachIndexed { i, source ->
            OriginLink(source.title, if (i == 0) "A" else "B", source.available) { onNavigate(source.id, source.sourceId) }
        }
        val hasLocation = merged.isEmpty() && node.parentId != null && node.sourceId != null
        if (hasLocation) OriginLink("查看分出位置", null, parentAvailable) { onNavigate(node.parentId!!, node.sourceId) }
        if (merged.isNotEmpty() || hasLocation) {
            Spacer(Modifier.height(5.dp))
            HorizontalDivider(color = c.line)
            Spacer(Modifier.height(8.dp))
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            BranchButton("打开对话", { onNavigate(node.id, null) }, Modifier.weight(1f), enabled = node.available, background = c.blueSoft, jump = true)
            BranchIconButton(StudyIcons.Pencil, "重命名", rename, 34.dp, 15.dp, c.inkSecondary, node.available,
                Modifier.border(1.dp, c.line, RoundedCornerShape(6.dp)))
            BranchButton("合并", startMerge, enabled = node.available && canMerge, tint = c.inkSecondary, outline = c.line)
        }
    }
}

@Composable
private fun OriginLink(label: String, side: String?, enabled: Boolean, click: () -> Unit) {
    val c = LocalNautilusColors.current
    Row(Modifier.fillMaxWidth().alpha(if (enabled) 1f else .5f).clickable(enabled, role = Role.Button, onClick = click)
        .padding(vertical = 4.dp, horizontal = 2.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(7.dp)) {
        if (side != null) SourceBadge(side)
        BranchText(label, 12.5f, Modifier.weight(1f), c.inkSecondary, FontWeight.Medium, maxLines = 1)
        BranchJump()
    }
}
