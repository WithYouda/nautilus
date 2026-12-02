package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException

@Composable internal fun ModelPickerSheet(api: StudyRoomTools,config: JsonObject?,busy: Boolean,
                                         close: () -> Unit,select: (String,String) -> Unit) {
    var providers by remember { mutableStateOf(emptyList<JsonObject>()) }
    var error by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    var filter by remember { mutableStateOf("") }
    val c = LocalNautilusColors.current
    LaunchedEffect(attempt) {
        try { providers = api.providers(); error = false }
        catch (e: CancellationException) { throw e } catch (_: Exception) { error = true }
    }
    StudySheet("选择模型",close) {
        OutlinedTextField(filter,{ filter = it },Modifier.fillMaxWidth(),singleLine = true,label = { Text("搜索模型") })
        if (error) TextButton({ attempt++ }) { Text("读取失败，重试") }
        for (p in providers.filter { it["enabled"]?.asBoolean == true }) {
            val name = p["display_name"].asString
            val models = p.rows("models").filter { it["enabled"]?.asBoolean == true &&
                (filter.isBlank() || listOf(name,it.stringOrNull("display_name"),it.stringOrNull("model_id")).any { v -> v?.contains(filter,true) == true }) }
            if (models.isNotEmpty()) Text(name,color = c.muted,fontSize = 12.sp)
            for (m in models) {
                val selected = config?.stringOrNull("provider_profile_id") == p.stringOrNull("id") && config?.stringOrNull("provider_model_id") == m.stringOrNull("id")
                Row(Modifier.fillMaxWidth().clickable(!busy) { if (selected) close() else select(p["id"].asString,m["id"].asString) }.padding(vertical = 7.dp),
                    verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    StudyBrand(m.stringOrNull("model_id"),false,Modifier.size(24.dp))
                    Text(m.stringOrNull("display_name") ?: m["model_id"].asString,Modifier.weight(1f),overflow = TextOverflow.Ellipsis,maxLines = 2)
                    val caps = m.obj("capabilities")
                    for ((key,icon,label) in listOf(Triple("supports_reasoning",Icons.Default.Psychology,"思考"),
                        Triple("supports_image_input",Icons.Default.Image,"图片"),Triple("supports_file_input",Icons.Default.AttachFile,"文件"),
                        Triple("supports_web_search",Icons.Default.Language,"联网"))) {
                        if (caps?.stringOrNull(key) == "true") Icon(icon,label,Modifier.size(16.dp),tint = c.blue)
                    }
                    if (selected) Icon(Icons.Default.Check,"当前模型",Modifier.size(17.dp))
                }
            }
        }
    }
}

@Composable internal fun ReasoningSheet(config: JsonObject?,busy: Boolean,close: () -> Unit,select: (JsonObject,Boolean) -> Unit) {
    val cap = config?.obj("reasoning_capability")
    var asDefault by remember { mutableStateOf(false) }
    StudySheet("思考强度",close) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text("设为此模型默认值",Modifier.weight(1f))
            Switch(asDefault,{ asDefault = it },enabled = !busy)
        }
        val choices = buildList {
            add(fields("mode" to "default"))
            if (cap?.stringOrNull("state") == "available") {
                if (cap.stringOrNull("supports_off") == "true") add(fields("mode" to "off"))
                if (cap.stringOrNull("supports_on") == "true") add(fields("mode" to "on"))
                for (effort in cap.strings("efforts")) add(fields("mode" to "effort","effort" to effort))
            }
        }
        for (choice in choices) PickerRow(reasoningLabel(choice),choice == config?.obj("reasoning"),!busy && config?.stringOrNull("provider_model_id") != null) { select(choice,asDefault) }
        cap?.obj("budget")?.let { budget ->
            var amount by remember { mutableStateOf(config?.obj("reasoning")?.stringOrNull("budget_tokens") ?: budget["min"].asString) }
            OutlinedTextField(amount,{ amount = it },label = { Text("自定义预算（Token）") },singleLine = true)
            val n = amount.toIntOrNull(); val max = budget.stringOrNull("max")?.toIntOrNull() ?: Int.MAX_VALUE
            TextButton({ select(fields("mode" to "budget").apply { addProperty("budget_tokens",n) },asDefault) },
                enabled = !busy && n != null && n in budget["min"].asInt..max) { Text("应用预算") }
        }
    }
}

@Composable internal fun PickerRow(label: String,selected: Boolean,enabled: Boolean = true,click: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled,onClick = click).padding(vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(label,Modifier.weight(1f),color = if (enabled) LocalNautilusColors.current.ink else LocalNautilusColors.current.muted)
        if (selected) Icon(Icons.Default.Check,"已选",Modifier.size(18.dp))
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
