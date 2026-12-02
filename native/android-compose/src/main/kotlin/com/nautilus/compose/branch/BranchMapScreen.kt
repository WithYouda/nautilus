package com.nautilus.compose.branch

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException
import kotlin.math.*

@Composable
fun BranchMapScreen(gateway: GatewayRuntimeClient, conversationId: String,
                    onNavigate: (conversationId: String, sourceMessageId: String?) -> Unit, onBack: () -> Unit,
                    modifier: Modifier = Modifier, kind: String = "conversation") {
    key(gateway, conversationId, kind) {
        val api = remember { BranchApi(gateway) }
        var graph by remember { mutableStateOf<BranchGraph?>(null) }
        var error by remember { mutableStateOf(false) }
        var retry by remember { mutableIntStateOf(0) }
        var detail by remember { mutableStateOf<BranchNode?>(null) }
        var left by remember { mutableStateOf<BranchNode?>(null) }
        var right by remember { mutableStateOf<BranchNode?>(null) }
        val c = LocalNautilusColors.current
        LaunchedEffect(retry) {
            error = false
            try { graph = api.getBranchMap(conversationId, kind) }
            catch (cancel: CancellationException) { throw cancel }
            catch (_: Exception) { error = true }
        }
        fun cancelMerge() { left = null; right = null; detail = null }
        fun back() { if (left != null) cancelMerge() else if (detail != null) detail = null else onBack() }
        BackHandler { back() }
        val a = left
        val b = right
        if (a != null && b != null) {
            BranchMergeScreen(api, a, b, conversationId, { id -> onNavigate(id, null) }, ::cancelMerge, modifier, kind)
        } else Column(modifier.fillMaxSize().background(c.bg)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                IconButton(::back) { Icon(Icons.AutoMirrored.Outlined.ArrowBack, "返回") }
                Text(if (a != null) "选择来源 B" else "分支图", Modifier.weight(1f), fontWeight = FontWeight.Bold)
                if (a != null) TextButton(::cancelMerge) { Text("取消合并") }
            }
            val loaded = graph
            if (loaded == null) {
                if (error) TextButton({ retry++ }) { Text("分支图读取失败，点此重试") } else Text("正在读取分支图…")
            } else GraphCanvas(loaded, detail, left, onDetail = { n ->
                if (left != null && n?.available == true && n.id != left?.id) right = n
                else if (left == null) detail = n
            }, onNavigate = onNavigate, onMerge = { left = it; detail = null })
        }
    }
}

@Composable
private fun GraphCanvas(graph: BranchGraph, detail: BranchNode?, left: BranchNode?,
                        onDetail: (BranchNode?) -> Unit, onNavigate: (String, String?) -> Unit,
                        onMerge: (BranchNode) -> Unit) {
    val c = LocalNautilusColors.current
    BoxWithConstraints(Modifier.fillMaxSize().clipToBounds()) {
        val wide = maxWidth >= 600.dp && maxWidth > maxHeight
        val density = LocalDensity.current.density
        val width = maxWidth.value
        val height = maxHeight.value
        var positions by remember(graph, wide) { mutableStateOf(layout(graph.nodes, wide)) }
        val edges = remember(graph) { links(graph.nodes) }
        val paths = remember(edges, positions, wide) { edges.map { it to route(it, positions, wide) } }
        var scale by remember { mutableFloatStateOf(1f) }
        var pan by remember { mutableStateOf(Offset.Zero) }
        fun fit() {
            if (positions.isEmpty()) return
            val xmin = positions.values.minOf { it.x }
            val ymin = positions.values.minOf { it.y }
            val w = positions.values.maxOf { it.x } + nodeWidth - xmin
            val h = positions.values.maxOf { it.y } + nodeHeight - ymin
            scale = minOf((width - 20).coerceAtLeast(1f) / w, (height - 68).coerceAtLeast(1f) / h, 1.14f)
            pan = Offset((width - w * scale) / 2 - xmin * scale, (height - 50 - h * scale) / 2 - ymin * scale)
        }
        LaunchedEffect(graph, wide, width, height) { fit() }
        fun zoom(factor: Float, pivot: Offset) {
            val next = (scale * factor).coerceIn(.035f, 3f)
            pan = pivot + (pan - pivot) * (next / scale)
            scale = next
        }
        fun hit(point: Offset): BranchNode? = graph.nodes.lastOrNull { n ->
            positions[n.id]?.let { bounds(it).contains((point / density - pan) / scale) } == true
        }
        val latestDetail by rememberUpdatedState(onDetail)
        val latestNavigate by rememberUpdatedState(onNavigate)
        val duplicateTitles = remember(graph) { graph.nodes.groupBy { it.title }.filterValues { it.size > 1 } }
        Box(Modifier.fillMaxSize().pointerInput(graph, wide, left) {
            detectTapGestures(onTap = { latestDetail(hit(it)) }, onDoubleTap = { p ->
                hit(p)?.takeIf { it.available }?.let { if (left == null) latestNavigate(it.id, null) else latestDetail(it) }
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
                            // Leave space for independent edge entries, even after a drag.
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
            Canvas(Modifier.fillMaxSize()) {
                paths.forEach { (edge, path) ->
                    for (i in 1 until path.size) drawLine(if (edge.mergeIndex != null) c.red else c.blue,
                        (pan + path[i - 1] * scale) * density, (pan + path[i] * scale) * density,
                        (2.dp.toPx() * scale).coerceAtLeast(1f), StrokeCap.Round)
                }
            }
            graph.nodes.forEach { n ->
                val pos = positions.getValue(n.id) * scale + pan
                val group = duplicateTitles[n.title]
                val sourceIndex = detail?.mergeSources?.indexOfFirst { it.id == n.id } ?: -1
                val mark = when {
                    left?.id == n.id -> "A · "
                    sourceIndex in 0..1 -> if (sourceIndex == 0) "A · " else "B · "
                    group != null -> "${('A'.code + group.indexOf(n)).toChar()} · "
                    else -> ""
                }
                val active = n.id == (detail?.id ?: graph.currentId)
                val shape = RoundedCornerShape((7 * scale).dp)
                Box(Modifier.offset(pos.x.dp, pos.y.dp).size((nodeWidth * scale).dp, (nodeHeight * scale).dp)
                    .background(if (active) c.surface else c.card, shape)
                    .border(if (active) 2.dp else 1.dp, if (!n.mergeSources.isNullOrEmpty()) c.red else c.blue, shape)
                    .semantics { onClick("查看对话详情") { latestDetail(n); true } }
                    .padding(horizontal = (8 * scale).dp), contentAlignment = Alignment.Center) {
                    Text(mark + n.title, maxLines = 2, fontSize = (14 * scale).sp, lineHeight = (17 * scale).sp,
                        overflow = TextOverflow.Ellipsis, color = c.ink)
                }
            }
        }
        if (detail != null) {
            val pos = positions.getValue(detail.id) * scale + pan
            var popupHeight by remember(detail.id) { mutableFloatStateOf(160f) }
            val cardWidth = minOf(244f, width - 12f).coerceAtLeast(1f)
            val below = pos.y + nodeHeight * scale + 4
            val top = if (below + popupHeight < height - 48) below else pos.y - popupHeight - 4
            Surface(Modifier.offset(pos.x.coerceIn(4f, (width - cardWidth - 4).coerceAtLeast(4f)).dp,
                top.coerceIn(0f, (height - popupHeight - 48).coerceAtLeast(0f)).dp).width(cardWidth.dp)
                .onSizeChanged { popupHeight = it.height / density }, shape = RoundedCornerShape(10.dp), shadowElevation = 5.dp) {
                Column(Modifier.heightIn(max = (height - 54).coerceAtLeast(48f).dp).verticalScroll(rememberScrollState()).padding(10.dp)) {
                    Text(detail.title, fontWeight = FontWeight.Bold)
                    detail.excerpt?.let { Text(it, maxLines = 3, overflow = TextOverflow.Ellipsis) }
                    detail.mergeSources?.forEachIndexed { i, s ->
                        TextButton({ onNavigate(s.id, s.sourceId) }, enabled = s.available) {
                            Text("${if (i == 0) "A" else "B"} · ${s.title}", Modifier.weight(1f, fill = false), maxLines = 1)
                            JumpMark()
                        }
                    }
                    if (detail.parentId != null && detail.sourceId != null)
                        TextButton({ onNavigate(detail.parentId, detail.sourceId) }) { Text("来源原文"); JumpMark() }
                    Row {
                        TextButton({ onNavigate(detail.id, null) }, enabled = detail.available) { Text("打开"); JumpMark() }
                        TextButton({ onMerge(detail) }, enabled = detail.available && graph.nodes.count { it.available } > 1) { Text("合并") }
                        TextButton({ onDetail(null) }) { Text("取消") }
                    }
                }
            }
        }
        Row(Modifier.align(Alignment.BottomCenter).background(c.card, RoundedCornerShape(20.dp)), verticalAlignment = Alignment.CenterVertically) {
            IconButton({ zoom(1 / 1.2f, Offset(width, height) / 2f) }) { Icon(Icons.Outlined.Remove, "缩小") }
            Text("${(scale * 100).roundToInt()}%")
            IconButton({ zoom(1.2f, Offset(width, height) / 2f) }) { Icon(Icons.Outlined.Add, "放大") }
            IconButton(::fit) { Icon(Icons.Outlined.FitScreen, "适应画布") }
        }
    }
}
