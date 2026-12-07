package com.nautilus.compose.settings

import android.net.Uri
import android.util.Base64
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.ports.HostFilePort
import com.nautilus.compose.ports.HostAppControlPort
import com.nautilus.compose.room.StudyBrand
import kotlinx.coroutines.CancellationException

@Composable internal fun <T : Any> ProviderRead(binding: Any, load: suspend () -> T, neutralError: Boolean = false, content: @Composable (T) -> Unit) {
    var retry by remember(binding) { mutableIntStateOf(0) }
    var result by remember(binding) { mutableStateOf<T?>(null) }
    var error by remember(binding, retry) { mutableStateOf("") }
    LaunchedEffect(binding, retry) {
        try { result = load() } catch (e: CancellationException) { throw e } catch (e: Exception) {
            error = providerError(e)
        }
    }
    val data = result
    when {
        data != null -> content(data)
        error.isNotEmpty() -> { Text(error, color = if (neutralError) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.error); TextButton({ retry++ }) { Text("重试") } }
        else -> LinearProgressIndicator(Modifier.fillMaxWidth())
    }
}

@Composable internal fun ProviderSettingsScreen(page: String, api: SettingsApi, open: (String) -> Unit, back: () -> Unit,
    files: HostFilePort, control: HostAppControlPort) {
    var revision by remember(page, api) { mutableIntStateOf(0) }
    val parts = page.split('/').map(Uri::decode)
    val id = parts.getOrNull(1).orEmpty()
    ProviderRead(Triple(page, api, revision), { api.get(PROVIDERS).asJsonArray.map { it.asJsonObject } }) { providers ->
        val provider = providers.find { it.pText("id") == id }
        when {
            id.isEmpty() -> ProviderList(providers, api, open, control) { revision++ }
            id == "import" -> {
                var imported by remember { mutableStateOf<ProviderImport?>(null) }
                val seed = imported
                if (seed == null) ProviderImportPanel(files, control) { imported = it }
                else ProviderDetail(seed.profile, seed.connection, providers.isEmpty(), api, open, back) { back() }
            }
            id == "preset" -> {
                val preset = providerPresets.find { it.name == parts.getOrNull(2) }
                if (preset == null) Text("提供方不存在") else ProviderDetail(preset.profile, JsonObject(), providers.isEmpty(), api, open, back) { back() }
            }
            id == "new" -> ProviderDetail(JsonObject(), JsonObject(), providers.isEmpty(), api, open, back) { back() }
            provider == null -> Text("提供方不存在")
            else -> ProviderRead(Triple(id, api, revision), { api.get("${providerPath(id)}/connection").asJsonObject }) { connection ->
                if (parts.getOrNull(2) == "model") {
                    val modelId = parts.getOrNull(3).orEmpty()
                    ProviderModelEditor(provider, connection, modelId, api, back)
                } else ProviderDetail(provider, connection, false, api, open, back) { revision++ }
            }
        }
    }
}

private data class ProviderPreset(val name: String, val url: String, val protocol: String = "openai_compatible") {
    val profile = JsonObject().apply {
        addProperty("display_name", name); addProperty("base_url", url); addProperty("api_protocol", protocol)
    }
}
private val providerPresets = listOf(
    ProviderPreset("OpenAI", "https://api.openai.com/v1", "openai_responses"),
    ProviderPreset("Anthropic", "https://api.anthropic.com/v1", "anthropic"),
    ProviderPreset("Google", "https://generativelanguage.googleapis.com/v1beta", "google"),
    ProviderPreset("DeepSeek", "https://api.deepseek.com/v1"),
    ProviderPreset("通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
    ProviderPreset("Kimi", "https://api.moonshot.cn/v1"),
    ProviderPreset("智谱", "https://open.bigmodel.cn/api/paas/v4"),
    ProviderPreset("豆包", "https://ark.cn-beijing.volces.com/api/v3"),
    ProviderPreset("MiniMax", "https://api.minimaxi.com/anthropic/v1", "anthropic"),
    ProviderPreset("xAI", "https://api.x.ai/v1"),
)
private data class ProviderRow(val key: String, val name: String, val profile: JsonObject?)

@Composable private fun ProviderList(providers: List<JsonObject>, api: SettingsApi, open: (String) -> Unit,
    control: HostAppControlPort, refresh: () -> Unit) {
    var query by rememberSaveable { mutableStateOf("") }
    var sorting by rememberSaveable { mutableStateOf(false) }
    val orderKey = "nautilus.provider-settings.order"
    var order by remember(control) { mutableStateOf(runCatching {
        JsonParser.parseString(control.readNativePreference(orderKey) ?: "[]").asJsonArray.map { it.asString }
    }.getOrDefault(emptyList())) }
    val rows = remember(providers, order) {
        val configuredHosts = providers.map { Uri.parse(it.pText("base_url")).host }.toSet()
        val profiles = providers.map { ProviderRow(it.pText("id"), it.pText("display_name"), it) }
        val presets = providerPresets.filterNot { Uri.parse(it.url).host in configuredHosts }.map {
            ProviderRow("preset/" + Uri.encode(it.name), it.name, null)
        }
        (profiles + presets).sortedBy { row -> order.indexOf(row.key).let { if (it < 0) Int.MAX_VALUE else it } }
    }
    val currentRows by rememberUpdatedState(rows)
    val centers = remember { mutableMapOf<String, Float>() }
    fun move(from: String, to: String) {
        val next = currentRows.map { it.key }.toMutableList()
        val at = next.indexOf(to)
        if (at < 0 || from == to || !next.remove(from)) return
        next.add(at, from)
        order = next
        control.writeNativePreference(orderKey, next.pArray().toString())
    }
    if (!sorting) ProviderField("搜索提供方", query, { query = it })
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        Button({ open("provider/new") }) { Text("添加提供方") }
        OutlinedButton({ open("provider/import") }) { Text("导入提供方") }
        IconButton({ query = ""; sorting = !sorting }) {
            Icon(if (sorting) Icons.Default.Check else Icons.Default.Sort, if (sorting) "完成排序" else "排序提供方")
        }
        IconButton({ open("tools") }) { Icon(Icons.Default.Build, "学习室工具") }
    }
    val filtered = rows.filter { it.name.contains(query.trim(), true) }
    if (filtered.isEmpty()) Text("没有匹配的提供方")
    filtered.forEachIndexed { index, row ->
        key(row.key) {
            val provider = row.profile
            val action = providerAction()
            Card(Modifier.fillMaxWidth().onGloballyPositioned { centers[row.key] = it.positionInRoot().y + it.size.height / 2f }) {
                Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
                    Row(Modifier.fillMaxWidth().clickable(enabled = !sorting) { open("provider/${row.key}") },
                        verticalAlignment = Alignment.CenterVertically) {
                        StudyBrand(provider?.pText("model"), false, displayName = provider?.pObject("default_model")?.pText("display_name"),
                            providerName = row.name, baseUrl = provider?.pText("base_url"), apiProtocol = provider?.pText("api_protocol"))
                        Column(Modifier.padding(horizontal = 10.dp).weight(1f)) {
                            Text(row.name, style = MaterialTheme.typography.titleMedium)
                            if (provider != null && !sorting) Text(provider.pObject("default_model").pText("display_name", provider.pText("model")),
                                style = MaterialTheme.typography.bodySmall)
                        }
                        if (sorting) {
                            IconButton({ move(row.key, filtered[index - 1].key) }, enabled = index > 0) {
                                Icon(Icons.Default.KeyboardArrowUp, "上移${row.name}")
                            }
                            IconButton({ move(row.key, filtered[index + 1].key) }, enabled = index < filtered.lastIndex) {
                                Icon(Icons.Default.KeyboardArrowDown, "下移${row.name}")
                            }
                            Icon(Icons.Default.DragHandle, "拖动${row.name}", Modifier.size(40.dp).pointerInput(row.key) {
                                var y = 0f
                                detectDragGesturesAfterLongPress(onDragStart = { y = centers[row.key] ?: 0f }) { change, delta ->
                                    change.consume()
                                    y += delta.y
                                    currentRows.minByOrNull { kotlin.math.abs((centers[it.key] ?: y) - y) }?.let { move(row.key, it.key) }
                                }
                            })
                        } else Icon(Icons.Default.ChevronRight, "提供方设置")
                    }
                    if (provider != null && !sorting) {
                        val path = providerPath(row.key)
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            TextButton({ action.run { api.post("$path/default"); refresh() } },
                                enabled = !action.busy && !provider.pBool("is_default") && provider.pBool("enabled")) {
                                Text(if (provider.pBool("is_default")) "默认提供方" else "设为默认")
                            }
                            TextButton({ action.run {
                                val reply = api.post("$path/test").asJsonObject
                                providerRequire(reply.pBool("ok")) { when (reply.pText("kind")) {
                                    "auth_error" -> "提供方拒绝连接，请检查密钥和模型权限"
                                    "timeout" -> "连接测试超时"
                                    "rate_limited" -> "提供方暂时限制了请求"
                                    else -> "连接测试未成功，请检查提供方配置"
                                } }
                                action.message = "连接成功 · ${reply.pText("latency_ms")} 毫秒"
                            } }, enabled = !action.busy) { Text("测试连接") }
                            Spacer(Modifier.weight(1f))
                            Switch(checked = provider.pBool("enabled"), enabled = !action.busy, onCheckedChange = { enabled ->
                                action.run { api.patch(path, JsonObject().apply { addProperty("enabled", enabled) }); refresh() }
                            }, modifier = Modifier.providerDescription("启用${row.name}"))
                        }
                        if (!officialBilling(provider.pText("base_url"))) {
                            ProviderRead(row.key to api, { api.get("$path/balance-last") }, neutralError = true) { balance -> ProviderAmount(balance) }
                        }
                        ProviderFeedback(action)
                    }
                }
            }
        }
    }
}

internal fun officialBilling(url: String) = Uri.parse(url.trim()).let {
    it.scheme.equals("https", true) && it.host.equals("api.openai.com", true)
}

@Composable internal fun ProviderAmount(snapshot: JsonElement?) {
    val balance = snapshot?.takeIf { it.isJsonObject }?.asJsonObject
    if (balance == null || balance.pText("amount").isEmpty()) {
        Text("余额尚未查询", style = MaterialTheme.typography.bodySmall); return
    }
    val amount = balance.pText("amount")
    val formatted = when (val currency = balance.pText("currency")) {
        "CNY" -> "¥$amount"
        "USD" -> "$" + amount
        else -> "$amount $currency".trimEnd()
    }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text("余额  ", style = MaterialTheme.typography.bodySmall)
        Text(formatted, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.titleSmall)
    }
}

private val providerTabs = listOf("配置", "模型", "高级设置")

@Composable private fun ProviderDetail(provider: JsonObject, connection: JsonObject, first: Boolean, api: SettingsApi,
    open: (String) -> Unit, back: () -> Unit, refresh: () -> Unit) {
    val id = provider.pText("id")
    val path = providerPath(id)
    val new = id.isEmpty()
    var tab by rememberSaveable(id) { mutableStateOf("配置") }
    var name by remember(provider) { mutableStateOf(provider.pText("display_name")) }
    var url by remember(provider) { mutableStateOf(provider.pText("base_url")) }
    var protocol by remember(provider) { mutableStateOf(provider.pText("api_protocol", "openai_compatible")) }
    var apiKey by remember(provider) { mutableStateOf(if (new) provider.pText("api_key") else "") }
    var enabled by remember(provider) { mutableStateOf(provider.pBool("enabled", true)) }
    var isDefault by remember(provider) { mutableStateOf(provider.pBool("is_default", first)) }
    var timeout by remember(provider) { mutableStateOf(provider.pText("request_timeout_seconds", "600")) }
    var headers by remember(connection) { mutableStateOf(connection.pObject("headers").providerPairs()) }
    var modelUrls by remember(connection) { mutableStateOf(connection.pObject("model_urls").providerPairs()) }
    var records by remember(provider) { mutableStateOf(provider.pRecords()) }
    val options = connection.pObject("model_options")
    var removed by remember(provider) { mutableStateOf(emptySet<String>()) }
    var removing by remember { mutableStateOf("") }
    var selected by remember(provider) { mutableStateOf(records.filter { it.pBool("enabled") }.map { it.pText("model_id") }) }
    var model by remember(provider) { mutableStateOf(provider.pText("model")) }
    var catalog by remember(url, protocol, headers, apiKey) { mutableStateOf<List<String>?>(null) }
    var catalogFilter by remember { mutableStateOf("") }
    var balanceDraft by remember(url) { mutableStateOf<JsonObject?>(null) }
    var reasoning by remember(url, protocol, model, apiKey) { mutableStateOf<JsonObject?>(null) }
    var dirty by remember(provider) { mutableStateOf(new && provider.has("api_key")) }
    SettingsDirtyGuard(dirty || balanceDraft != null)
    var confirm by remember { mutableStateOf("") }
    var testOpen by remember { mutableStateOf(false) }
    val action = providerAction()
    var shareCode by remember { mutableStateOf("") }
    val modelNames = selected.associateWith { upstream ->
        options.pObject(upstream).pText("name", records.find { it.pText("model_id") == upstream }?.pText("display_name") ?: upstream)
    }

    fun runtime(): JsonObject {
        providerRequire(url.isNotBlank()) { "请填写 API 地址" }
        providerRequire(apiKey.isNotBlank() || provider.pBool("has_api_key")) { "请填写 API 密钥" }
        val seconds = timeout.toIntOrNull()
        providerRequire(seconds != null && seconds in 5..600) { "总等待时间应在 5 至 600 秒之间" }
        return JsonObject().apply {
            addProperty("base_url", url.trim()); addProperty("api_protocol", protocol); addProperty("request_timeout_seconds", seconds)
            if (apiKey.isNotBlank()) addProperty("api_key", apiKey.trim())
            add("connection_settings", connection.deepCopy().apply {
                add("headers", headers.providerObject("headers")); add("model_urls", modelUrls.providerObject("urls"))
            })
        }
    }
    fun discover() = action.run {
        if (!new && !dirty && balanceDraft == null) {
            val result = api.post("$path/models/discover", JsonObject().apply { addProperty("force_refresh", true) }).asJsonObject
            records = result.pRecords()
            selected = records.filter { it.pBool("enabled") }.map { it.pText("model_id") }
            catalog = records.filter { it.pText("discovery_status") == "fresh" }.map { it.pText("model_id") }
        } else {
            val body = runtime().apply {
                if (!new) addProperty("provider_id", id)
                addProperty("force_refresh", true); addProperty("prefer_saved", true)
            }
            catalog = api.post("$AI_PROVIDER/models", body).asJsonObject.pStrings("models")
        }
        if (catalog.isNullOrEmpty()) action.message = "没有找到模型"
    }
    fun save() = action.run {
        if (!new && !dirty && balanceDraft != null) {
            api.put("$path/balance-settings", requireNotNull(balanceDraft))
        } else {
            providerRequire(name.isNotBlank()) { "请填写提供方名称" }
            providerRequire(model.isNotBlank()) { "请先添加默认模型" }
            val body = runtime().apply {
                addProperty("display_name", name.trim()); addProperty("model", model.trim())
                addProperty("enabled", enabled); addProperty("is_default", isDefault)
                add("model_ids", (selected + model.trim()).distinct().pArray())
                reasoning?.let { add("reasoning_settings", it) }; balanceDraft?.let { add("balance_settings", it) }
            }
            if (new) api.post(PROVIDERS, body) else {
                // PATCH only the fields this form changed. Model editors and background
                // balance updates can write to the same provider while the form is open.
                for (field in listOf("display_name", "model", "base_url", "api_protocol", "request_timeout_seconds", "enabled", "is_default"))
                    if (body[field]?.asString == provider[field]?.asString) body.remove(field)
                if (body.pStrings("model_ids").toSet() == records.filter { it.pBool("enabled") }.map { it.pText("model_id") }.toSet())
                    body.remove("model_ids")
                val edited = body.pObject("connection_settings")
                val fields = listOf("headers", "model_urls").filter { edited.pObject(it) != connection.pObject(it) }
                if (fields.isEmpty() && removed.isEmpty()) body.remove("connection_settings")
                else {
                    val latest = api.get("$path/connection").asJsonObject
                    fields.forEach { field ->
                        providerRequire(latest.pObject(field) == connection.pObject(field)) { "连接配置已变化，请重新打开" }
                        latest.add(field, edited.pObject(field))
                    }
                    val nextOptions = latest.pObject("model_options")
                    removed.forEach { name ->
                        providerRequire(nextOptions[name] == options[name]) { "模型配置已变化，请重新打开" }
                        nextOptions.remove(name)
                    }
                    if (removed.isNotEmpty()) latest.add("model_options", nextOptions)
                    body.add("connection_settings", latest)
                }
                api.patch(path, body)
            }
        }
        dirty = false
        balanceDraft = null
        refresh()
    }
    fun editModel(upstream: String = "") {
        if (dirty || balanceDraft != null) {
            action.message = "请先保存提供方配置，再编辑模型"; return
        }
        open("provider/${Uri.encode(id)}/model" + if (upstream.isEmpty()) "" else "/${Uri.encode(upstream)}")
    }
    ProviderTabs(providerTabs, tab) { tab = it }
    when (tab) {
        "配置" -> {
            ProviderField("名称", name, { name = it.take(80); dirty = true })
            ProviderPick("接口协议", protocol, providerProtocols) { protocol = it; dirty = true }
            ProviderField("API 地址", url, { url = it; dirty = true }, hint = "https://…")
            ProviderField("API 密钥", apiKey, { apiKey = it; dirty = true }, secret = true,
                hint = if (provider.pBool("has_api_key")) "已保存 ${provider.pText("api_key_masked")}" else "输入密钥")
            ProviderSwitch("启用提供方", enabled) { enabled = it; dirty = true }
            ProviderSwitch("默认提供方", isDefault) { isDefault = it; dirty = true }
            if (new) ProviderField("默认模型 ID", model, { model = it.take(120); dirty = true })
            else ProviderPick("默认模型", model, modelNames) { model = it; dirty = true }
            ProviderBalancePanel(api, id, url, url.trim() == provider.pText("base_url") && apiKey.isBlank(),
                balanceDraft) { balanceDraft = it }
        }
        "模型" -> {
            records.filterNot { it.pText("model_id") in removed }.forEach { record ->
                val upstream = record.pText("model_id")
                Row(Modifier.fillMaxWidth().clickable(enabled = !new) { editModel(upstream) }.padding(vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    StudyBrand(upstream, false, displayName = record.pText("display_name"),
                        providerName = name, baseUrl = url, apiProtocol = protocol)
                    Column(Modifier.padding(start = 8.dp).weight(1f)) {
                        Text(record.pText("display_name", upstream))
                        Text(if (upstream in selected) "已启用" else "已停用", style = MaterialTheme.typography.bodySmall)
                    }
                    if (!new && upstream in selected) IconButton({ removing = upstream }) {
                        Icon(Icons.Default.DeleteOutline, "删除 " + record.pText("display_name", upstream))
                    }
                    if (!new) Icon(Icons.Default.ChevronRight, "编辑模型")
                }
            }
            if (new) ProviderField("默认模型 ID", model, { model = it.take(120); dirty = true })
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton({ discover() }, enabled = !action.busy) { Text("获取模型列表") }
                if (!new) OutlinedButton({ editModel() }, enabled = !action.busy) { Text("手动添加模型") }
            }
            catalog?.let { ids ->
                ProviderField("筛选模型", catalogFilter, { catalogFilter = it })
                ids.filter { it.contains(catalogFilter.trim(), true) }.forEach { upstream ->
                    ProviderSwitch(upstream, upstream in selected || model == upstream) { choose ->
                        val next = if (choose) (selected + upstream).distinct() else selected - upstream
                        if (!choose && model == upstream && next.isEmpty()) action.message = "需保留一个默认模型"
                        else {
                            selected = next
                            if (choose) removed = removed - upstream
                            if (model.isBlank() || model !in selected) model = selected.firstOrNull().orEmpty()
                            dirty = true
                        }
                    }
                }
            }
        }
        else -> {
            ProviderPairs("自定义请求头", "headers", headers) { headers = it; dirty = true }
            ProviderPairs("模型地址覆盖", "urls", modelUrls) { modelUrls = it; dirty = true }
            ProviderField("总等待时间（秒）", timeout, { timeout = it; dirty = true }, number = true)
            if (model.isNotBlank() && url.isNotBlank()) ProviderReasoning(api, provider, model, url, protocol, apiKey, reasoning) {
                reasoning = it; dirty = true
            }
        }
    }
    ProviderFeedback(action)
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton({ testOpen = true }, enabled = !action.busy) { Text("连接测试") }
        Button({ save() }, enabled = !action.busy && (new || dirty || balanceDraft != null)) { Text("保存") }
    }
    if (!new) Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        TextButton({ confirm = "share" }, enabled = !action.busy) { Icon(Icons.Default.Share, null); Text("分享") }
        TextButton({ confirm = "delete" }, enabled = !action.busy && !provider.pBool("is_default")) { Icon(Icons.Default.DeleteOutline, null); Text("删除提供方") }
    }
    if (removing.isNotEmpty()) AlertDialog(onDismissRequest = { removing = "" },
        title = { Text("删除模型？") }, text = { Text(modelNames[removing] ?: removing) },
        dismissButton = { TextButton({ removing = "" }) { Text("取消") } },
        confirmButton = { TextButton({
            val remaining = selected - removing
            if (remaining.isEmpty()) action.message = "请先添加其他模型"
            else {
                removed = removed + removing
                selected = remaining
                if (model == removing) model = remaining.first()
                dirty = true
            }
            removing = ""
        }) { Text("删除") } })
    if (testOpen) ProviderTest(api, id, model, modelNames, ::runtime) { testOpen = false }
    if (shareCode.isNotEmpty()) ProviderSharePanel(shareCode) { shareCode = "" }
    if (confirm.isNotEmpty()) {
        val share = confirm == "share"
        AlertDialog(onDismissRequest = { confirm = "" }, title = { Text(if (share) "分享提供方配置？" else "删除提供方？") },
            text = { Text(if (share) "分享码包含已保存的 API 密钥和请求头。只分享给信任的人。" else "将删除「${provider.pText("display_name")}」的连接和模型配置。") },
            dismissButton = { TextButton({ confirm = "" }) { Text("取消") } },
            confirmButton = { TextButton({
                confirm = ""
                action.run {
                    if (share) {
                        shareCode = providerShareCode(api.post("$path/share").asJsonObject)
                    } else { api.delete(path); back() }
                }
            }) { Text(if (share) "分享" else "删除") } })
    }
}

private fun providerShareCode(result: JsonObject): String {
    val profile = result.pObject("provider")
    val connection = result.pObject("connection")
    val protocol = profile.pText("api_protocol")
    val data = JsonObject().apply {
        addProperty("type", when (protocol) { "google" -> "google"; "anthropic" -> "claude"; else -> "openai" })
        addProperty("id", profile.pText("id")); addProperty("name", profile.pText("display_name"))
        addProperty("baseUrl", profile.pText("base_url")); addProperty("apiKey", result.pText("api_key"))
        addProperty("useResponseApi", protocol == "openai_responses"); addProperty("enabled", profile.pBool("enabled"))
        add("models", JsonArray())
        add("customHeaders", JsonArray().apply {
            connection.pObject("headers").entrySet().forEach { (name, value) ->
                add(JsonObject().apply { addProperty("name", name); add("value", value) })
            }
        })
        add("nautilus", JsonObject().apply {
            addProperty("model", profile.pText("model"))
            add("models", profile.pRecords().filter { it.pBool("enabled") }.map { it.pText("model_id") }
                .ifEmpty { listOf(profile.pText("model")) }.pArray())
            add("timeout", profile.get("request_timeout_seconds")); add("modelUrls", connection.pObject("model_urls"))
        })
    }
    return "ai-provider:v1:" + Base64.encodeToString(data.toString().toByteArray(Charsets.UTF_8), Base64.NO_WRAP)
}
