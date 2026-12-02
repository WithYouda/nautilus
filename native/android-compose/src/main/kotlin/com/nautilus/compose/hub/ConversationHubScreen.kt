package com.nautilus.compose.hub

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import androidx.compose.ui.zIndex
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.first
import kotlin.math.*

private val kinds = mapOf("independent" to "普通学习", "task" to "任务学习", "plan" to "规划对话",
    "coach" to "老师对话", "discussion" to "题目讨论")
private val sorts = mapOf("recent" to "最近聊天", "oldest" to "最早聊天", "newest" to "最近创建",
    "first" to "最早创建", "manual" to "手动排序")

private fun List<String>.toggle(value: String) = if (value in this) this - value else this + value

@Composable
fun ConversationHubScreen(
    gateway: GatewayRuntimeClient, deleteSpeed: Float,
    onOpenConversation: (conversationId: String?, title: String?, scope: String, targetId: String?, newConversation: Boolean) -> Unit,
    onOpenBranchMap: ((conversationId: String) -> Unit)? = null, modifier: Modifier = Modifier,
) {
    key(gateway) { ConversationHubContent(gateway, deleteSpeed, onOpenConversation, onOpenBranchMap, modifier) }
}

@Composable
private fun ConversationHubContent(
    gateway: GatewayRuntimeClient, deleteSpeed: Float,
    onOpenConversation: (String?, String?, String, String?, Boolean) -> Unit,
    onOpenBranchMap: ((String) -> Unit)?, modifier: Modifier,
) {
    val scope = rememberCoroutineScope()
    val vm = remember(gateway) { ConversationHubViewModel(ConversationHubApi(gateway), scope) }
    val c = LocalNautilusColors.current
    // Preserve a white glyph on the theme red in either palette.
    val redButton = remember(c.red) {
        var color = c.red
        while (1.05f / (color.luminance() + .05f) < 7f) color = lerp(color, Color.Black, .08f)
        color
    }
    val data = vm.data
    val filters = data?.filters ?: HubFilters()
    var query by remember { mutableStateOf("") }
    var collection by remember { mutableStateOf("inbox") }
    var sorting by remember { mutableStateOf(false) }
    var dragOrder by remember { mutableStateOf<List<HubRow>?>(null) }
    var filterOpen by remember { mutableStateOf(false) }
    var categoryMenu by remember { mutableStateOf<HubCategory?>(null) }
    var editing by remember { mutableStateOf<String?>(null) }
    var editValue by remember { mutableStateOf("") }
    var editRow by remember { mutableStateOf<HubRow?>(null) }
    var editCategory by remember { mutableStateOf<HubCategory?>(null) }
    var purge by remember { mutableStateOf<HubRow?>(null) }
    var added by remember { mutableStateOf<String?>(null) }
    val tabs = rememberScrollState()
    val listState = rememberLazyListState()
    val snack = remember { SnackbarHostState() }
    val enabled = !vm.busy && vm.exiting == null
    val visible = remember(data, collection, query) { data?.visible(collection, query).orEmpty() }
    val shown = dragOrder ?: visible
    LaunchedEffect(vm) { vm.run { vm.refresh() } }
    LaunchedEffect(added, data?.categories) {
        if (added != null && data?.categories?.any { it.id == added } == true) {
            withFrameNanos { }
            tabs.animateScrollTo(tabs.maxValue)
            added = null
        }
    }
    LaunchedEffect(vm.undo) {
        vm.undo?.let { row ->
            if (snack.showSnackbar("已移入垃圾桶", "撤销", duration = SnackbarDuration.Short) == SnackbarResult.ActionPerformed)
                snapshotFlow { !vm.busy && vm.exiting == null }.first { it }.let { vm.move(row, "restore") }
            else vm.undo = null
        }
    }
    val exit = vm.exiting
    LaunchedEffect(exit) {
        if (exit != null) snapshotFlow { listState.layoutInfo.visibleItemsInfo.none { it.key == exit.key } }
            .collect { offscreen -> if (offscreen && vm.exiting == exit) vm.finishExit() }
    }
    fun switch(to: String) { collection = to; sorting = false; dragOrder = null }
    fun saveFilter(f: HubFilters) {
        vm.mutate {
            if (f.sort == "manual" && filters.sort != "manual")
                vm.api.order(ordered(data?.items.orEmpty().filter { it.collection == "inbox" }, filters.sort))
            vm.api.filters(f)
        }
    }
    BackHandler(sorting || collection != "inbox") { if (sorting) sorting = false else switch("inbox") }

    Box(modifier.fillMaxSize().background(c.bg)) {
        Column(Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
            Row(Modifier.fillMaxWidth().height(58.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("/", color = c.red, fontSize = 26.sp, fontWeight = FontWeight.Black)
                Text("/", color = c.blue, fontSize = 26.sp, fontWeight = FontWeight.Black)
                Text(" 学习室", Modifier.weight(1f), color = c.ink, style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                IconButton({ onOpenConversation(null, null, "independent", null, true) },
                    Modifier.background(redButton, CircleShape), enabled = enabled) {
                    Icon(Icons.Outlined.Add, "新对话", tint = Color.White)
                }
            }
            Box(Modifier.fillMaxWidth()) {
                OutlinedTextField(query, { query = it }, Modifier.fillMaxWidth(), enabled = !sorting && enabled,
                    singleLine = true, label = { Text("查找对话") }, leadingIcon = { Icon(Icons.Outlined.Search, null) },
                    trailingIcon = { IconButton({ filterOpen = true }, enabled = collection == "inbox" && !sorting && enabled) {
                        Icon(Icons.Outlined.Tune, "筛选与排序")
                    } })
                Box(Modifier.align(Alignment.BottomEnd)) {
                    DropdownMenu(filterOpen, { filterOpen = false }, Modifier.width(220.dp).heightIn(max = 420.dp)) {
                        @Composable fun option(label: String, active: Boolean, action: () -> Unit) {
                            DropdownMenuItem(text = { Text(label) }, enabled = enabled, trailingIcon = {
                                if (active) Icon(Icons.Outlined.Check, "已选")
                            }, onClick = action)
                        }
                        Text("分类", Modifier.padding(12.dp))
                        data?.categories?.forEach { cat -> option(cat.name, cat.id in filters.categories) {
                            saveFilter(filters.copy(categories = filters.categories.toggle(cat.id))) } }
                        Text("对话类型", Modifier.padding(12.dp))
                        kinds.forEach { (id, name) -> option(name, id in filters.types) { saveFilter(filters.copy(types = filters.types.toggle(id))) } }
                        Text("聊天时间", Modifier.padding(12.dp))
                        mapOf(0 to "不限", 1 to "今天", 7 to "近7天", 30 to "近30天").forEach { (n, name) ->
                            option(name, filters.days == n) { saveFilter(filters.copy(days = n)) }
                        }
                        Text("排序", Modifier.padding(12.dp))
                        sorts.forEach { (id, name) -> option(name, filters.sort == id) { saveFilter(filters.copy(sort = id)) } }
                        option("恢复默认", false) { saveFilter(HubFilters()); filterOpen = false }
                    }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Row(Modifier.weight(1f).horizontalScroll(tabs), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    FilterChip(collection == "inbox" && filters.categories.isEmpty(), {
                        switch("inbox"); saveFilter(filters.copy(categories = emptyList()))
                    }, { Text("全部") }, enabled = enabled && !sorting,
                        colors = FilterChipDefaults.filterChipColors(containerColor = c.surface, labelColor = c.ink,
                            selectedContainerColor = c.ink, selectedLabelColor = c.bg))
                    data?.categories?.forEach { cat ->
                        Box {
                            Surface(shape = CircleShape, color = if (collection == "inbox" && cat.id in filters.categories) c.ink else c.surface,
                                modifier = Modifier.padding(vertical = 6.dp).combinedClickable(enabled = enabled && !sorting,
                                    onLongClick = { categoryMenu = cat }, onClick = {
                                        switch("inbox"); saveFilter(filters.copy(categories = listOf(cat.id)))
                                    })) {
                                Text(cat.name, Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                                    color = if (collection == "inbox" && cat.id in filters.categories) c.bg else c.ink)
                            }
                            DropdownMenu(categoryMenu == cat, { categoryMenu = null }) {
                                DropdownMenuItem({ Text("改名") }, { editCategory = cat; editValue = cat.name; editing = "分类名称"; categoryMenu = null })
                                DropdownMenuItem({ Text("删除分类") }, { vm.mutate { vm.api.deleteCategory(cat.id) }; categoryMenu = null })
                            }
                        }
                    }
                }
                TextButton({ editCategory = null; editValue = ""; editing = "分类名称" }, enabled = enabled && !sorting) { Text("+ 分类") }
                IconButton({ switch(if (collection == "archive") "inbox" else "archive") }, enabled = enabled) {
                    Icon(Icons.Outlined.Archive, "归档", tint = if (collection == "archive") c.blue else c.ink)
                }
                IconButton({ switch(if (collection == "trash") "inbox" else "trash") }, enabled = enabled) {
                    Icon(Icons.Outlined.DeleteOutline, "垃圾桶", tint = if (collection == "trash") c.blue else c.ink)
                }
            }
            if (collection != "inbox") Text(if (collection == "trash") "垃圾桶" else "已归档", color = c.ink)
            if (sorting) TextButton({ sorting = false }, enabled = enabled) { Text("完成排序") }
            if (vm.notice.isNotBlank()) Row(verticalAlignment = Alignment.CenterVertically) {
                Text(vm.notice, Modifier.weight(1f)); TextButton({ vm.run { vm.refresh() } }) { Text("刷新") }
            }
            if (shown.isEmpty()) Text(if (data == null && vm.notice.isBlank()) "正在读取对话…" else if (data == null) "" else "没有符合条件的对话", Modifier.padding(vertical = 18.dp))
            val density = LocalDensity.current
            val rowHeight = with(density) { 66.dp.toPx() }
            val motion = !reducedMotion()
            val jiggle = remember { Animatable(0f) }
            LaunchedEffect(sorting) {
                jiggle.snapTo(0f)
                if (sorting && motion) jiggle.animateTo(0f, keyframes { durationMillis = 330; -.6f at 80; .55f at 170; -.2f at 250 })
            }
            LazyColumn(state = listState, modifier = Modifier.weight(1f).graphicsLayer { rotationZ = jiggle.value }) {
                items(shown, key = { it.key }) { row ->
                    var drag by remember { mutableFloatStateOf(0f) }
                    val latest by rememberUpdatedState(shown)
                    val reorderHandle = Modifier.pointerInput(row.key, sorting, enabled) {
                        if (!sorting || !enabled) return@pointerInput
                        detectVerticalDragGestures(onDragStart = { dragOrder = latest }, onDragCancel = { dragOrder = null; drag = 0f },
                            onDragEnd = {
                                val final = dragOrder
                                if (final != null && final != visible) {
                                    val orderedVisible = final.iterator()
                                    val keys = final.mapTo(hashSetOf()) { it.key }
                                    val all = ordered(data!!.items.filter { it.collection == "inbox" }, "manual")
                                    vm.run {
                                        try { vm.api.order(all.map { if (it.key in keys) orderedVisible.next() else it }); vm.refresh() }
                                        finally { dragOrder = null }
                                    }
                                } else dragOrder = null
                                drag = 0f
                            }) { change, delta ->
                            change.consume()
                            drag += delta
                            val rows = dragOrder.orEmpty().toMutableList()
                            val from = rows.indexOfFirst { it.key == row.key }
                            val distance = (drag / rowHeight).roundToInt()
                            val peers = rows.indices.filter { rows[it].pinned == row.pinned }
                            if (distance != 0 && from >= 0) {
                                val to = (from + distance).coerceIn(peers.first(), peers.last())
                                rows.add(to, rows.removeAt(from)); dragOrder = rows
                                drag -= (to - from) * rowHeight
                            }
                        }
                    }
                    val placement = if (motion && drag == 0f) Modifier.animateItem(fadeInSpec = null, fadeOutSpec = null) else Modifier
                    DissolveExitBox(row.key == exit?.key, deleteSpeed, vm::finishExit,
                        placement.zIndex(if (drag != 0f || row.key == exit?.key) 1f else 0f).graphicsLayer { translationY = drag }) {
                        HubItem(row, data?.categories.orEmpty(), enabled, sorting, reorderHandle, redButton,
                            onOpen = { vm.run {
                                val destination = vm.api.destination(row)
                                onOpenConversation(row.id, row.title, destination.scope, destination.targetId, false)
                            } },
                            onMap = onOpenBranchMap?.takeIf { row.source == "conversation" }?.let { { it(row.id) } },
                            onRename = { editRow = row; editValue = row.title; editing = "对话标题" },
                            onOrganize = { op, v -> vm.mutate { vm.api.organize(row, op, v) } },
                            onMove = { vm.move(row, it) }, onPurge = { purge = row },
                            onSort = { vm.run {
                                if (filters.sort != "manual") {
                                    vm.api.order(ordered(data!!.items.filter { it.collection == "inbox" }, filters.sort))
                                    vm.api.filters(filters.copy(sort = "manual")); vm.refresh()
                                }
                                sorting = true
                            } })
                    }
                }
            }
        }
        SnackbarHost(snack, Modifier.align(Alignment.BottomCenter))
    }
    editing?.let { label ->
        AlertDialog(onDismissRequest = { editing = null }, title = { Text(label) },
            text = { OutlinedTextField(editValue, { editValue = it.take(if (label == "分类名称") 80 else 120) }, singleLine = true) },
            dismissButton = { TextButton({ editing = null }) { Text("取消") } },
            confirmButton = { TextButton({
                val name = editValue.trim()
                val category = editCategory
                val row = editRow
                vm.mutate {
                    if (label == "分类名称") {
                        val id = vm.api.saveCategory(name, category?.id)
                        if (category == null) added = id
                    } else if (row != null) vm.api.organize(row, "rename", name)
                    editing = null
                }
            }, enabled = enabled && editValue.isNotBlank()) { Text("保存") } })
    }
    purge?.let { row ->
        var scopeInfo by remember(row.key) { mutableStateOf<HubPurgeScope?>(null) }
        var scopeError by remember(row.key) { mutableStateOf(false) }
        var retry by remember(row.key) { mutableIntStateOf(0) }
        LaunchedEffect(row.key, retry) {
            scopeError = false
            try { scopeInfo = vm.api.purgeScope(row) }
            catch (cancel: CancellationException) { throw cancel }
            catch (_: Exception) { scopeError = true }
        }
        AlertDialog({ purge = null }, title = { Text("永久删除对话？") }, text = {
            Column {
                Text("「${row.title}」将被永久删除，无法还原。")
                when {
                    scopeError -> TextButton({ retry++ }) { Text("无法核对清除范围，点此重试") }
                    scopeInfo == null -> Text("正在核对清除范围…")
                    scopeInfo?.enabled == true -> Text("涉及 ${scopeInfo?.targetDevices.orEmpty().size} 台设备，离线设备将在下次连接时清除。")
                }
            }
        }, dismissButton = { TextButton({ purge = null }) { Text("取消") } },
            confirmButton = { Button({
                val confirmed = scopeInfo ?: return@Button
                purge = null
                vm.purge(row.copy(confirmedPurgeDigest = confirmed.digest.takeIf { confirmed.enabled }))
            }, enabled = enabled && scopeInfo?.let { !it.enabled || !it.digest.isNullOrBlank() } == true,
                colors = ButtonDefaults.buttonColors(containerColor = redButton)) { Text("永久删除", color = Color.White) } })
    }
}

@Composable
private fun HubItem(row: HubRow, categories: List<HubCategory>, enabled: Boolean, sorting: Boolean,
                    reorderHandle: Modifier, red: Color, onOpen: () -> Unit, onMap: (() -> Unit)?,
                    onRename: () -> Unit, onOrganize: (String, Any?) -> Unit, onMove: (String) -> Unit,
                    onPurge: () -> Unit, onSort: () -> Unit) {
    val c = LocalNautilusColors.current
    var menu by remember { mutableStateOf("") }
    var shift by remember(row.collection, enabled, sorting) { mutableFloatStateOf(0f) }
    val move by rememberUpdatedState(onMove)
    Box(Modifier.fillMaxWidth().height(66.dp).clipToBounds()) {
        if (shift < 0) Box(Modifier.matchParentSize().background(red), contentAlignment = Alignment.CenterEnd) {
            IconButton({ onMove("trash") }, enabled = enabled) { Icon(Icons.Outlined.Delete, "移入垃圾桶", tint = Color.White) }
        }
        Row(Modifier.fillMaxSize().offset { IntOffset(shift.roundToInt(), 0) }.background(c.bg)
            .pointerInput(enabled, sorting, row.collection) {
                if (enabled && !sorting && row.collection != "trash") detectHorizontalDragGestures(
                    onDragCancel = { shift = 0f }, onDragEnd = {
                        if (-shift >= size.width * .56f) { shift = 0f; move("trash") }
                        else shift = if (shift < -28.dp.toPx()) -64.dp.toPx() else 0f
                    }) { change, dx -> change.consume(); shift = (shift + dx).coerceIn(-size.width.toFloat(), 0f) }
            }.combinedClickable(enabled = enabled && !sorting, onLongClick = { shift = 0f; menu = "row" },
                onClick = { if (shift != 0f) shift = 0f else if (row.collection == "trash") menu = "row" else onOpen() })
            .padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                if (row.pinned) Icon(Icons.Outlined.PushPin, "已置顶", Modifier.size(14.dp), tint = c.blue)
                Text(row.title, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.ink, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val tag = listOfNotNull(kinds[row.kind]?.takeIf { row.kind != "independent" }, categories.find { it.id == row.categoryId }?.name).joinToString(" · ")
                if (tag.isNotEmpty()) Text(tag, fontSize = 12.sp, maxLines = 1, color = c.inkSecondary)
            }
            if (sorting) Icon(Icons.Outlined.DragHandle, "移动位置", reorderHandle.size(48.dp).padding(10.dp))
            else if (row.collection != "inbox") IconButton({ menu = "row" }, enabled = enabled) { Icon(Icons.Outlined.MoreHoriz, "对话操作") }
        }
        HorizontalDivider(Modifier.align(Alignment.BottomCenter), color = c.line)
        DropdownMenu(menu.isNotEmpty(), { menu = "" }, Modifier.width(188.dp)) {
            @Composable fun entry(name: String, action: () -> Unit) {
                DropdownMenuItem({ Text(name) }, { menu = ""; action() })
            }
            when {
                menu == "categories" -> {
                    entry("无分类") { onOrganize("category", null) }
                    categories.forEach { cat -> entry((if (cat.id == row.categoryId) "✓ " else "") + cat.name) {
                        onOrganize("category", cat.id.takeUnless { it == row.categoryId })
                    } }
                }
                row.collection == "trash" -> {
                    entry(if (row.status == "archived") "还原到已归档" else "还原到学习室") { onMove("restore") }
                    entry("永久删除", onPurge)
                }
                row.collection == "archive" -> { entry("移回学习室") { onMove("unarchive") }; entry("删除") { onMove("trash") } }
                else -> {
                    entry("改名", onRename)
                    entry(if (row.pinned) "取消置顶" else "置顶") { onOrganize("pin", !row.pinned) }
                    entry("调整分类") { menu = "categories" }
                    entry("排序", onSort)
                    if (onMap != null) entry("分支图", onMap)
                    entry("归档") { onMove("archive") }
                    entry("删除") { onMove("trash") }
                }
            }
        }
    }
}
