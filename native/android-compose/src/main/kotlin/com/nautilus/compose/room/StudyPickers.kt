package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.text.font.FontWeight
import kotlin.math.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun FloatingStudySheet(close: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    val c = LocalNautilusColors.current
    ModalBottomSheet(onDismissRequest = close, dragHandle = null, containerColor = Color.Transparent,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(start = 8.dp,end = 8.dp,bottom = 8.dp)
            .clip(RoundedCornerShape(22.dp,22.dp,32.dp,32.dp)).background(c.card)
            .verticalScroll(rememberScrollState()).padding(horizontal = 15.dp,vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Spacer(Modifier.align(Alignment.CenterHorizontally).size(33.dp,4.dp).background(c.line,CircleShape))
            LocalToolError.current?.let { Text(it,color = c.red) }
            content()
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
    var index by remember(config) { mutableFloatStateOf(choices.indexOf(config?.obj("reasoning")).takeIf { it >= 0 }?.toFloat()
        ?: choices.indexOfFirst { it.stringOrNull("mode") == "default" }.coerceAtLeast(0).toFloat()) }
    var asDefault by remember { mutableStateOf(false) }
    val enabled = !busy && config?.stringOrNull("provider_model_id") != null
    FloatingStudySheet(close) {
        Text("思考设置",fontWeight = FontWeight.Bold,fontSize = 18.sp,color = c.ink)
        if (choices.isNotEmpty()) {
            val nearest = choices[index.roundToInt()]
            val lower = index.toInt()
            val fraction = index - lower
            val progress = (reasoningLevel(choices[lower])*(1-fraction) + reasoningLevel(choices[ceil(index).toInt()])*fraction)/6f
            fun label(item: JsonObject) = if (item.stringOrNull("mode") == "default") "自动" else reasoningLabel(item)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("思考强度",fontSize = 12.sp,color = c.muted)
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
            Text("用于下一条回答。",color = c.muted,fontSize = 12.sp)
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

@Composable internal fun ConversationMaterialsSheet(versions: List<JsonObject>,selected: List<String>,busy: Boolean,
                                                   close: () -> Unit,toggle: (JsonObject,Boolean) -> Unit) {
    StudySheet("对话资料",close) {
        if (versions.isEmpty()) Text("暂无资料")
        for (v in versions) {
            val checked = v["id"].asString in selected
            PickerRow(v.stringOrNull("title") ?: "资料",checked,!busy) { toggle(v,!checked) }
        }
    }
}
