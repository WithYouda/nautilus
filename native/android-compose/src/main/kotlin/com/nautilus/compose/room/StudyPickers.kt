package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.text.font.FontWeight
import kotlin.math.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun FloatingStudySheet(close: () -> Unit, fixedHeight: Boolean = false,
    halfScreen: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    val c = LocalNautilusColors.current
    ModalBottomSheet(onDismissRequest = close, dragHandle = null, containerColor = Color.Transparent,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        BoxWithConstraints(Modifier.fillMaxWidth()) {
            val panelHeight = when {
                halfScreen -> Modifier.heightIn(min = maxHeight * .42f, max = maxHeight * .62f)
                fixedHeight -> Modifier.height(minOf(maxHeight * .75f, 720.dp))
                else -> Modifier
            }
            Column(Modifier.fillMaxWidth().padding(start = 8.dp, end = 8.dp, bottom = 8.dp).then(panelHeight)
                .clip(RoundedCornerShape(22.dp, 22.dp, 32.dp, 32.dp)).background(c.card)
                .padding(horizontal = 15.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Spacer(Modifier.align(Alignment.CenterHorizontally).size(34.dp, 4.dp).background(c.line, CircleShape))
                Column(if (fixedHeight) Modifier.fillMaxSize() else Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    LocalToolError.current?.let { Text(it, color = c.red) }
                    content()
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun ReasoningSheet(config: JsonObject?,busy: Boolean,close: () -> Unit,select: (JsonObject,Boolean) -> Unit) {
    val c = LocalNautilusColors.current
    val cap = config?.obj("reasoning_capability")
    val choices = remember(cap) { buildList {
        if (cap?.stringOrNull("state") == "available") {
            if (cap.stringOrNull("supports_off") == "true") add(fields("mode" to "off"))
            add(fields("mode" to "default"))
            if (cap.strings("efforts").isEmpty() && cap.stringOrNull("supports_on") == "true") add(fields("mode" to "on"))
            for (effort in cap.strings("efforts")) add(fields("mode" to "effort","effort" to effort))
        }
    } }
    var index by remember(config?.stringOrNull("provider_model_id"), choices) { mutableFloatStateOf(choices.indexOf(config?.obj("reasoning")).takeIf { it >= 0 }?.toFloat()
        ?: choices.indexOfFirst { it.stringOrNull("mode") == "default" }.coerceAtLeast(0).toFloat()) }
    var asDefault by remember { mutableStateOf(false) }
    val enabled = !busy && config?.stringOrNull("provider_model_id") != null
    FloatingStudySheet(close) {
        if (choices.isNotEmpty()) {
            val nearest = choices[index.roundToInt()]
            val lower = index.toInt()
            val fraction = index - lower
            val progress = (reasoningLevel(choices[lower])*(1-fraction) + reasoningLevel(choices[ceil(index).toInt()])*fraction)/6f
            fun label(item: JsonObject) = if (item.stringOrNull("mode") == "default") "自动" else reasoningLabel(item)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("思考强度", fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = c.ink)
                    Text(label(nearest),fontSize = 31.sp,fontWeight = FontWeight.Bold,color = c.ink)
                }
                ReasoningRoute(progress)
            }
            if (choices.size > 1) Slider(index,{ index = it },enabled = enabled,valueRange = 0f..choices.lastIndex.toFloat(),
                onValueChangeFinished = { index = index.roundToInt().toFloat(); select(choices[index.toInt()],asDefault) },
                thumb = { Spacer(Modifier.size(22.dp).background(Color.White,CircleShape).border(2.dp,routeColor(progress),CircleShape)) },
                track = { Box(Modifier.fillMaxWidth().height(5.dp).background(c.line,CircleShape)) {
                    Spacer(Modifier.fillMaxWidth(index/choices.lastIndex).fillMaxHeight().background(routeColor(progress),CircleShape))
                } })
            Row(Modifier.fillMaxWidth(),horizontalArrangement = Arrangement.SpaceBetween) {
                choices.forEachIndexed { i,item ->
                    Text(label(item),Modifier.clickable(enabled) { index = i.toFloat(); select(item,asDefault) }.padding(vertical = 5.dp),
                        fontSize = 12.sp,color = if (item == nearest) c.red else c.muted)
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("设为此模型默认值",Modifier.weight(1f),fontSize = 13.sp)
                Switch(asDefault,{ asDefault = it },enabled = enabled)
            }
        } else Text("当前模型没有可调思考强度。",color = c.muted)
        cap?.obj("budget")?.let { budget ->
            var amount by remember { mutableStateOf(config.obj("reasoning")?.stringOrNull("budget_tokens") ?: budget["min"].asString) }
            OutlinedTextField(amount,{ amount = it },label = { Text("自定义预算（Token）") },singleLine = true)
            val n = amount.toIntOrNull(); val max = budget.stringOrNull("max")?.toIntOrNull() ?: Int.MAX_VALUE
            TextButton({ select(fields("mode" to "budget").apply { addProperty("budget_tokens",n) },asDefault) },
                enabled = enabled && n != null && n in budget["min"].asInt..max) { Text("应用预算") }
        }
    }
}

@Composable internal fun PickerRow(label: String,selected: Boolean,enabled: Boolean = true,click: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled,onClick = click).padding(vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(label,Modifier.weight(1f),color = if (enabled) LocalNautilusColors.current.ink else LocalNautilusColors.current.muted)
        if (selected) Icon(StudyIcons.Check,"已选",Modifier.size(18.dp))
    }
}
internal fun searchLabel(mode: String?) = when (mode) { "native" -> "模型内置"; "external" -> "外部搜索"; else -> "关闭" }

@Composable internal fun SearchModeSheet(api: StudyRoomTools,chosen: JsonObject?,effective: JsonObject?,busy: Boolean,
                                        close: () -> Unit,select: (JsonObject) -> Unit) {
    var settings by remember { mutableStateOf<JsonObject?>(null) }
    var provider by remember { mutableStateOf<JsonObject?>(null) }
    var error by remember { mutableStateOf(false) }
    var version by remember { mutableIntStateOf(0) }
    LaunchedEffect(version,effective) {
        try {
            settings = api.gateway.exchange("search","settings").asJsonObject
            provider = api.providers().firstOrNull { it.stringOrNull("id") == effective?.stringOrNull("provider_profile_id") }
            error = false
        } catch (e: CancellationException) { throw e } catch (_: Exception) { error = true }
    }
    val mode = chosen?.stringOrNull("mode") ?: "off"
    val protocol = effective?.stringOrNull("provider_kind")
    val modelId = effective?.stringOrNull("model_id")
    val native = if (provider?.stringOrNull("base_url")?.let { runCatching { java.net.URI(it).host }.getOrNull() } == "api.deepseek.com")
        modelId == "deepseek-flash" || (protocol == "openai_responses" && modelId == "deepseek-v4-pro")
        else protocol in setOf("google","anthropic","openai_responses")
    StudySheet("联网搜索",close) {
        PickerRow("关闭",mode == "off",!busy) { select(fields("mode" to "off")) }
        PickerRow("模型内置",mode == "native",!busy && native) { select(fields("mode" to "native")) }
        Text("外部搜索",fontSize = 13.sp,color = LocalNautilusColors.current.muted)
        for (service in settings?.rows("services").orEmpty()) {
            val id = service["id"].asString
            PickerRow(service["name"].asString,mode == "external" && chosen?.stringOrNull("service_id") == id,!busy) {
                select(if (mode == "external" && chosen?.stringOrNull("service_id") == id) chosen else fields("mode" to "external","service_id" to id))
            }
        }
        if (settings != null && settings?.rows("services").isNullOrEmpty()) Text("尚未配置搜索服务")
        if (error) TextButton({ version++ }) { Text("读取失败，重试") }
    }
}

internal fun latestUploadedVersions(versions: List<JsonObject>): List<JsonObject> {
    val uploaded = versions.filter { version ->
        if (version.obj("original") == null) return@filter false
        val origin = version.obj("attachment")?.stringOrNull("origin")
        if (origin == "uploaded" || origin == "ocr") return@filter true
        val provenance = version.obj("provenance") ?: version.stringOrNull("provenance_json")?.let {
            runCatching { JsonParser.parseString(it).asJsonObject }.getOrNull()
        }
        provenance?.stringOrNull("kind") == "user_text"
    }
    return uploaded.groupBy { it.stringOrNull("material_id") ?: it["id"].asString }.values
        .map { group -> group.maxBy { it.stringOrNull("version")?.toIntOrNull() ?: 0 } }
        .sortedByDescending { it.stringOrNull("created_at") }
}

private fun materialKind(version: JsonObject): String {
    val metadata = version.obj("attachment")?.stringOrNull("kind")
    if (metadata != null) return metadata
    val media = version.obj("original")?.stringOrNull("media_type")
    return when {
        media?.startsWith("image/") == true -> "image"
        media == "application/pdf" -> "pdf"
        else -> "text"
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun ConversationMaterialsSheet(
    title: String,conversationId: String?,versions: List<JsonObject>?,selected: List<String>,busy: Boolean,
    close: () -> Unit,toggle: (JsonObject,Boolean) -> Unit,
) {
    val c = LocalNautilusColors.current
    val showFilters = versions.orEmpty().size > 1
    var filter by remember(conversationId,title,showFilters) { mutableStateOf("全部") }
    val filtered = remember(versions,filter) {
        versions.orEmpty().filter { filter == "全部" || (filter == "图片") == (materialKind(it) == "image") }
    }
    ModalBottomSheet(onDismissRequest = close,containerColor = c.card,contentColor = c.ink,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(start = 18.dp,end = 18.dp,bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title,fontWeight = FontWeight.Bold,fontSize = 19.sp,color = c.ink)
            LocalToolError.current?.let { Text(it,color = c.red) }
            if (showFilters) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (label in listOf("全部","图片","文件")) {
                    val active = label == filter
                    Text(label,Modifier.clip(CircleShape).background(if (active) c.blue else c.surface)
                        .selectable(active,role = Role.Tab) { filter = label }.padding(horizontal = 12.dp,vertical = 5.dp),
                        color = if (active) Color.White else c.ink,fontSize = 13.sp)
                }
            }
            if (filtered.isEmpty() && LocalToolError.current == null) {
                Text(when {
                    versions == null -> "正在读取…"
                    versions.isNotEmpty() -> "没有匹配的资料"
                    title == "已上传附件" -> "还没有已上传的附件"
                    else -> "暂无资料"
                },color = c.muted)
            }
            LazyColumn(Modifier.fillMaxWidth().weight(1f,fill = false)) {
                items(filtered,key = { it["id"].asString }) { item ->
                    val id = item["id"].asString
                    val name = item.stringOrNull("title") ?: item.obj("original")?.stringOrNull("filename") ?: "资料"
                    val kind = materialKind(item)
                    val checked = id in selected
                    Row(Modifier.fillMaxWidth().toggleable(checked,enabled = !busy,role = Role.Checkbox) { toggle(item,it) }
                        .heightIn(min = 64.dp).padding(vertical = 6.dp),verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        val thumb = Modifier.size(52.dp).clip(RoundedCornerShape(8.dp))
                        if (conversationId != null && (kind == "image" || kind == "pdf")) {
                            ZoomableImage(materialPreviewUrl(conversationId,id),name,thumb,crop = true,pagePreview = kind == "pdf")
                        } else Box(thumb.background(c.surface),contentAlignment = Alignment.Center) {
                            Icon(StudyIcons.FileText,null,Modifier.size(20.dp),tint = c.blue)
                        }
                        Column(Modifier.weight(1f)) {
                            Text(name,color = c.ink,fontSize = 15.sp,maxLines = 2,overflow = TextOverflow.Ellipsis)
                            Text(when (kind) { "image" -> "图片"; "pdf" -> "PDF"; else -> "文档" },
                                color = c.muted,fontSize = 12.sp)
                        }
                        Box(Modifier.size(22.dp).then(if (checked) Modifier.background(c.blue,CircleShape)
                            else Modifier.border(1.5.dp,c.line,CircleShape)),contentAlignment = Alignment.Center) {
                            if (checked) Icon(StudyIcons.Check,null,Modifier.size(14.dp),tint = Color.White)
                        }
                    }
                }
            }
        }
    }
}
