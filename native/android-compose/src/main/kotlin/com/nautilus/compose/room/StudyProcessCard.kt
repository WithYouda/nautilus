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
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.graphics.vector.ImageVector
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
private val pretty = GsonBuilder().setPrettyPrinting().disableHtmlEscaping().create()
private fun instant(text: String?) = runCatching { Instant.parse(text).toEpochMilli() }.getOrNull()
internal fun seconds(ms: Long) = String.format(Locale.ROOT,"%.1f 秒",ms.coerceAtLeast(0)/1000.0)
private fun stateName(value: String?) = when(value) {
    "running" -> "进行中"; "succeeded" -> "已完成"; "failed" -> "执行失败"; "canceled" -> "已取消"; else -> "已中断"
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

@Composable internal fun StudyProcessCard(message: RoomMessage, immersiveBodyMaxHeight: Dp? = null) {
    val trace = message.fields.obj("generation_trace")
    val rows = remember(message) { processRows(message) }
    val compaction = rows.firstOrNull { it.stringOrNull("name") == "context_compaction" }
    val parts = if (compaction != null && immersiveBodyMaxHeight == null) {
        ContextProcessStep(compaction)
        rows.filterNot { it === compaction }
    } else rows
    var selectedTool by remember(message.id) { mutableStateOf<String?>(null) }
    val failed = message.status in setOf("failed","canceled","interrupted") || trace?.stringOrNull("status") in setOf("failed","canceled","interrupted")
    val timeline = trace?.rows("parts").orEmpty()
    val last = timeline.lastOrNull()
    val activeProcess = last?.stringOrNull("type") in setOf("tool","reasoning","code") && last?.stringOrNull("status") == "running"
    val live = message.status == "streaming" && !failed && (message.content.isEmpty() || activeProcess)
    if (parts.isEmpty() && (!live || compaction?.stringOrNull("status") == "running")) return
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
    val night = c.card != Color.White
    val time = seconds(duration)
    val steps: @Composable () -> Unit = {
        ProcessSteps(parts, live, model, immersiveBodyMaxHeight != null) { selectedTool = it }
    }
    if (immersiveBodyMaxHeight != null) {
        val shape = RoundedCornerShape(9.dp)
        val border = if (night) Color.White.copy(alpha = .13f) else Color(0xFFE1E8EB)
        Column(Modifier.fillMaxWidth().clip(shape).background(c.surface).border(1.dp, border, shape)) {
            Row(Modifier.fillMaxWidth().height(36.dp).padding(horizontal = 11.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                StudyBrand(model, live, Modifier.size(18.dp))
                Text("思考过程", Modifier.weight(1f), color = c.ink, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                Text(time, color = c.muted, fontSize = 12.sp, style = TextStyle(fontFeatureSettings = "tnum"))
            }
            HorizontalDivider(color = c.line)
            ImmersiveScrollWindow(immersiveBodyMaxHeight, c.surface, "immersive_answer_thinking") {
                Column(Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, top = 9.dp, bottom = 12.dp)) { steps() }
            }
        }
    } else {
        StandardProcessCard(model, live, tool, expanded, { expanded = !expanded }, time, steps)
    }
    if (selectedTool != null) {
        val index = parts.indices.firstOrNull { i ->
            (parts[i].stringOrNull("id") ?: parts[i].stringOrNull("call_id") ?: "step-$i") == selectedTool
        }
        if (index != null) {
            val part = parts[index]
            if (part.value("name") in searchTools) {
                val result = part.obj("result")
                SourcesSheet(result?.rows("items").orEmpty(), { selectedTool = null },
                    part.value("message") ?: result?.value("answer"))
            } else ToolDetailSheet(part, live, message, parts) { selectedTool = null }
        }
    }
}

@Composable
private fun StandardProcessCard(model: String?, live: Boolean, tool: Boolean, expanded: Boolean,
                                toggleExpanded: () -> Unit, time: String, steps: @Composable () -> Unit) {
    val c = LocalNautilusColors.current
    val night = c.card != Color.White
    val fraction by animateFloatAsState(if (expanded) 1f else 0f, tween(380, easing = processEase), label = "过程")
    val title = if (live && tool) "调用工具" else if (live) "正在思考" else "思考了"
    val titleStyle = TextStyle(fontWeight = FontWeight.SemiBold, fontSize = 13.5.sp)
    val timeStyle = TextStyle(fontSize = 12.sp, fontFeatureSettings = "tnum")
    val measure = rememberTextMeasurer()
    val textPx = measure.measure(title, titleStyle).size.width + measure.measure(time, timeStyle).size.width
    val closedWidth = with(LocalDensity.current) { textPx.toDp() } + 82.dp
    val shape = RoundedCornerShape(8.dp)
    BoxWithConstraints(Modifier.fillMaxWidth().padding(top = 6.dp, bottom = 12.dp)) {
        val fullWidth = maxWidth
        val compact = closedWidth.coerceAtMost(fullWidth)
        Column(Modifier.width(compact + (fullWidth - compact) * fraction)
            .shadow((2 + 2 * fraction).dp, shape).clip(shape).background(c.card)
            .border(1.dp, if (night) Color.White.copy(alpha = .13f) else Color(0xFFE1E8EB), shape)) {
            Row(Modifier.fillMaxWidth().height((36 + 10 * fraction).dp).clickable(onClick = toggleExpanded)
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
            AnimatedVisibility(expanded, enter = expandVertically(tween(380, easing = processEase), expandFrom = Alignment.Top) + fadeIn(tween(280, 50)),
                exit = shrinkVertically(tween(380, easing = processEase), shrinkTowards = Alignment.Top) + fadeOut(tween(170))) {
                // Lay out steps at their final width throughout the reveal so paragraphs never rewrap mid-frame.
                Column(Modifier.wrapContentWidth(Alignment.Start, unbounded = true).width(fullWidth).padding(horizontal = 10.dp)
                    .graphicsLayer { translationY = (-6).dp.toPx() * (1f - fraction) }) {
                    HorizontalDivider(Modifier.alpha(fraction), color = if (night) Color.White.copy(alpha = .09f) else Color(0xFFE8EDF0))
                    Spacer(Modifier.height(5.dp))
                    steps()
                    Spacer(Modifier.height(8.dp))
                }
            }
        }
    }
}

@Composable
private fun ProcessSteps(parts: List<JsonObject>, live: Boolean, model: String?, immersive: Boolean, onTool: (String) -> Unit) {
    val c = LocalNautilusColors.current
    val night = c.card != Color.White
    var early by remember { mutableStateOf(immersive) }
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
        val stepId = part.stringOrNull("id") ?: part.stringOrNull("call_id") ?: "step-$i"
        key(stepId) {
            val line = if (night) Color(0x3D8FC6EB) else Color(0xFFD7E1E6)
            Column(Modifier.fillMaxWidth().drawBehind {
                val x = 10.5.dp.toPx()
                if (i > first) drawLine(line, Offset(x, 0f), Offset(x, 7.5.dp.toPx()), 1.dp.toPx())
                if (i < parts.lastIndex) drawLine(line, Offset(x, 27.5.dp.toPx()), Offset(x, size.height), 1.dp.toPx())
            }) {
                when (part.stringOrNull("type")) {
                    "reasoning","code" -> Thought(part, live && part.stringOrNull("status") == "running", model, immersive)
                    "tool" -> ToolStep(part, live) { onTool(stepId) }
                    "activity" -> if (part.stringOrNull("name") == "context_compaction") ContextProcessStep(part)
                        else ProcessActivity(part)
                    else -> ProcessActivity(part)
                }
            }
        }
    }
}

@Composable private fun ContextProcessStep(part: JsonObject) {
    val c = contextColors()
    val status = part.stringOrNull("status")
    val color = if (status == "failed") c.red else c.blue
    val label = when (status) {
        "running" -> "正在压缩较早上下文…"
        "succeeded" -> part.stringOrNull("duration_ms")?.toLongOrNull()?.let { "已压缩上下文 · ${seconds(it)}" } ?: "已压缩上下文"
        else -> part.stringOrNull("label") ?: "上下文压缩未完成"
    }
    Row(Modifier.padding(vertical = 4.dp).clip(RoundedCornerShape(50)).background(c.sheet)
        .border(1.dp, lerp(c.line, color, .32f), RoundedCornerShape(50)).padding(horizontal = 10.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (status == "running") CircularProgressIndicator(Modifier.size(11.dp), color = color,
            strokeWidth = 1.8.dp, trackColor = color.copy(alpha = .26f))
        ContextText(label, 12.0, color)
    }
}

@Composable private fun ProcessActivity(part: JsonObject) {
    val c = LocalNautilusColors.current
    Row(Modifier.heightIn(min = 35.dp), verticalAlignment = Alignment.Top) {
        Box(Modifier.size(21.dp, 35.dp), contentAlignment = Alignment.Center) {
            Icon(StudyIcons.Clock3, null, Modifier.size(15.dp), tint = c.muted)
        }
        Text(part.stringOrNull("message")?.takeIf { it.isNotBlank() } ?: part.stringOrNull("label") ?: "等待回复",
            Modifier.padding(start = 6.dp, top = 7.dp, bottom = 7.dp), color = c.muted, fontSize = 13.sp)
    }
}

private val processEase = CubicBezierEasing(.22f, 1f, .36f, 1f)
internal fun firstVisibleStep(count: Int, showEarlier: Boolean) = if (showEarlier) 0 else (count - 2).coerceAtLeast(0)
internal fun processExpanded(live: Boolean, failed: Boolean) = live || failed

@Composable private fun Thought(part: JsonObject,active: Boolean,model: String?, immersive: Boolean) {
    val c = LocalNautilusColors.current
    var open by remember(active) { mutableStateOf(active || immersive) }
    Row(Modifier.fillMaxWidth().height(35.dp).clickable { open = !open }.padding(end = 2.dp),verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Box(Modifier.width(21.dp), contentAlignment = Alignment.Center) { StaticBrandIcon(model,Modifier.size(15.dp)) }
        Text(if (part.stringOrNull("type") == "code") "编写代码" else if (active) "正在思考" else part.stringOrNull("duration_ms")?.toLongOrNull()?.let { "思考了 " + seconds(it) } ?: "思考摘要",
            Modifier.weight(1f),fontFamily = FontFamily.Serif, fontSize = 13.5.sp,color = c.ink, maxLines = 1, overflow = TextOverflow.Ellipsis)
        val angle by animateFloatAsState(if (open) 180f else 0f, tween(220), label = "思考步骤")
        Icon(StudyIcons.ChevronDown,if (open) "收起" else "展开",Modifier.size(13.dp).rotate(angle),tint = c.muted)
    }
    AnimatedVisibility(open, enter = expandVertically(tween(300, easing = processEase), expandFrom = Alignment.Top) + fadeIn(tween(220)),
        exit = shrinkVertically(tween(300, easing = processEase), shrinkTowards = Alignment.Top) + fadeOut(tween(220))) {
        if (immersive && !active) {
            Column(Modifier.fillMaxWidth().padding(start = 27.dp, end = 2.dp, bottom = 8.dp)) {
                ThoughtMarkdown(part.stringOrNull("text").orEmpty())
            }
            return@AnimatedVisibility
        }
        val scroll = rememberScrollState()
        var paused by remember(active) { mutableStateOf(false) }
        val gesture = remember(scroll,active) { object : NestedScrollConnection {
            override fun onPreScroll(available: Offset,source: NestedScrollSource): Offset {
                if (source == NestedScrollSource.UserInput && available.y > 0f && scroll.maxValue > 0) paused = true
                return Offset.Zero
            }
        } }
        LaunchedEffect(active,scroll.maxValue,paused) { if (active && !paused) scroll.scrollTo(scroll.maxValue) }
        Box(Modifier.padding(start = 27.dp, end = 2.dp, top = 2.dp, bottom = 8.dp)) {
            Column(Modifier.fillMaxWidth()
                .then(if (active) Modifier.height(144.dp) else Modifier.heightIn(max = 184.dp))
                .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }.drawWithContent {
                    drawContent()
                    if (active) drawRect(Brush.verticalGradient(listOf(Color.Transparent,Color.Black), endY = 12.dp.toPx()), blendMode = BlendMode.DstIn)
                    drawRect(Brush.verticalGradient(listOf(Color.Black,Color.Transparent),
                        startY = size.height - (if (active) 14.dp else 12.dp).toPx(), endY = size.height), blendMode = BlendMode.DstIn)
                }.nestedScroll(gesture).verticalScroll(scroll).padding(top = 8.dp, end = 4.dp, bottom = 12.dp)) {
                ThoughtMarkdown(part.stringOrNull("text").orEmpty())
            }
            if (active && paused) {
                val pill = RoundedCornerShape(50)
                Text("↓ 回到最新", Modifier.align(Alignment.BottomCenter).padding(bottom = 6.dp)
                    .shadow(3.dp,pill).clip(pill).background(c.card).border(1.dp,c.line,pill)
                    .clickable { paused = false }.padding(horizontal = 11.dp, vertical = 4.dp),
                    color = c.blue, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
            }
        }
    }
}

private fun JsonObject.value(key: String) = stringOrNull(key)?.takeIf { it.isNotBlank() }

private val externalToolName = Regex("""mcp_[0-9a-f]{12}_([a-z_]+?)(?:_[0-9a-f]{8})?""")
private fun toolIdentity(name: String): Pair<String, ImageVector> = with(StudyIcons) {
    when (name) {
        "search_web" -> "搜索网页" to Search
        "native_search" -> "搜索网页" to Globe2
        "scrape_web" -> "读取网页" to Globe2
        "generate_image" -> "生成图片" to Image
        "chart_display" -> "绘制图表" to ChartNoAxesCombined
        "artifact_create", "artifact_repair" -> "制作交互内容" to Layers
        "artifact_edit", "artifact_propose" -> "局部修改作品" to CodeXml
        "artifact_verify", "artifact_inspect", "artifact_read", "artifact_commit" -> "检查作品候选" to PanelsTopLeft
        "get_time_info" -> "获取本地时间" to Clock3
        "eval_javascript" -> "运行 JavaScript" to Terminal
        "auto_ocr" -> "识别图片文字" to ScanText
        "ask_user" -> "向你提问" to MessageCircleQuestion
        "search_memory" -> "搜索记忆" to Brain
        "save_memory" -> "保存记忆" to Bookmark
        "search_conversations" -> "检索对话" to MessageCircle
        "search_materials" -> "检索所选资料" to Files
        "search_knowledge_base" -> "检索本地知识库" to BookOpen
        "read_knowledge_note" -> "读取知识库笔记" to FileText
        "list_workspace" -> "浏览工作区" to FolderOpen
        "read_workspace_file" -> "读取工作区文件" to FolderOpen
        "propose_workspace_file" -> "拟写工作区文件" to FolderOpen
        "list_skills" -> "查看已启用技能" to Sparkles
        "read_skill" -> "阅读技能" to Sparkles
        "harness_recall" -> "取回先前结果" to Database
        "read_clipboard" -> "读取剪贴板" to Clipboard
        "write_clipboard" -> "写入剪贴板" to Clipboard
        "text_to_speech" -> "朗读" to Volume2
        "get_screen_time" -> "查看屏幕使用时间" to Clock3
        "calendar_query" -> "查看系统日历" to Calendar
        "calendar_create" -> "新建系统日程" to Calendar
        "phone_use" -> "操作手机" to Smartphone
        else -> if (name.startsWith("mcp_")) {
            val title = when (externalToolName.matchEntire(name)?.groupValues?.get(1)) {
                "search_notes" -> "检索外部笔记"
                "read_note" -> "读取外部笔记"
                "create_note" -> "创建外部笔记"
                "dictionary" -> "查询词典或翻译"
                "unit_conversion" -> "换算单位"
                "study_calculation" -> "学习计算"
                "literature_search" -> "检索文献"
                "reference_search" -> "检索参考资料"
                else -> "外部工具"
            }
            title to Plug
        } else "调用工具" to Wrench
    }
}

internal fun toolStatus(part: JsonObject, live: Boolean): String {
    val result = part.obj("result")
    val recorded = part.value("status") ?: result?.value("status")
    if (recorded == "failed" || result?.value("status") == "failed" || result?.value("ok") == "false" ||
        result?.value("is_error") == "true") return "failed"
    return if (recorded == "running" && !live) "interrupted" else recorded ?: "interrupted"
}

internal fun failedToolStatus(status: String) = status == "failed" || status == "canceled" || status == "interrupted"

private fun errorDetail(part: JsonObject): String? {
    val result = part.obj("result")
    return part.value("message") ?: result?.obj("error")?.value("message") ?: result?.value("error")
        ?: result?.value("message")
}

internal fun toolElapsed(part: JsonObject, status: String, now: Long, fallbackStart: Long?): Long? {
    val recorded = part.value("duration_ms")?.toLongOrNull()?.coerceAtLeast(0L)
    val start = instant(part.value("started_at")) ?: fallbackStart
    val end = if (status == "running") now else instant(part.value("finished_at"))
    if (status != "running" && recorded != null) return recorded
    return if (start != null && end != null) maxOf(recorded ?: 0L, end - start) else recorded
}

@Composable private fun ToolTime(part: JsonObject, status: String, color: Color, size: TextUnit) {
    val active = status == "running"
    val fallback = remember(part.value("id"), active) {
        if (active) System.currentTimeMillis() - (part.value("duration_ms")?.toLongOrNull() ?: 0L) else null
    }
    val now by produceState(System.currentTimeMillis(), active) {
        while (active) { value = System.currentTimeMillis(); delay(100) }
    }
    Text(toolElapsed(part, status, now, fallback)?.let(::seconds) ?: "—", color = color, fontSize = size,
        fontWeight = FontWeight.Medium, maxLines = 1, style = TextStyle(fontFeatureSettings = "tnum"))
}

internal fun toolParameters(part: JsonObject): JsonObject? {
    val original = part.obj("call_args") ?: part.obj("edit_args")
    if (original != null) {
        if (part.value("name") != "generate_image") return original
        return original.deepCopy().apply { remove("prompt"); remove("revised_prompt") }
    }
    // Search and artifact traces carry their recorded arguments in separate fields.
    return JsonObject().apply {
        for (key in listOf("query", "url")) part.value(key)?.let { addProperty(key, it) }
        part.get("check_plan")?.takeIf { it.isJsonArray }?.let { add("checks", it) }
    }.takeIf { it.size() > 0 }
}

private val generatedMaterial = Regex("""/api/materials/(?:conversation|discussion)/[^/\s]+/versions/[^/\s]+/preview/1""")

internal fun generatedImagePreview(part: JsonObject, answer: String, steps: List<JsonObject>): String? {
    if (part.value("name") != "generate_image" || toolStatus(part, false) != "succeeded") return null
    val receipts = listOfNotNull(part.obj("result"), part.obj("answer"))
    fun previews(markdown: String, requireGeneratedLabel: Boolean): List<String> {
        val found = mutableListOf<String>()
        studyDocument(markdown).root.accept(object : org.commonmark.node.AbstractVisitor() {
            override fun visit(image: org.commonmark.node.Image) {
                val label = (image.firstChild as? org.commonmark.node.Text)?.literal
                if (generatedMaterial.matches(image.destination) && (!requireGeneratedLabel || label == "生成图片")) found.add(image.destination)
            }
        })
        return found.distinct()
    }
    for (receipt in receipts) {
        val url = receipt.value("preview_url") ?: receipt.value("image_url") ?: receipt.obj("image_url")?.value("url")
        if (url != null) return url
        receipt.value("markdown")?.let { previews(it, false).singleOrNull() }?.let { return it }
    }
    // Legacy receipts only have the answer Markdown. Never guess which image belongs to a call.
    if (steps.count { it.value("name") == "generate_image" && toolStatus(it, false) == "succeeded" } != 1) return null
    return previews(answer, true).singleOrNull()
}

private data class ToolColors(val ink: Color, val fill: Color, val border: Color)
@Composable private fun toolColors(status: String): ToolColors {
    val c = LocalNautilusColors.current
    val night = c.card != Color.White
    return when (status) {
        "failed", "canceled", "interrupted" -> if (night) ToolColors(Color(0xFFFF8A76), Color(0x21EB4D3D), Color(0x57FF8A76))
            else ToolColors(Color(0xFFC03C2B), Color(0xFFFEF2F1), Color(0xFFF3C4BE))
        "succeeded" -> if (night) ToolColors(Color(0xFF5CE0A0), Color(0x1F22C55E), Color(0x475CE0A0))
            else ToolColors(Color(0xFF157A4C), Color(0xFFEFFAF4), Color(0xFFBCE6CE))
        "running" -> ToolColors(c.blue, c.blue.copy(alpha = if (night) .13f else .09f), c.line)
        else -> ToolColors(c.muted, c.surface, c.line)
    }
}

@Composable private fun ToolStep(part: JsonObject, live: Boolean, open: () -> Unit) {
    val c = LocalNautilusColors.current
    val name = part.value("name").orEmpty()
    val (title, icon) = remember(name) { toolIdentity(name) }
    val search = name in searchTools
    val result = part.obj("result")
    val hits = result?.rows("items").orEmpty()
    val status = toolStatus(part, live)
    val failed = failedToolStatus(status)
    val colors = toolColors(status)
    val label = part.value("label") ?: if (search) {
        val field = if (name == "scrape_web") "url" else "query"
        val query = part.value(field) ?: part.obj("call_args")?.value(field) ?: result?.value(field)
        listOfNotNull(title, query).joinToString("：")
    } else title
    Row(Modifier.fillMaxWidth().height(35.dp).clickable(onClick = open).padding(end = 2.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        Box(Modifier.width(21.dp), contentAlignment = Alignment.Center) {
            Icon(icon, null, Modifier.size(15.dp), tint = if (failed) c.red else c.blue)
        }
        Text(label, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis,
            color = if (failed) c.red else c.ink, fontSize = 13.5.sp, fontFamily = FontFamily.Serif,
            fontWeight = if (failed) FontWeight.Medium else FontWeight.Normal)
        ToolTime(part, status, if (failed) c.red.copy(alpha = .88f) else c.muted, 11.5.sp)
        when {
            failed -> Icon(StudyIcons.CircleAlert, stateName(status), Modifier.size(15.dp), tint = c.red)
            status == "running" -> ToolSpinner()
            status == "succeeded" && search -> Text("${hits.size} 条结果", fontSize = 11.5.sp, color = c.muted)
            status == "succeeded" -> Icon(StudyIcons.CircleCheck, "已完成", Modifier.size(13.dp), tint = colors.ink)
            else -> Text(stateName(status), fontSize = 11.5.sp, color = c.muted)
        }
        Icon(StudyIcons.ChevronRight, "查看工具详情", Modifier.size(13.dp), tint = if (failed) c.red.copy(alpha = .78f) else c.muted)
    }
    if (failed) errorDetail(part)?.let {
        Text(it, Modifier.padding(start = 27.dp, end = 4.dp, bottom = 7.dp), fontSize = 12.sp, lineHeight = 17.4.sp, color = c.red)
    }
    if (status == "succeeded" && search && hits.isNotEmpty()) SourceDeck(hits)
    if (name == "ask_user") {
        val reply = questionAnswer(part)
        if (reply.isNotEmpty()) Column(Modifier.padding(start = 27.dp, end = 4.dp, bottom = 8.dp)
            .background(c.surface, RoundedCornerShape(6.dp)).padding(horizontal = 10.dp, vertical = 7.dp)) {
            part.value("question")?.let { Text(it, fontSize = 12.5.sp, color = c.inkSecondary) }
            Text("你的回答：$reply", fontSize = 12.5.sp, color = c.inkSecondary)
        }
    }
}

private fun questionAnswer(part: JsonObject): String {
    val answer = part.obj("answer") ?: return ""
    return (answer.strings("selections") + listOfNotNull(answer.value("text"))).filter(String::isNotBlank).joinToString("\n")
}

@Composable private fun ToolSpinner() {
    val c = LocalNautilusColors.current
    val angle by rememberInfiniteTransition(label = "调用工具")
        .animateFloat(0f, 360f, infiniteRepeatable(tween(800, easing = LinearEasing)), label = "进度")
    Canvas(Modifier.size(12.dp).graphicsLayer { rotationZ = angle }) {
        val stroke = androidx.compose.ui.graphics.drawscope.Stroke(1.6.dp.toPx())
        drawCircle(c.blue.copy(alpha = .14f), radius = (size.minDimension - stroke.width) / 2, style = stroke)
        drawArc(c.blue, -90f, 90f, false, Offset(stroke.width/2, stroke.width/2),
            androidx.compose.ui.geometry.Size(size.width - stroke.width, size.height - stroke.width), style = stroke)
    }
}

@Composable private fun DetailSection(title: String, meta: String? = null, content: @Composable () -> Unit) {
    val c = LocalNautilusColors.current
    Column(Modifier.fillMaxWidth().padding(top = 5.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(title, Modifier.weight(1f), fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = c.muted)
            if (meta != null) Text(meta, fontSize = 12.sp, color = c.muted)
        }
        content()
    }
}

internal fun waitingForImagePrompt(name: String, status: String, prompt: String?, revised: String?) =
    name == "generate_image" && status == "running" && prompt.isNullOrBlank() && revised.isNullOrBlank()

@Composable private fun ToolDetailSheet(part: JsonObject, live: Boolean, message: RoomMessage, steps: List<JsonObject>, close: () -> Unit) {
    val c = LocalNautilusColors.current
    val name = part.value("name").orEmpty()
    val (defaultTitle, icon) = remember(name) { toolIdentity(name) }
    val title = part.value("label") ?: defaultTitle
    val status = toolStatus(part, live)
    val colors = toolColors(status)
    val failed = failedToolStatus(status)
    val statusText = stateName(status)
    val statusIcon = when (status) {
        "failed", "canceled", "interrupted" -> StudyIcons.CircleAlert
        "succeeded" -> StudyIcons.CircleCheck
        else -> StudyIcons.Clock3
    }
    val args = part.obj("call_args")
    val result = part.obj("result")
    val command = args?.value("tool") ?: name
    val parameters = remember(part) { toolParameters(part) }
    val image = name == "generate_image"
    val prompt = if (image) args?.value("prompt") ?: result?.value("prompt") else null
    val revised = if (image) (args?.value("revised_prompt") ?: result?.value("revised_prompt"))?.takeUnless { it == prompt } else null
    val night = c.card != Color.White
    val codeFill = if (night) Color(0xFF121C2A) else Color(0xFFF6F9FB)
    val codeBorder = if (night) Color.White.copy(alpha = .1f) else Color(0xFFDDE6EC)
    FloatingStudySheet(close, halfScreen = true) {
        Row(Modifier.fillMaxWidth().padding(top = 4.dp, bottom = 4.dp), horizontalArrangement = Arrangement.spacedBy(11.dp)) {
            Box(Modifier.size(38.dp).background(colors.fill, RoundedCornerShape(11.dp)), contentAlignment = Alignment.Center) {
                Icon(icon, null, Modifier.size(20.dp), tint = colors.ink)
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(7.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(title, Modifier.weight(1f), fontSize = 16.5.sp, fontWeight = FontWeight.Bold, color = if (failed) colors.ink else c.ink)
                    ToolTime(part, status, c.muted, 12.sp)
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                    Text(command, Modifier.weight(1f, fill = false).background(codeFill, RoundedCornerShape(5.dp))
                        .border(1.dp, codeBorder, RoundedCornerShape(5.dp)).padding(horizontal = 7.dp, vertical = 2.dp),
                        fontFamily = FontFamily.Monospace, color = c.blue, fontSize = 11.5.sp)
                    val pill = RoundedCornerShape(50)
                    Row(Modifier.background(colors.fill, pill).border(1.dp, colors.border, pill).padding(horizontal = 8.dp, vertical = 2.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        Icon(statusIcon, null, Modifier.size(12.dp), tint = colors.ink)
                        Text(statusText, fontSize = 11.5.sp, color = colors.ink, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
        }
        HorizontalDivider(color = c.line)
        DetailSection("调用命令与参数", parameters?.let { "${it.size()} 项" }) {
            val shape = RoundedCornerShape(9.dp)
            Column(Modifier.fillMaxWidth().background(codeFill, shape).border(1.dp, codeBorder, shape)) {
                Row(Modifier.padding(horizontal = 10.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Icon(StudyIcons.Terminal, null, Modifier.size(13.dp), tint = c.blue)
                    Text("$command(…)", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.SemiBold, color = c.blue, fontSize = 11.5.sp)
                }
                HorizontalDivider(color = codeBorder)
                val formatted = remember(parameters) { parameters?.let { pretty.toJson(it) } ?: "未记录参数" }
                Text(formatted, Modifier.padding(horizontal = 11.dp, vertical = 9.dp), fontFamily = FontFamily.Monospace,
                    fontSize = 11.8.sp, lineHeight = 18.3.sp, color = c.inkSecondary)
            }
        }
        val waiting = waitingForImagePrompt(name, status, prompt, revised)
        if (waiting || prompt != null || revised != null) DetailSection("生图提示词") {
            val shape = RoundedCornerShape(9.dp)
            Column(Modifier.fillMaxWidth().background(c.surface, shape).border(1.dp, c.line, shape).padding(horizontal = 12.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (waiting) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                    CircularProgressIndicator(Modifier.size(12.dp), color = c.blue, strokeWidth = 1.5.dp)
                    Text("正在生成图片，等待模型返回本次提示词…", fontSize = 12.5.sp, color = c.muted)
                }
                if (prompt != null) Text(prompt, fontFamily = FontFamily.Serif, fontSize = 13.sp, lineHeight = 20.8.sp, color = c.ink)
                if (revised != null) {
                    if (prompt != null) HorizontalDivider(color = c.line)
                    Text("润色后提示词", fontSize = 11.sp, color = c.muted, fontWeight = FontWeight.SemiBold)
                    Text(revised, fontSize = 12.5.sp, lineHeight = 19.sp, color = c.inkSecondary)
                }
            }
        }
        DetailSection("执行结果", if (status == "succeeded") "成功" else statusText) {
            val shape = RoundedCornerShape(10.dp)
            Column(Modifier.fillMaxWidth().background(colors.fill, shape).border(1.dp, colors.border, shape)
                .padding(horizontal = 12.dp, vertical = 11.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                val headline = when {
                    failed -> statusText
                    status == "running" -> if (name == "ask_user") "等你回答" else "工具运行中"
                    status != "succeeded" -> statusText
                    else -> part.value("message") ?: part.value("summary") ?: result?.value("message") ?: statusText
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    if (status == "running") ToolSpinner() else Icon(statusIcon, null, Modifier.size(15.dp), tint = colors.ink)
                    Text(headline, fontWeight = FontWeight.Bold, fontSize = 13.sp, lineHeight = 18.sp, color = colors.ink)
                }
                val body = remember(part, headline) {
                    buildList {
                        addAll(listOfNotNull(if (failed) errorDetail(part) else null, part.value("summary"), part.value("message"), result?.value("message"), result?.value("answer")))
                        if (name == "ask_user") {
                            part.value("question")?.let { add(it) }
                            questionAnswer(part).takeIf { it.isNotBlank() }?.let { add("你的回答：$it") }
                        }
                        if (result != null && !image) add(pretty.toJson(result))
                        for (key in listOf("chart","check_steps","edit_rows")) part.get(key)?.takeUnless { it.isJsonNull }?.let { add(pretty.toJson(it)) }
                    }.distinct().filter { it != headline }.joinToString("\n")
                }
                if (body.isNotBlank()) Text(body, color = if (failed) colors.ink else c.ink, fontSize = 13.sp, lineHeight = 20.sp)
                if (image && status == "succeeded") {
                    val preview = remember(part, message.content, steps) { generatedImagePreview(part, message.content, steps) }
                    if (preview != null) ZoomableImage(preview,"生成图片",Modifier.fillMaxWidth().heightIn(min = 96.dp,max = 220.dp).clip(RoundedCornerShape(8.dp)))
                }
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
    FloatingStudySheet(close, halfScreen = true) {
        Text("搜索来源", fontWeight = FontWeight.Bold, fontSize = 17.sp)
        SourceList(hits)
        if (note != null) Text(note)
    }
}

@Composable private fun SourceList(hits: List<JsonObject>) {
    val c = LocalNautilusColors.current
    val browser = LocalBrowser.current
    hits.forEachIndexed { i,hit ->
        val h = hydrated(hit)
        if (i > 0) HorizontalDivider(color = c.line)
        Row(Modifier.fillMaxWidth().heightIn(min = 83.dp).clickable { h.stringOrNull("url")?.let(browser::openExternal) },
            verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(11.dp)) {
            SourceCard(h,Modifier.size(92.dp,68.dp))
            Column {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    SiteBadge(h)
                    Text(site(h),fontSize = 12.sp, color = c.muted)
                }
                Text("${i + 1}  ${h.value("title") ?: site(h)}", fontSize = 14.sp, color = c.ink)
            }
        }
    }
}
