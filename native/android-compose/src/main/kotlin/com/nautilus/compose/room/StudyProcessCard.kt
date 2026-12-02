package com.nautilus.compose.room

import androidx.compose.animation.*
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.interaction.collectIsDraggedAsState
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.pager.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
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
    val rows = msg.fields.obj("generation_trace")?.rows("parts").orEmpty().filter {
        it.stringOrNull("type") != "text" && !(it.stringOrNull("name") == "native_search" &&
            it.stringOrNull("call_id") == null && search?.stringOrNull("status") == "not_used")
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
    var expanded by remember(live,failed) { mutableStateOf(live || failed) }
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
    val arrow by animateFloatAsState(if (expanded) 180f else 0f,label = "过程")
    Column(Modifier.padding(bottom = 6.dp).clip(RoundedCornerShape(8.dp)).background(c.surface).animateContentSize()) {
        Row(Modifier.clickable { expanded = !expanded }.padding(horizontal = 8.dp,vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(5.dp)) {
            StudyBrand(model,live)
            Text(if (live && tool) "调用工具" else if (live) "正在思考…" else "思考了",fontSize = 13.sp,color = c.ink)
            Text(seconds(duration),fontSize = 12.sp,color = c.muted)
            Icon(Icons.Default.ExpandMore,if (expanded) "收起" else "展开",Modifier.size(16.dp).rotate(arrow),tint = c.muted)
        }
        AnimatedVisibility(expanded) {
            Column(Modifier.fillMaxWidth().padding(horizontal = 8.dp,vertical = 5.dp),verticalArrangement = Arrangement.spacedBy(5.dp)) {
                parts.forEachIndexed { i,p -> key(p.stringOrNull("id") ?: i) {
                    when(p.stringOrNull("type")) {
                        "reasoning","code" -> Thought(p,live && p.stringOrNull("status") == "running",model)
                        "tool" -> ToolStep(p,live)
                        else -> Text(p.stringOrNull("message") ?: p.stringOrNull("label") ?: "等待回复",color = c.muted,fontSize = 13.sp)
                    }
                } }
            }
        }
    }
}

@Composable private fun Thought(part: JsonObject,active: Boolean,model: String?) {
    val c = LocalNautilusColors.current
    var open by remember(active) { mutableStateOf(active) }
    Row(Modifier.clickable { open = !open },verticalAlignment = Alignment.CenterVertically) {
        StudyBrand(model,false,Modifier.size(17.dp))
        Text(if (part.stringOrNull("type") == "code") "编写代码" else if (active) "正在思考" else "思考摘要",
            Modifier.padding(horizontal = 5.dp),fontSize = 13.sp,color = c.ink)
        Icon(Icons.Default.ExpandMore,null,Modifier.size(15.dp).rotate(if (open) 180f else 0f))
    }
    AnimatedVisibility(open) {
        val scroll = rememberScrollState()
        var paused by remember(active) { mutableStateOf(false) }
        val gesture = remember(scroll,active) { object : NestedScrollConnection {
            override fun onPreScroll(available: Offset,source: NestedScrollSource): Offset {
                if (source == NestedScrollSource.UserInput && available.y != 0f && scroll.maxValue > 0) paused = true
                return Offset.Zero
            }
        } }
        LaunchedEffect(active,scroll.maxValue,paused) { if (active && !paused) scroll.scrollTo(scroll.maxValue) }
        Box {
            Text(cleanResponse(part.stringOrNull("text").orEmpty()),Modifier.fillMaxWidth()
                .then(if (active) Modifier.height(144.dp) else Modifier.heightIn(max = 280.dp))
                .nestedScroll(gesture).verticalScroll(scroll).padding(7.dp),color = c.inkSecondary,fontSize = 14.sp)
            if (active && paused) TextButton({ paused = false },Modifier.align(Alignment.BottomEnd)) { Text("↓ 回到最新") }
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
    Row(Modifier.fillMaxWidth().clickable { sheet = true },verticalAlignment = Alignment.CenterVertically) {
        Icon(if (search) Icons.Default.Search else Icons.Default.Build,null,Modifier.size(17.dp),tint = c.blue)
        val label = if (search) listOfNotNull("搜索网页",part.stringOrNull("query") ?: result?.stringOrNull("query") ?: part.stringOrNull("url")).joinToString("：")
            else part.stringOrNull("label") ?: if (name == "generate_image") "生成图片" else "调用工具"
        Text(label,Modifier.weight(1f).padding(horizontal = 5.dp),maxLines = 1,overflow = TextOverflow.Ellipsis,color = c.ink,fontSize = 14.sp)
        if (search) Text(hits.size.toString()+" 条结果",fontSize = 12.sp,color = c.muted)
        Icon(Icons.Default.ChevronRight,null,Modifier.size(16.dp))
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

@Composable private fun SiteBadge(hit: JsonObject) {
    Box(Modifier.size(20.dp),contentAlignment = Alignment.Center) {
        Text(site(hit).take(1),fontSize = 12.sp)
        hit.stringOrNull("favicon_url")?.let { RoomImage(it,"",Modifier.fillMaxSize()) }
    }
}
private fun site(hit: JsonObject) = hit.stringOrNull("site_name") ?: runCatching {
    java.net.URI(hit.stringOrNull("url")).host
}.getOrNull() ?: "网页"

@Composable private fun SourceCard(hit: JsonObject,modifier: Modifier) {
    val c = LocalNautilusColors.current
    val browser = LocalBrowser.current
    Box(modifier.clip(RoundedCornerShape(6.dp)).background(c.card).clickable {
        hit.stringOrNull("url")?.let(browser::openExternal)
    },contentAlignment = Alignment.Center) {
        Column(Modifier.padding(6.dp),horizontalAlignment = Alignment.CenterHorizontally) {
            SiteBadge(hit)
            Text(hit.stringOrNull("title") ?: site(hit),maxLines = 2,overflow = TextOverflow.Ellipsis,fontSize = 12.sp)
        }
        hit.stringOrNull("thumbnail_url")?.let { RoomImage(it,"网页预览",Modifier.fillMaxSize(),crop = true) }
    }
}

@Composable private fun SourceDeck(hits: List<JsonObject>) {
    val pager = rememberPagerState { hits.size }
    val scope = rememberCoroutineScope()
    val list = rememberLazyListState()
    val dragging by list.interactionSource.collectIsDraggedAsState()
    LaunchedEffect(dragging,list.firstVisibleItemIndex) {
        if (dragging) pager.scrollToPage(list.firstVisibleItemIndex)
    }
    LaunchedEffect(pager.currentPage) { if (!list.isScrollInProgress) list.animateScrollToItem(pager.currentPage) }
    Row(Modifier.fillMaxWidth().height(124.dp),horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        LazyColumn(Modifier.weight(1f),state = list) {
            itemsIndexed(hits) { i, hit ->
                val h = hydrated(hit)
                Row(Modifier.fillMaxWidth().clickable { scope.launch { pager.animateScrollToPage(i) } }.height(41.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Text((i+1).toString(),fontSize = 11.sp); SiteBadge(h)
                    Column {
                        Text(h.stringOrNull("title") ?: site(h),maxLines = 1,overflow = TextOverflow.Ellipsis,fontSize = 13.sp,
                            fontWeight = if (i == pager.currentPage) FontWeight.Bold else FontWeight.Normal)
                        Text(site(h),maxLines = 1,fontSize = 10.sp,color = LocalNautilusColors.current.muted)
                    }
                }
            }
        }
        HorizontalPager(pager,Modifier.weight(1f).fillMaxHeight()) { i -> SourceCard(hydrated(hits[i]),Modifier.fillMaxSize()) }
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
