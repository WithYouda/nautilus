package com.nautilus.compose.room

import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.gestures.snapping.rememberSnapFlingBehavior
import androidx.compose.ui.graphics.*
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.rememberTextMeasurer
import kotlin.math.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.interaction.collectIsDraggedAsState
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.pager.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.*
import androidx.compose.ui.text.font.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.google.gson.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.theme.LocalNautilusColors
import java.time.Instant
import java.util.Locale
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit

private val searchTools = setOf("search_web","native_search","scrape_web")
private val pretty = GsonBuilder().setPrettyPrinting().create()
private fun instant(text: String?) = runCatching { Instant.parse(text).toEpochMilli() }.getOrNull()
internal fun seconds(ms: Long) = String.format(Locale.ROOT,"%.1f 秒",ms.coerceAtLeast(0)/1000.0)
private fun stateName(value: String?) = when(value) {
    "running" -> "进行中"; "succeeded" -> "已完成"; "failed" -> "失败"; "canceled" -> "已取消"; else -> "已中断"
}

internal fun processRows(msg: RoomMessage): List<JsonObject> {
    val search = msg.fields.obj("search_trace")
    val rows = msg.fields.obj("generation_trace")?.rows("parts").orEmpty().filter { part ->
        when (part.stringOrNull("type")) {
            "text" -> false
            "activity" -> {
                val label = part.stringOrNull("label")
                !part.stringOrNull("message").isNullOrBlank() ||
                    (!label.isNullOrBlank() && label != "模型调用" && label != "等待模型回复")
            }
            else -> !(part.stringOrNull("name") == "native_search" &&
                part.stringOrNull("call_id") == null && search?.stringOrNull("status") == "not_used")
        }
    }.toMutableList()
    if (msg.reasoningContent.isNotBlank() && rows.none { it.stringOrNull("type") == "reasoning" }) {
        rows.add(0,fields("type" to "reasoning","text" to msg.reasoningContent,
            "status" to if (msg.status == "streaming" && msg.content.isEmpty() && rows.isEmpty()) "running" else "succeeded"))
    }
    if (search != null && search.stringOrNull("status") !in setOf("off","not_used","queued")) {
        val i = rows.indexOfLast { it.stringOrNull("name") in searchTools }
        val assigned = rows.flatMap { it.obj("result")?.rows("items").orEmpty() }.map { it.stringOrNull("url") }.toSet()
        val extra = search.rows("items").filter { it.stringOrNull("url") !in assigned }
        if (i < 0) rows.add(fields("type" to "tool","name" to "search_web","query" to search.stringOrNull("query"),
            "status" to search.stringOrNull("status")).apply { add("result",search) })
        else if (extra.isNotEmpty()) rows[i] = rows[i].deepCopy().apply {
            val result = obj("result") ?: JsonObject().also { add("result",it) }
            val items = result.get("items")?.takeIf { it.isJsonArray }?.asJsonArray ?: JsonArray().also { result.add("items",it) }
            extra.forEach(items::add)
        }
    }
    return rows
}

@Composable internal fun StudyProcessCard(message: RoomMessage) {
    val trace = message.fields.obj("generation_trace")
    val parts = remember(message) { processRows(message) }
    val failed = message.status in setOf("failed","canceled","interrupted") || trace?.stringOrNull("status") in setOf("failed","canceled","interrupted")
    val timeline = trace?.rows("parts").orEmpty()
    val last = timeline.lastOrNull()
    val activeProcess = last?.stringOrNull("type") in setOf("tool","reasoning","code") && last?.stringOrNull("status") == "running"
    val live = message.status == "streaming" && !failed && (message.content.isEmpty() || activeProcess)
    if (parts.isEmpty() && !live) return
    val model = message.fields.obj("model_config")?.stringOrNull("model_id")
    val c = LocalNautilusColors.current
    var expanded by remember(live,failed) { mutableStateOf(processExpanded(live,failed)) }
    val started = instant(trace?.stringOrNull("started_at")) ?: instant(message.fields.stringOrNull("created_at"))
    val fallbackStart = remember { System.currentTimeMillis() }
    var elapsed by remember { mutableLongStateOf(0) }
    LaunchedEffect(live,started) {
        while (live) { elapsed = System.currentTimeMillis() - (started ?: fallbackStart); delay(100) }
    }
    val finalText = timeline.drop(timeline.indexOfLast { it.stringOrNull("type") != "text" } + 1).firstOrNull()
    val end = instant(finalText?.stringOrNull("started_at"))
    val duration = if (live) elapsed else if (started != null && end != null) end-started else
        trace?.stringOrNull("elapsed_ms")?.toLongOrNull() ?: elapsed
    val tool = parts.lastOrNull()?.let { it.stringOrNull("type") == "tool" && it.stringOrNull("status") == "running" } == true
    val fraction by animateFloatAsState(if (expanded) 1f else 0f, tween(380, easing = processEase), label = "过程")
    val title = if (live && tool) "调用工具" else if (live) "正在思考" else "思考了"
    val time = seconds(duration)
    val titleStyle = TextStyle(fontWeight = FontWeight.SemiBold, fontSize = 13.5.sp)
    val timeStyle = TextStyle(fontSize = 12.sp, fontFeatureSettings = "tnum")
    val measure = rememberTextMeasurer()
    val textPx = measure.measure(title, titleStyle).size.width + measure.measure(time, timeStyle).size.width
    val closedWidth = with(LocalDensity.current) { textPx.toDp() } + 82.dp
    val night = c.card != Color.White
    val shape = RoundedCornerShape(6.dp)
    BoxWithConstraints(Modifier.fillMaxWidth().padding(top = 4.dp, bottom = 12.dp)) {
        val fullWidth = maxWidth
        val compact = closedWidth.coerceAtMost(fullWidth)
        Column(Modifier.width(compact + (fullWidth - compact) * fraction)
            .shadow((2 + 2 * fraction).dp, shape).clip(shape).background(c.card)
            .border(1.dp, if (night) Color.White.copy(alpha = .13f) else Color(0xFFE1E8EB), shape)) {
            Row(Modifier.fillMaxWidth().height((36 + 10 * fraction).dp).clickable { expanded = !expanded }
                .padding(start = (6 + 3 * fraction).dp, end = (9 + 2 * fraction).dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy((5 + 2 * fraction).dp)) {
                StudyBrand(model, live, Modifier.size(36.dp).graphicsLayer { scaleX = .68f + .32f * fraction; scaleY = scaleX })
                val style = if (live && !tool) {
                    val offset by rememberInfiniteTransition(label = "思考").animateFloat(0f, 180f,
                        infiniteRepeatable(tween(2200, easing = LinearEasing)), label = "渐变")
                    val colors = if (night) listOf(Color(0xFFC6D3DF), Color(0xFFFF8A76), Color(0xFF8FC6EB))
                        else listOf(Color(0xFF24475F), Color(0xFFC03C2B), Color(0xFF5487A6))
                    titleStyle.copy(brush = Brush.linearGradient(colors + colors.first(), Offset(offset,0f),
                        Offset(offset + 180f,0f), TileMode.Repeated))
                } else titleStyle.copy(color = c.blue)
                Text(title, Modifier.weight(1f), maxLines = 1, softWrap = false, style = style)
                Text(time, style = timeStyle, color = c.muted)
                Icon(StudyIcons.ChevronDown, if (expanded) "收起" else "展开", Modifier.size(14.dp).rotate(180f * fraction), tint = c.muted)
            }
            AnimatedVisibility(expanded, enter = expandVertically(tween(380, easing = processEase)) + fadeIn(),
                exit = shrinkVertically(tween(380, easing = processEase)) + fadeOut()) {
                // Lay out steps at their final width throughout the reveal so paragraphs never rewrap mid-frame.
                Column(Modifier.wrapContentWidth(Alignment.Start, unbounded = true).width(fullWidth).padding(horizontal = 10.dp)) {
                    HorizontalDivider(Modifier.alpha(fraction), color = if (night) Color.White.copy(alpha = .09f) else Color(0xFFE8EDF0))
                    var early by remember { mutableStateOf(false) }
                    if (parts.size > 2) {
                        val angle by animateFloatAsState(if (early) 180f else 0f, label = "早期步骤")
                        Row(Modifier.clickable { early = !early }.heightIn(min = 30.dp), verticalAlignment = Alignment.CenterVertically) {
                            Icon(StudyIcons.ChevronDown, null, Modifier.size(13.dp).rotate(angle))
                            Text((if (early) "收起前 " else "展开前 ") + (parts.size - 2) + " 步", color = c.muted, fontSize = 12.sp)
                        }
                    }
                    val first = firstVisibleStep(parts.size, early)
                    for (i in first until parts.size) {
                        val part = parts[i]
                        key(part.stringOrNull("id") ?: i) {
                            val line = if (night) Color(0x3D8FC6EB) else Color(0xFFD7E1E6)
                            Column(Modifier.fillMaxWidth().drawBehind {
                                val x = 10.5.dp.toPx()
                                if (i > first) drawLine(line, Offset(x, 0f), Offset(x, 7.dp.toPx()), 1.dp.toPx())
                                if (i < parts.lastIndex) drawLine(line, Offset(x, 27.dp.toPx()), Offset(x, size.height), 1.dp.toPx())
                            }) {
                                when (part.stringOrNull("type")) {
                                    "reasoning","code" -> Thought(part, live && part.stringOrNull("status") == "running", model)
                                    "tool" -> ToolStep(part, live)
                                    else -> Text(part.stringOrNull("message")?.takeIf { it.isNotBlank() } ?: part.stringOrNull("label") ?: "等待回复",
                                        Modifier.padding(start = 27.dp), color = c.muted, fontSize = 13.sp)
                                }
                            }
                        }
                    }
                    Spacer(Modifier.height(5.dp))
                }
            }
        }
    }
}

private val processEase = CubicBezierEasing(.22f, 1f, .36f, 1f)
internal fun firstVisibleStep(count: Int, showEarlier: Boolean) = if (showEarlier) 0 else (count - 2).coerceAtLeast(0)
internal fun processExpanded(live: Boolean, failed: Boolean) = live || failed

@Composable private fun Thought(part: JsonObject,active: Boolean,model: String?) {
    val c = LocalNautilusColors.current
    var open by remember(active) { mutableStateOf(active) }
    Row(Modifier.heightIn(min = 34.dp).clickable { open = !open },verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.width(21.dp), contentAlignment = Alignment.Center) { StaticBrandIcon(model,Modifier.size(15.dp)) }
        Text(if (part.stringOrNull("type") == "code") "编写代码" else if (active) "正在思考" else part.stringOrNull("duration_ms")?.toLongOrNull()?.let { "思考了 " + seconds(it) } ?: "思考摘要",
            Modifier.padding(horizontal = 6.dp),fontFamily = FontFamily.Serif, fontSize = 13.sp,color = c.ink)
        val angle by animateFloatAsState(if (open) 180f else 0f, label = "思考步骤")
        Icon(StudyIcons.ChevronDown,null,Modifier.size(13.dp).rotate(angle))
    }
    AnimatedVisibility(open) {
        val scroll = rememberScrollState()
        var paused by remember(active) { mutableStateOf(false) }
        val gesture = remember(scroll,active) { object : NestedScrollConnection {
            override fun onPreScroll(available: Offset,source: NestedScrollSource): Offset {
                if (source == NestedScrollSource.UserInput && available.y > 0f && scroll.maxValue > 0) paused = true
                return Offset.Zero
            }
        } }
        LaunchedEffect(active,scroll.maxValue,paused) { if (active && !paused) scroll.scrollTo(scroll.maxValue) }
        Box(Modifier.padding(start = 27.dp)) {
            Text(cleanResponse(part.stringOrNull("text").orEmpty()),Modifier.fillMaxWidth()
                .then(if (active) Modifier.height(144.dp) else Modifier.heightIn(max = 190.dp))
                .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }.drawWithContent {
                    drawContent()
                    drawRect(Brush.verticalGradient(0f to Color.Transparent, .06f to Color.Black, .94f to Color.Black, 1f to Color.Transparent), blendMode = BlendMode.DstIn)
                }.nestedScroll(gesture).verticalScroll(scroll).padding(vertical = 9.dp),fontFamily = FontFamily.Serif, color = c.inkSecondary,fontSize = 14.sp)
            if (active && paused) TextButton({ paused = false },Modifier.align(Alignment.BottomCenter).background(c.card, RoundedCornerShape(50))) { Text("↓ 回到最新") }
        }
    }
}

@Composable private fun ToolStep(part: JsonObject,live: Boolean) {
    val c = LocalNautilusColors.current
    val name = part.stringOrNull("name")
    val search = name in searchTools
    val result = part.obj("result")
    val hits = result?.rows("items").orEmpty()
    var sheet by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().heightIn(min = 34.dp).clickable { sheet = true },verticalAlignment = Alignment.CenterVertically) {
        val icon = when (name) {
            in searchTools -> StudyIcons.Search
            "generate_image" -> StudyIcons.Image
            "get_time_info" -> StudyIcons.Clock3
            "eval_javascript" -> StudyIcons.CodeXml
            "auto_ocr" -> StudyIcons.FileText
            else -> StudyIcons.Wrench
        }
        Box(Modifier.width(21.dp), contentAlignment = Alignment.Center) { Icon(icon,null,Modifier.size(15.dp),tint = c.blue) }
        val label = if (search) {
            val action = if (name == "scrape_web") "读取网页" else "搜索网页"
            val query = part.stringOrNull("query") ?: result?.stringOrNull("query")
                ?: if (name == "scrape_web") part.stringOrNull("url") ?: result?.stringOrNull("url") else null
            listOfNotNull(action, query?.takeIf { it.isNotBlank() }).joinToString("：")
        } else part.stringOrNull("label")?.takeIf { it.isNotBlank() } ?: when (name) {
            "auto_ocr" -> "识别图片文字"
            "generate_image" -> "生成图片"
            "search_knowledge_base" -> "检索本地知识库"
            "read_knowledge_note" -> "读取知识库笔记"
            else -> "调用工具"
        }
        Text(label,Modifier.weight(1f).padding(horizontal = 5.dp),maxLines = 1,overflow = TextOverflow.Ellipsis,color = c.ink,fontSize = 14.sp)
        if (search) Text(hits.size.toString()+" 条结果",fontSize = 12.sp,color = c.muted)
        Icon(StudyIcons.ChevronRight,null,Modifier.size(13.dp))
    }
    if (hits.isNotEmpty()) SourceDeck(hits)
    if (sheet) {
        if (search) SourcesSheet(hits,{ sheet = false },part.stringOrNull("message") ?: result?.stringOrNull("answer"))
        else StudySheet("工具详情",{ sheet = false }) {
            val args = part.obj("call_args")
            Text(args?.stringOrNull("tool") ?: name.orEmpty(),fontFamily = FontFamily.Monospace)
            val status = part.stringOrNull("status")
            Text(stateName(if (status == "running" && !live) "interrupted" else status)+" · "+seconds(part.stringOrNull("duration_ms")?.toLongOrNull() ?: 0))
            listOf("提示词" to args?.stringOrNull("prompt"),"润色后提示词" to args?.stringOrNull("revised_prompt"),
                "调用参数" to args?.let(pretty::toJson),"执行结果" to listOfNotNull(part.stringOrNull("summary"),part.stringOrNull("message"),
                    result?.let(pretty::toJson),part.obj("answer")?.let(pretty::toJson)).distinct().joinToString("\n")).forEach { (label,value) ->
                if (!value.isNullOrBlank()) { Text(label,color = c.blue,fontWeight = FontWeight.Bold); Text(value,color = c.ink) }
            }
        }
    }
}

internal val LocalToolError = compositionLocalOf<String?> { null }

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun StudySheet(title: String,close: () -> Unit,body: @Composable ColumnScope.() -> Unit) {
    val c = LocalNautilusColors.current
    ModalBottomSheet(onDismissRequest = close,containerColor = c.card,contentColor = c.ink,sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(start = 18.dp,end = 18.dp,bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title,fontWeight = FontWeight.Bold,fontSize = 19.sp,color = c.ink)
            LocalToolError.current?.let { Text(it,color = c.red) }
            body()
        }
    }
}

// Owned by one room composition. The rail, preview and sheet share in-flight reads.
internal class PagePreviews(private val gateway: com.nautilus.compose.data.GatewayRuntimeClient, private val scope: CoroutineScope) {
    private val slots = Semaphore(4)
    private val entries = LinkedHashMap<String,Deferred<JsonObject?>>()
    suspend fun get(url: String): JsonObject? {
        val existing = entries[url]
        if (existing != null) return existing.await()
        if (entries.size >= 128) entries.entries.firstOrNull { it.value.isCompleted }?.let { entries.remove(it.key) }
        val pending = scope.async {
            try { slots.withPermit { gateway.exchange("search","page-preview",query = mapOf("url" to url)).asJsonObject } }
            catch (e: CancellationException) { throw e } catch (_: Exception) { null }
        }
        entries[url] = pending
        return pending.await()
    }
}
internal val LocalPreviews = staticCompositionLocalOf<PagePreviews> { error("Missing page previews") }
@Composable private fun hydrated(hit: JsonObject): JsonObject {
    val previews = LocalPreviews.current
    val url = hit.stringOrNull("url")
    val value by produceState(hit,hit,previews) {
        if (url != null && (hit.stringOrNull("thumbnail_url") == null || hit.stringOrNull("favicon_url") == null)) {
            try {
                val info = previews.get(url) ?: return@produceState
                value = hit.deepCopy().apply {
                    for (key in listOf("thumbnail_url","favicon_url","site_name")) {
                        if (stringOrNull(key).isNullOrBlank() || (key == "favicon_url" && stringOrNull(key)?.endsWith("/favicon.ico") == true))
                            info.stringOrNull(key)?.let { addProperty(key,it) }
                    }
                }
            } catch (e: CancellationException) { throw e } catch (_: Exception) { value = hit }
        }
    }
    return value
}

@Composable private fun SiteBadge(hit: JsonObject, edge: Dp = 15.dp) {
    Box(Modifier.size(edge).background(LocalNautilusColors.current.surface, RoundedCornerShape(3.dp)),contentAlignment = Alignment.Center) {
        Text(site(hit).take(1),fontSize = 12.sp)
        hit.stringOrNull("favicon_url")?.let { RoomImage(it,"",Modifier.fillMaxSize()) }
    }
}
private fun site(hit: JsonObject) = hit.stringOrNull("site_name") ?: runCatching {
    java.net.URI(hit.stringOrNull("url")).host
}.getOrNull() ?: "网页"

@Composable private fun SourceCard(hit: JsonObject,modifier: Modifier, select: (() -> Unit)? = null) {
    val c = LocalNautilusColors.current
    val browser = LocalBrowser.current
    Box(modifier.clip(RoundedCornerShape(6.dp)).background(c.card).clickable {
        if (select != null) select() else hit.stringOrNull("url")?.let(browser::openExternal)
    },contentAlignment = Alignment.Center) {
        Column(Modifier.fillMaxWidth().padding(11.dp),verticalArrangement = Arrangement.spacedBy(4.dp)) {
            SiteBadge(hit,26.dp)
            Text(hit.stringOrNull("title") ?: site(hit),maxLines = 2,overflow = TextOverflow.Ellipsis,fontSize = 12.sp)
            Text(site(hit),maxLines = 1,fontSize = 10.sp,color = c.muted)
        }
        hit.stringOrNull("thumbnail_url")?.let { RoomImage(it,"网页预览",Modifier.fillMaxSize(),crop = true) }
    }
}

@Composable private fun SourceDeck(hits: List<JsonObject>) {
    val rail = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val density = LocalDensity.current
    val rowPx = with(density) { 42.dp.toPx() }
    val position by remember(rail,rowPx) { derivedStateOf { rail.firstVisibleItemIndex + rail.firstVisibleItemScrollOffset / rowPx } }
    val selected = position.roundToInt().coerceIn(hits.indices)
    fun select(index: Int) { scope.launch { rail.animateScrollToItem(index.coerceIn(hits.indices)) } }
    val c = LocalNautilusColors.current
    Row(Modifier.fillMaxWidth().height(130.dp),horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        LazyColumn(Modifier.weight(.62f),state = rail, contentPadding = PaddingValues(vertical = 44.dp),
            flingBehavior = rememberSnapFlingBehavior(rail)) {
            itemsIndexed(hits) { i, hit ->
                val h = hydrated(hit)
                Row(Modifier.fillMaxWidth().height(42.dp).clickable { select(i) }.padding(start = 3.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text((i+1).toString(), Modifier.width(13.dp), fontSize = 10.sp)
                    Box(Modifier.fillMaxHeight().width(15.dp).drawBehind {
                        val y = size.height / 2
                        drawLine(c.line, Offset(center.x, if (i == 0) y else 0f),
                            Offset(center.x, if (i == hits.lastIndex) y else size.height), 1.dp.toPx())
                    }, contentAlignment = Alignment.Center) { SiteBadge(h) }
                    Column(Modifier.graphicsLayer {
                        scaleX = if (i == selected) 1f else .95f; scaleY = scaleX
                        alpha = if (i == selected) 1f else .75f
                    }) {
                        Text(h.stringOrNull("title") ?: site(h),maxLines = 1,overflow = TextOverflow.Ellipsis,fontSize = 12.sp,
                            lineHeight = 16.sp, fontWeight = if (i == selected) FontWeight.Bold else FontWeight.Normal)
                        Text(site(h),maxLines = 1,overflow = TextOverflow.Ellipsis,fontSize = 10.sp,lineHeight = 13.sp,color = c.muted)
                    }
                }
            }
        }
        var dragStart by remember { mutableIntStateOf(0) }
        BoxWithConstraints(Modifier.weight(1.28f).fillMaxHeight().clipToBounds().draggable(
            state = rememberDraggableState { delta -> rail.dispatchRawDelta(-delta * .65f) },
            orientation = Orientation.Horizontal, onDragStarted = { dragStart = selected },
            onDragStopped = { velocity -> select(if (abs(velocity) > 300f && selected == dragStart)
                dragStart - sign(velocity).toInt() else selected) }),contentAlignment = Alignment.Center) {
            val width = maxWidth
            for (i in max(0,selected-2)..min(hits.lastIndex,selected+2)) key(i) {
                val distance = i - position
                val u = abs(distance).coerceAtMost(2f)
                val dx = sign(distance) * (.19f * min(1f,u) + .07f * max(0f,u-1f))
                SourceCard(hydrated(hits[i]), Modifier.zIndex(10f-u).offset(x = width*dx)
                    .fillMaxWidth(.84f).fillMaxHeight().padding(vertical = 4.dp)
                    .scale(1f-u*.1f).border(1.dp,c.line,RoundedCornerShape(6.dp))
                    .drawWithContent { drawContent(); drawRect(Color.Black.copy(alpha = .08f*u)) },
                    if (i == selected) null else ({ select(i) }))
            }
        }
    }
}

@Composable internal fun SourcesSheet(hits: List<JsonObject>,close: () -> Unit,note: String? = null) {
    val browser = LocalBrowser.current
    StudySheet("搜索来源",close) {
        hits.forEachIndexed { i,hit ->
            val h = hydrated(hit)
            Row(Modifier.fillMaxWidth().clickable { h.stringOrNull("url")?.let(browser::openExternal) },
                verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                SourceCard(h,Modifier.size(92.dp,68.dp))
                Column { Row { SiteBadge(h); Text(site(h),fontSize = 12.sp) }; Text((i+1).toString()+"  "+(h.stringOrNull("title") ?: site(h))) }
            }
        }
        if (note != null) Text(note)
    }
}
