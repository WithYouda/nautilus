package com.nautilus.compose.settings

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.google.gson.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch

internal fun Modifier.providerDescription(label: String) = semantics { contentDescription = label }

@Composable internal fun ProviderTest(api: SettingsApi, id: String, initial: String, models: Map<String, String>,
    runtime: () -> JsonObject, close: () -> Unit) {
    val action = providerAction()
    val modes = mapOf("plain" to "非流式响应", "stream" to "流式响应", "tools" to "工具调用")
    val results = remember { mutableStateMapOf<String, String>() }
    var model by remember { mutableStateOf(initial) }
    AlertDialog(onDismissRequest = close, title = { Text("连接测试") }, text = {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            ProviderPick("测试模型", model, models.ifEmpty { if (initial.isEmpty()) emptyMap() else mapOf(initial to initial) },
                enabled = !action.busy) { model = it; results.clear() }
            modes.forEach { (key, label) ->
                Text(label, style = MaterialTheme.typography.titleSmall)
                Text(results[key] ?: "—", style = MaterialTheme.typography.bodySmall)
            }
            ProviderFeedback(action)
        }
    }, dismissButton = { TextButton(close) { Text("关闭") } }, confirmButton = {
        Button({ action.run {
            val body = runtime().apply { addProperty("model", model); if (id.isNotEmpty()) addProperty("provider_id", id) }
            results.clear()
            coroutineScope {
                modes.keys.forEach { mode -> launch {
                    results[mode] = try {
                        val reply = api.post("$AI_PROVIDER/connection-probe/$mode", body).asJsonObject
                        if (reply.pBool("ok")) "成功" else "提供方未完成这项测试"
                    } catch (e: CancellationException) { throw e } catch (e: Exception) { providerError(e) }
                } }
            }
        } }, enabled = !action.busy && model.isNotBlank()) { Text("测试") }
    })
}

private fun defaultBalance(base: String) = JsonObject().apply {
    val host = Uri.parse(base).host
    val (url, path) = when (host) {
        "api.deepseek.com" -> "https://api.deepseek.com/user/balance" to "balance_infos[0].total_balance"
        "api.moonshot.cn", "api.moonshot.ai" -> "https://$host/v1/users/me/balance" to "data.available_balance"
        else -> "" to "data.balance"
    }
    addProperty("url", url); addProperty("path", path); addProperty("method", "GET")
    addProperty("header", "Authorization: Bearer {{apiKey}}"); addProperty("body", "")
    addProperty("after_reply", true); addProperty("interval_minutes", 0)
}

@Composable internal fun ProviderBalancePanel(api: SettingsApi, providerId: String, url: String, savedConnection: Boolean,
    draft: JsonObject?, change: (JsonObject) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    ProviderFold("账户余额", expanded) { expanded = !expanded }
    val context = LocalContext.current
    if (officialBilling(url)) {
        if (expanded) TextButton({ context.startActivity(Intent(Intent.ACTION_VIEW,
            Uri.parse("https://platform.openai.com/settings/organization/billing/overview"))) }) { Text("打开 OpenAI 官方账单 ↗") }
        return
    }
    val path = providerPath(providerId)
    ProviderRead(Triple(api, providerId, if (savedConnection) "saved" else url), {
        if (providerId.isEmpty() || !savedConnection) defaultBalance(url) else api.get("$path/balance-settings").asJsonObject
    }, neutralError = true) { saved ->
        var snapshot by remember(saved) { mutableStateOf(saved.get("last_balance")) }
        val settings = draft ?: saved
        val action = providerAction()
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.weight(1f)) { ProviderAmount(if (savedConnection) snapshot else null) }
            TextButton({ action.run {
                providerRequire(providerId.isNotEmpty() && savedConnection && draft == null) { "请先保存配置，再刷新余额" }
                providerRequire(settings.pText("url").isNotBlank()) { "请填写余额查询地址" }
                api.post("$path/balance")
                snapshot = api.get("$path/balance-last")
            } }, enabled = !action.busy) { Text("立即刷新") }
        }
        ProviderFeedback(action, neutralColor = true)
        if (expanded) {
            var headersShown by remember { mutableStateOf(false) }
            fun update(write: JsonObject.() -> Unit) {
                change(settings.deepCopy().apply { remove("last_balance"); write() })
            }
            ProviderPick("请求方法", settings.pText("method"), mapOf("GET" to "GET", "POST" to "POST")) { update { addProperty("method", it) } }
            ProviderField("查询地址", settings.pText("url"), { update { addProperty("url", it) } })
            ProviderField("余额字段", settings.pText("path"), { update { addProperty("path", it) } })
            ProviderFold("请求头", headersShown) { headersShown = !headersShown }
            if (headersShown) ProviderField("余额查询请求头", settings.pText("header"),
                { update { addProperty("header", it) } }, multiline = true, secret = true)
            if (settings.pText("method") == "POST") ProviderField("请求体", settings.pText("body"),
                { update { addProperty("body", it) } }, multiline = true)
            ProviderPick("使用期间定时更新", settings.pText("interval_minutes", "0"),
                mapOf("0" to "关闭", "15" to "15 分钟", "30" to "30 分钟", "60" to "1 小时", "360" to "6 小时", "1440" to "24 小时")) {
                update { addProperty("interval_minutes", it.toInt()) }
            }
            ProviderSwitch("每次回复完成后更新", settings.pBool("after_reply", true)) { update { addProperty("after_reply", it) } }
        }
    }
}

private val reasoningLevels = mapOf("minimal" to "极低", "low" to "低", "medium" to "中等", "high" to "高", "xhigh" to "极高", "max" to "最高")

@Composable internal fun ProviderReasoning(api: SettingsApi, provider: JsonObject, upstream: String, url: String,
    protocol: String, apiKey: String, draft: JsonObject?, onChange: (JsonObject) -> Unit) {
    val target = remember(provider, upstream, url, protocol, apiKey) {
        JsonObject().apply {
            if (provider.pText("id").isNotEmpty()) addProperty("provider_id", provider.pText("id"))
            addProperty("model", upstream); addProperty("base_url", url); addProperty("api_protocol", protocol)
            if (apiKey.isNotBlank()) addProperty("api_key", apiKey.trim())
        }
    }
    val profile = draft?.get("profile_id")
    ProviderRead(target to profile, {
        api.post("$AI_PROVIDER/reasoning-preview", target.deepCopy().apply {
            profile?.let { add("profile_id", it) }
        }).asJsonObject
    }) { preview ->
        val cap = preview.pObject("capability")
        val profiles = linkedMapOf("" to "根据模型信息识别", "unsupported" to "不提供思考控制")
        preview.pRecords("profiles").forEach { profiles[it.pText("id")] = it.pText("label") }
        val selectedProfile = draft?.pText("profile_id") ?: preview.pText("configured_profile_id")
        fun set(choice: JsonElement, profileId: String = selectedProfile) {
            onChange(JsonObject().apply {
                if (profileId.isEmpty()) add("profile_id", JsonNull.INSTANCE) else addProperty("profile_id", profileId)
                add("default_choice", choice)
            })
        }
        ProviderPick("思考规格", selectedProfile, profiles) { set(JsonNull.INSTANCE, it) }
        if (cap.pText("state") == "available") {
            val efforts = cap.pStrings("efforts")
            val budget = cap.get("budget")?.takeIf { it.isJsonObject }?.asJsonObject
            val choices = linkedMapOf("" to "沿用模型默认")
            if (cap.pBool("supports_off")) choices["off"] = "关闭"
            efforts.forEach { choices["effort:$it"] = reasoningLevels[it] ?: it }
            if (efforts.isEmpty() && cap.pBool("supports_on")) choices["on"] = if (budget?.pBool("dynamic") == true) "动态预算" else "开启"
            if (budget != null) choices["budget"] = "自定义预算"
            val effective = (draft?.get("default_choice") ?: preview.get("default_choice"))?.takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject()
            val mode = effective.pText("mode")
            val choice = if (mode == "effort") "effort:${effective.pText("effort")}" else mode
            ProviderPick("默认思考强度", choice, choices) {
                if (it.isEmpty()) set(JsonNull.INSTANCE) else set(JsonObject().apply {
                    addProperty("mode", it.substringBefore(":"))
                    if (it.startsWith("effort:")) addProperty("effort", it.substringAfter(':'))
                    if (it == "budget") addProperty("budget_tokens", budget?.pText("min")?.toIntOrNull() ?: 1)
                })
            }
            if (mode == "budget" && budget != null) {
                ProviderField("思考预算（Token）", effective.pText("budget_tokens"), { input ->
                    set(effective.deepCopy().apply { addProperty("budget_tokens", input.toIntOrNull()) })
                }, number = true)
                if (budget.pStrings("efforts").isNotEmpty()) ProviderPick("响应投入", effective.pText("effort"),
                    mapOf("" to "模型默认") + budget.pStrings("efforts").associateWith { reasoningLevels[it] ?: it }) {
                    set(effective.deepCopy().apply { if (it.isEmpty()) remove("effort") else addProperty("effort", it) })
                }
            }
            if (preview.pBool("default_required") && draft?.get("default_choice")?.isJsonObject != true)
                Text("请选择默认思考强度", style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable internal fun ProviderTeachingSupport(api: SettingsApi, provider: JsonObject, record: JsonObject) {
    var show by remember { mutableStateOf(false) }
    ProviderFold("教学状态支持", show) { show = !show }
    if (!show) return
    if (record.pText("id").isBlank() || !provider.pBool("enabled") || !record.pBool("enabled") ||
        !provider.pBool("has_api_key") || record.pText("discovery_status") == "unavailable") {
        Text("请先保存并启用这个模型。"); return
    }
    val path = "${providerModelPath(provider.pText("id"), record.pText("id"))}/teaching-support"
    ProviderRead(path, { api.get(path).asJsonObject }) { initial ->
        var support by remember(initial) { mutableStateOf(initial) }
        val labels = mapOf("supported" to "可记录", "unchecked" to "未检查", "unavailable" to "暂不可记录")
        Text("普通对话　${labels[support.pText("plain")] ?: "未检查"}")
        Text("外部搜索和知识库　${labels[support.pText("tools")] ?: "未检查"}")
        val action = providerAction()
        TextButton({ action.run {
            val result = api.post("$path/check").asJsonObject
            support = result.pObject("support")
            action.message = if (result.pObject("failures").size() == 0) "检查已完成" else "部分检查未完成，可稍后重试"
        } }, enabled = !action.busy) { Text("检查支持") }
        Text("发送两次简短检查，不使用对话内容。", style = MaterialTheme.typography.bodySmall)
        ProviderFeedback(action)
    }
}

@Composable internal fun ProviderHostedTools(api: SettingsApi, provider: JsonObject, connection: JsonObject, recordId: String) {
    if (recordId.isEmpty()) { Text("保存这个模型后即可配置它的内置工具。"); return }
    val path = "/api/ai/hosted-tools?provider_profile_id=${Uri.encode(provider.pText("id"))}&provider_model_id=${Uri.encode(recordId)}"
    ProviderRead(path, { api.get(path).asJsonObject }) { initial ->
        var prefs by remember(initial) { mutableStateOf(initial) }
        var manual by remember { mutableStateOf(false) }
        var custom by remember { mutableStateOf(prefs.pText("image_model")) }
        val action = providerAction()
        val available = prefs.pStrings("available")
        fun save(write: JsonObject.() -> Unit) = action.run {
            val body = JsonObject().apply {
                addProperty("image_generation", "image_generation" in available && prefs.pBool("image_generation"))
                addProperty("url_context", "url_context" in available && prefs.pBool("url_context"))
                addProperty("image_model", prefs.pText("image_model")); write()
            }
            prefs = api.put(path, body).asJsonObject
            custom = prefs.pText("image_model"); manual = false
        }
        if (available.isEmpty()) Text("当前连接没有可配置的提供方内置工具。")
        available.forEach { tool ->
            val image = tool == "image_generation"
            ProviderSwitch(if (image) "提供方内置生图" else "读取网页", prefs.pBool(tool), enabled = !action.busy) {
                save { addProperty(tool, it) }
            }
            if (image && prefs.pBool(tool)) {
                val options = connection.pObject("model_options")
                val imageModels = provider.pRecords().filter { item ->
                    val id = item.pText("model_id")
                    val opt = options.pObject(id)
                    opt.pText("type", providerModelType(id)) == "image" || "image" in opt.pStrings("outputs") ||
                        "image" in item.pObject("capabilities").pStrings("output_modalities")
                }.associate { it.pText("model_id") to it.pText("display_name", it.pText("model_id")) }
                val selected = prefs.pText("image_model")
                val unknown = selected.isNotBlank() && selected !in imageModels
                val customKey = "!custom"
                ProviderPick("工具型号", if (manual || unknown) customKey else selected,
                    mapOf("" to "使用提供方默认型号") + imageModels + (customKey to "手动输入自定义型号…"), !action.busy) { choice ->
                    if (choice == customKey) { manual = true; custom = if (unknown) selected else "" }
                    else save { addProperty("image_model", choice) }
                }
                if (manual || unknown) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ProviderField("自定义工具型号", custom, { custom = it.take(160) }, Modifier.weight(1f))
                    TextButton({ save { addProperty("image_model", custom.trim()) } },
                        enabled = !action.busy && custom.isNotBlank() && custom.trim() != selected) { Text("保存") }
                }
            }
        }
        ProviderFeedback(action)
    }
}
