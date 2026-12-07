package com.nautilus.compose.settings

import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.room.limitChoice
import com.nautilus.compose.room.parseContextLimit

internal fun modelEditorTabs(type: String): List<String> =
    if (type == "chat") listOf("基础", "能力", "内置工具") else listOf("基础", "能力")

@Composable internal fun ProviderModelEditor(provider: JsonObject, connection: JsonObject, existing: String,
    api: SettingsApi, back: () -> Unit) {
    val records = provider.pRecords()
    val record = records.find { it.pText("model_id") == existing } ?: JsonObject()
    if (existing.isNotEmpty() && record.size() == 0) { Text("模型不存在"); return }
    val caps = record.pObject("capabilities")
    val options = connection.pObject("model_options")
    val initial = options.pObject(existing)
    val hasOptions = options.has(existing)
    val initialType = initial.pText("type", providerModelType(existing))
    var upstream by remember { mutableStateOf(existing) }
    var name by remember { mutableStateOf(initial.pText("name", record.pText("display_name", existing))) }
    var type by remember { mutableStateOf(initialType) }
    var enabled by remember { mutableStateOf(record.pBool("enabled", true)) }
    val initialInputs = when {
        hasOptions -> initial.pStrings("inputs")
        caps.has("input_modalities") -> caps.pStrings("input_modalities")
        else -> listOf("text")
    }
    var inputs by remember { mutableStateOf(initialInputs) }
    val initialOutputs = when {
        hasOptions -> initial.pStrings("outputs")
        caps.has("output_modalities") -> caps.pStrings("output_modalities")
        else -> listOf(if (initialType == "image") "image" else "text")
    }
    var outputs by remember { mutableStateOf(initialOutputs) }
    val initialContext = initial.pText("context", caps.pText("max_context_tokens", if (existing.isEmpty()) "128000" else ""))
    var contextTokens by remember { mutableStateOf(initialContext) }
    val initialLimit = initial.pText("auto_compact_tokens")
    val initialChoice = limitChoice(initial.pText("auto_compact_mode"), initialLimit.toIntOrNull())
    var compactChoice by remember { mutableStateOf(initialChoice) }
    var compactInput by remember { mutableStateOf(initialLimit) }
    val compactDirty = compactChoice != initialChoice || compactInput != initialLimit
    val initialOverrides = remember(initial) {
        if (hasOptions && initial.get("ability_overrides")?.isJsonObject != true) JsonObject().apply {
            listOf("tools", "reasoning").forEach { addProperty(it, it in initial.pStrings("abilities")) }
        } else initial.pObject("ability_overrides")
    }
    var abilityOverrides by remember { mutableStateOf(initialOverrides) }
    val initialRoute = initial.get("route")?.takeIf { it.isJsonObject }?.asJsonObject
    var route by remember { mutableStateOf(initialRoute) }
    var headers by remember { mutableStateOf(initial.pObject("headers").providerPairs()) }
    var bodyFields by remember { mutableStateOf(initial.pObject("body").providerPairs(body = true)) }
    var tab by rememberSaveable { mutableStateOf("基础") }
    var advanced by remember { mutableStateOf(false) }
    val action = providerAction()
    SettingsDirtyGuard(upstream != existing || name != initial.pText("name", record.pText("display_name", existing)) ||
        type != initialType || enabled != record.pBool("enabled", true) || inputs != initialInputs || outputs != initialOutputs ||
        contextTokens != initialContext || compactDirty || abilityOverrides != initialOverrides || route != initialRoute ||
        headers != initial.pObject("headers").providerPairs() || bodyFields != initial.pObject("body").providerPairs(body = true))
    ProviderRead(api, { api.get("/api/ai/model-ability-specs").asJsonObject }) { specs ->
        val modelName = upstream.trim()
        val effectiveProtocol = route?.pText("protocol") ?: provider.pText("api_protocol", "openai_compatible")
        val effectiveUrl = route?.pText("url") ?: provider.pText("base_url")
        val spec = specs.pObject(modelName)
        val localSpec = effectiveProtocol in spec.pStrings("protocols")
        fun ability(key: String): Boolean? {
            if (abilityOverrides.has(key)) return abilityOverrides.pBool(key)
            if (key == "reasoning" && !hasOptions && route == null && caps.get("supports_reasoning")?.isJsonPrimitive == true)
                return caps.pBool("supports_reasoning")
            if (localSpec && spec.has(key)) return spec.pBool(key)
            return null
        }
        ProviderTabs(modelEditorTabs(type), tab) { tab = it }
        when (tab) {
            "基础" -> {
                ProviderField("模型 ID", upstream, {
                    if (name.isBlank() || name == upstream) name = it.take(120)
                    upstream = it.take(120)
                }, readOnly = existing.isNotEmpty())
                ProviderField("显示名称", name, { name = it.take(120) })
                ProviderSwitch("启用模型", enabled, enabled = existing.isNotEmpty()) { enabled = it }
                ProviderPick("模型类型", type, mapOf("chat" to "对话", "embedding" to "嵌入", "image" to "图像")) {
                    type = it
                }
                ProviderFold("高级设置", advanced) { advanced = !advanced }
                if (advanced) {
                    val routing = route
                    ProviderSwitch("提供商重写", routing != null) { selected ->
                        route = if (selected) JsonObject().apply {
                            addProperty("protocol", provider.pText("api_protocol", "openai_compatible"))
                            addProperty("url", provider.pText("base_url")); addProperty("key", "")
                        } else null
                    }
                    if (routing != null) {
                        fun field(key: String, value: String) { route = routing.deepCopy().apply { addProperty(key, value) } }
                        ProviderPick("接口类型", routing.pText("protocol"), providerProtocols) { field("protocol", it) }
                        ProviderField("连接地址", routing.pText("url"), { field("url", it) })
                        ProviderField("连接密钥", routing.pText("key"), { field("key", it) }, secret = true,
                            hint = if (routing.get("key")?.isJsonNull == true) "已保存" else "沿用提供方密钥")
                    }
                    ProviderPairs("自定义请求头", "headers", headers) { headers = it }
                    ProviderPairs("自定义请求体", "body", bodyFields) { bodyFields = it }
                }
            }
            "能力" -> {
                Text("输入模态", style = MaterialTheme.typography.titleSmall)
                ModalityChips(mapOf("text" to "文本", "image" to "图片", "video" to "视频", "audio" to "音频"),
                    inputs, onChange = { inputs = it })
                val fileSupport = when {
                    "file" in inputs || caps.pBool("supports_file_input") -> "支持"
                    caps.get("supports_file_input")?.isJsonPrimitive == true -> "不支持"
                    else -> "未确认"
                }
                Text("文件输入　$fileSupport", style = MaterialTheme.typography.bodySmall)
                Text("输出模态", style = MaterialTheme.typography.titleSmall)
                ModalityChips(mapOf("text" to "文本", "image" to "图片"), outputs, onChange = { outputs = it })
                if (type == "chat") {
                    mapOf("tools" to "工具调用", "reasoning" to "推理").forEach { (key, label) ->
                        val supported = ability(key)
                        ProviderSwitch(if (supported == null) "$label · 待确认" else label, supported == true) {
                            abilityOverrides = abilityOverrides.deepCopy().apply { addProperty(key, it) }
                        }
                    }
                    val host = Uri.parse(effectiveUrl)
                    val searchAvailable = if (host.scheme.equals("https", true) && host.host.equals("api.deepseek.com", true) &&
                        (host.port == -1 || host.port == 443)) {
                        modelName == "deepseek-flash" || (effectiveProtocol == "openai_responses" && modelName == "deepseek-v4-pro")
                    } else effectiveProtocol in setOf("google", "anthropic", "openai_responses")
                    Text("模型内置联网搜索　" + if (searchAvailable) "可用" else "不可用")
                    var customLength by remember {
                        mutableStateOf(contextTokens.isNotBlank() && contextTokens !in listOf("128000", "200000", "1000000"))
                    }
                    ProviderPick("上下文长度", if (customLength) "custom" else contextTokens,
                        mapOf("" to "沿用模型默认", "128000" to "128K", "200000" to "200K", "1000000" to "1M", "custom" to "自定义")) {
                        customLength = it == "custom"
                        if (!customLength) contextTokens = it
                    }
                    if (customLength) ProviderField("自定义长度（Token）", contextTokens, { contextTokens = it }, number = true)
                    ModelCompactSettings(compactChoice, compactInput, !action.busy, choose = { choice ->
                        compactChoice = choice
                        if (choice == "560000" || choice == "200000") compactInput = choice
                    }, edit = {
                        compactInput = it
                        compactChoice = limitChoice("fixed", parseContextLimit(it))
                    })
                    SavedModelReasoning(api, provider, record, modelName)
                    ProviderTeachingSupport(api, provider, record)
                }
            }
            else -> ProviderHostedTools(api, provider, connection, record.pText("id"))
        }
        ProviderFeedback(action)
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            TextButton(back) { Text("取消") }
            Button({ action.run {
                providerRequire(modelName.isNotBlank() && name.isNotBlank()) { "请填写模型 ID 和显示名称" }
                providerRequire(contextTokens.isBlank() || (contextTokens.toIntOrNull() ?: 0) > 0) { "请输入有效的上下文长度" }
                val compactMode = if (compactChoice == "off" || compactChoice == "inherit") compactChoice else "fixed"
                val compactTokens = parseContextLimit(compactInput)
                providerRequire(type != "chat" || compactMode != "fixed" || compactTokens != null) { "请输入有效的 Token 上限（至少 10k）" }
                providerRequire(route?.pText("url")?.isBlank() != true) { "请填写重写地址" }
                val providerId = provider.pText("id")
                val path = providerPath(providerId)
                val liveRecords = api.get("$path/models").asJsonArray.map { it.asJsonObject }
                providerRequire(existing.isNotEmpty() || liveRecords.none { it.pText("model_id") == modelName }) { "这个模型 ID 已存在" }
                val latest = api.get("$path/connection").asJsonObject
                providerRequire(options.get(modelName) == latest.pObject("model_options").get(modelName)) { "模型配置已变化，请重新打开" }
                val item = initial.deepCopy().apply {
                    addProperty("name", name.trim()); addProperty("type", type)
                    add("inputs", inputs.pArray()); add("outputs", outputs.pArray())
                    add("abilities", listOf("tools", "reasoning").filter { ability(it) == true }.pArray())
                    add("ability_overrides", abilityOverrides); addProperty("context", contextTokens.toIntOrNull())
                    if (type == "chat" && compactDirty) {
                        addProperty("auto_compact_mode", compactMode)
                        if (compactMode == "fixed") addProperty("auto_compact_tokens", compactTokens) else remove("auto_compact_tokens")
                    }
                    add("route", route ?: JsonNull.INSTANCE); add("headers", headers.providerObject("headers"))
                    add("body", bodyFields.providerObject("body"))
                }
                val changed = JsonObject().apply {
                    add("connection_settings", latest.deepCopy().apply {
                        add("model_options", latest.pObject("model_options").deepCopy().apply { add(modelName, item) })
                    })
                    if (existing.isEmpty() || enabled != record.pBool("enabled")) {
                        val ids = liveRecords.filter { it.pBool("enabled") }.map { it.pText("model_id") }.toMutableSet()
                        if (enabled) ids.add(modelName) else ids.remove(modelName)
                        providerRequire(ids.isNotEmpty()) { "请至少保留一个已启用的模型" }
                        if (provider.pText("model") !in ids) addProperty("model", ids.first())
                        add("model_ids", ids.pArray())
                    }
                }
                api.patch(path, changed)
                back()
            } }, enabled = !action.busy) { Text(if (existing.isEmpty()) "添加" else "保存") }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable private fun ModalityChips(choices: Map<String, String>, values: List<String>, onChange: (List<String>) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        choices.forEach { (id, label) -> FilterChip(selected = id in values,
            onClick = { onChange(if (id in values) values - id else values + id) }, label = { Text(label) }) }
    }
}

@Composable private fun SavedModelReasoning(api: SettingsApi, provider: JsonObject, record: JsonObject, upstream: String) {
    var expanded by remember { mutableStateOf(false) }
    ProviderFold("默认思考设置", expanded) { expanded = !expanded }
    if (!expanded) return
    if (record.pText("id").isEmpty()) { Text("先保存模型，再设置默认思考强度。"); return }
    val path = "${providerModelPath(provider.pText("id"), record.pText("id"))}/reasoning-support"
    ProviderRead(path, { api.get(path).asJsonObject }) { initial ->
        var saved by remember(initial) { mutableStateOf(initial) }
        var draft by remember(saved) { mutableStateOf<JsonObject?>(null) }
        val action = providerAction()
        SettingsDirtyGuard(draft != null)
        ProviderReasoning(api, provider, upstream, provider.pText("base_url"), saved.pText("protocol"), "", draft) { draft = it }
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton({ action.run {
                val body = requireNotNull(draft).deepCopy().apply { addProperty("expected_revision", saved.pText("revision")) }
                saved = api.put(path, body).asJsonObject
                action.message = "已保存思考设置"
            } }, enabled = draft != null && !action.busy) { Text("保存思考设置") }
        }
        ProviderFeedback(action)
    }
}
