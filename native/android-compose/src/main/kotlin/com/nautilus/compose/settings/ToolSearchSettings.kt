package com.nautilus.compose.settings

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.room.fields
import com.nautilus.compose.room.obj
import com.nautilus.compose.room.rows
import com.nautilus.compose.room.strings
import com.nautilus.compose.room.stringOrNull
import java.net.URI
import java.util.UUID
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope

private const val SearchSettingsPath = "/api/search/settings"
private const val ServiceListPage = "search/services"
private val searchLimits = linkedMapOf("result_size" to "结果数", "timeout_seconds" to "超时秒数",
    "max_requests" to "每轮外部检索次数", "knowledge_max_requests" to "每轮知识库读取次数")
private data class SearchData(val catalog: List<JsonObject>, val settings: JsonObject, val selection: JsonObject, val nativeAllowed: Boolean)
private fun nativeSearchEnabled(p: JsonObject?): Boolean {
    if (p == null) return false
    val protocol = p.toolText("api_protocol")
    val base = runCatching { URI(p.toolText("base_url")) }.getOrNull()
    if (base?.scheme == "https" && base.host.equals("api.deepseek.com", true) && base.port in listOf(-1,443)) {
        val model = p.obj("default_model")?.stringOrNull("model_id") ?: p.toolText("model")
        return model == "deepseek-flash" || (model == "deepseek-v4-pro" && protocol == "openai_responses")
    }
    return protocol in setOf("google", "anthropic", "openai_responses")
}

@Composable internal fun SearchToolScreen(page: String, api: SettingsApi, open: (String) -> Unit, back: () -> Unit) {
    val request = rememberToolRequest(api) { coroutineScope {
        val catalog = async { api.get("/api/search/catalog").asJsonArray.map { it.asJsonObject } }
        val settings = async { api.get(SearchSettingsPath).asJsonObject }
        val prefs = async { api.get(PreferencesPath).asJsonObject.obj("search") ?: fields("mode" to "off") }
        val allowed = async { nativeSearchEnabled(api.get("/api/ai/provider").asJsonObject.obj("provider")) }
        SearchData(catalog.await(), settings.await(), prefs.await(), allowed.await())
    } }
    request.value?.let { source ->
        var saved by remember { mutableStateOf(source.settings) }
        var draft by remember { mutableStateOf(saved) }
        var savedSelection by remember { mutableStateOf(source.selection) }
        var selection by remember { mutableStateOf(savedSelection) }
        val services = draft.rows("services")
        val catalog = source.catalog
        val id = page.removePrefix("$ServiceListPage/")
        fun setServices(rows: List<JsonObject>) { draft = draft.edited { add("services", rows.toolArray()) } }
        fun saveServices() {
            request.run("搜索设置未能保存，请检查配置或重新读取。") {
                require(services.all { it.toolText("name").isNotBlank() })
                val result = api.put(SearchSettingsPath, draft).asJsonObject
                draft = result
                saved = result
                request.message = "搜索设置已保存。"
            }
        }
        if (page == "search") {
            LaunchedEffect(Unit) { draft = saved }
            val mode = selection.toolText("mode")
            val dirty = selection != savedSelection
            SettingsDirtyGuard(dirty)
            var lastExternal by remember { mutableStateOf(selection.takeIf { mode == "external" }) }
            val selectedId = selection.stringOrNull("service_id") ?: saved.stringOrNull("selected_service_id")
            ToolCard {
                ToolSelect("默认模式", mode, listOf(ToolOption("off", "关闭"), ToolOption("native", "模型内置", source.nativeAllowed),
                    ToolOption("external", "外部服务")), !request.busy) { next ->
                    if (mode == "external") lastExternal = selection
                    selection = if (next == "external") lastExternal ?: fields("mode" to next).apply {
                        saved.stringOrNull("selected_service_id")?.let { addProperty("service_id", it) }
                    } else fields("mode" to next)
                }
                if (mode == "native" && !source.nativeAllowed) ToolHint("当前模型不支持内置搜索，请选择其他联网方式或关闭。")
                if (mode == "external") {
                    val configuredServices = saved.rows("services")
                    val current = configuredServices.find { it.toolText("id") == selectedId }
                    if (configuredServices.isEmpty()) ToolHint("还没有配置搜索服务。请打开搜索设置添加。")
                    else ToolSelect("搜索服务", selectedId.orEmpty(), configuredServices.map {
                        ToolOption(it.toolText("id"), it.toolText("name"))
                    }, !request.busy) { service ->
                        if (service != selection.stringOrNull("service_id")) selection = fields("mode" to mode, "service_id" to service)
                    }
                    if (current == null && selection.has("service_id")) ToolHint("所选服务已不存在，请重新选择。")
                    val schema = catalog.find { it.stringOrNull("kind") == current?.stringOrNull("kind") }?.obj("search_parameters")
                    if (current != null && hasSearchParameters(schema)) ToolDisclosure("高级参数") {
                        SearchParameters(schema, selection.obj("parameters") ?: JsonObject(), !request.busy) { params ->
                            selection = selection.edited { addProperty("service_id", selectedId); add("parameters", params) }
                        }
                    }
                }
                OutlinedButton({ open(ServiceListPage) }, enabled = !request.busy) { Text("管理搜索服务与高级设置") }
            }
            if (dirty) Button({
                request.run("搜索模式未能保存，请检查所选服务。") {
                    val latest = api.get(PreferencesPath).asJsonObject.edited { remove("default_prompts"); add("search", selection) }
                    selection = api.put(PreferencesPath, latest).asJsonObject.getAsJsonObject("search")
                    savedSelection = selection
                    request.message = "已保存修改。"
                }
            }, enabled = !request.busy) { Text("保存修改") }
        } else {
            val dirty = draft != saved
            SettingsDirtyGuard(dirty && page == ServiceListPage)
            when {
                page == ServiceListPage -> {
                    var ordering by remember { mutableStateOf(false) }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("搜索服务", Modifier.weight(1f))
                        TextButton({ ordering = !ordering }, enabled = services.size > 1 && !request.busy) {
                            Text(if (ordering) "完成排序" else "排序")
                        }
                        IconButton({ open("$ServiceListPage/add") }, enabled = !request.busy) { Icon(Icons.Default.Add, "添加搜索服务") }
                    }
                    services.forEachIndexed { index, service ->
                        val name = service.toolText("name")
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(name, Modifier.weight(1f).clickable(!request.busy) { open("$ServiceListPage/${service.toolText("id")}") }.padding(vertical = 12.dp))
                            if (service.toolText("id") == draft.stringOrNull("selected_service_id")) ToolHint("默认")
                            if (ordering) for (offset in listOf(-1,1)) {
                                IconButton({
                                    val list = services.toMutableList(); list.add(index + offset, list.removeAt(index)); setServices(list)
                                }, enabled = index + offset in services.indices && !request.busy) {
                                    Icon(if (offset < 0) Icons.Default.ArrowUpward else Icons.Default.ArrowDownward, (if (offset < 0) "上移" else "下移") + name)
                                }
                            } else IconButton({ open("$ServiceListPage/${service.toolText("id")}") }, enabled = !request.busy) { Icon(Icons.Default.ChevronRight, "编辑" + name) }
                        }
                    }
                    if (services.isEmpty()) TextButton({ open("$ServiceListPage/add") }) { Text("添加服务") }
                    ToolDisclosure("通用设置") {
                        searchLimits.forEach { (key, label) ->
                            OutlinedTextField(draft.toolText(key), { text ->
                                if (text.isEmpty() || text.toIntOrNull() != null) draft = draft.edited { addProperty(key, text.toIntOrNull()) }
                            }, Modifier.fillMaxWidth(), enabled = !request.busy, singleLine = true, label = { Text(label) })
                        }
                    }
                }
                id == "add" -> {
                    var kind by remember { mutableStateOf(catalog.firstOrNull()?.toolText("kind").orEmpty()) }
                    catalog.forEach { item ->
                        Row(Modifier.fillMaxWidth().clickable(!request.busy) { kind = item.toolText("kind") }.padding(vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically) {
                            RadioButton(kind == item.toolText("kind"), null)
                            Text(item.toolText("label"), Modifier.padding(start = 8.dp))
                        }
                    }
                    Button({
                        val def = catalog.first { it.toolText("kind") == kind }
                        val newId = UUID.randomUUID().toString()
                        val row = fields("id" to newId, "kind" to kind, "name" to def.toolText("label")).apply {
                            add("options", JsonObject().apply {
                                def.rows("fields").filter { it.toolText("type") != "secret" }.forEach { f ->
                                    add(f.toolText("key"), f["default"] ?: if (f.toolText("type") == "boolean") JsonPrimitive(false) else JsonPrimitive(""))
                                }
                            })
                        }
                        setServices(listOf(row) + services); back(); open("$ServiceListPage/$newId")
                    }, enabled = kind.isNotBlank() && !request.busy) { Text("添加") }
                }
                else -> {
                    val service = services.firstOrNull { it.toolText("id") == id }
                    if (service == null) ToolHint("所选服务已不存在。")
                    else key(id) {
                        val def = catalog.firstOrNull { it.toolText("kind") == service.toolText("kind") }
                        SearchServiceEditor(api, request, service, def, draft.stringOrNull("selected_service_id") == id,
                            update = { changed -> setServices(services.map { if (it.toolText("id") == id) changed else it }) },
                            setDefault = { enabled -> draft = draft.edited { addProperty("selected_service_id", id.takeIf { enabled }) } },
                            remove = {
                                if (draft.stringOrNull("selected_service_id") == id) draft = draft.edited { add("selected_service_id", JsonNull.INSTANCE) }
                                setServices(services.filter { it.toolText("id") != id }); back()
                            })
                    }
                }
            }
            if (id != "add") {
                ToolHint(if (dirty) "有未保存的修改" else "设置已保存")
                Button(::saveServices, enabled = !request.busy && dirty) { Text("保存设置") }
            }
        }
    }
    ToolStatus(request)
}

@Composable private fun SearchServiceEditor(api: SettingsApi, request: ToolRequest<*>, row: JsonObject, def: JsonObject?, default: Boolean,
                                          update: (JsonObject) -> Unit, setDefault: (Boolean) -> Unit, remove: () -> Unit) {
    var confirm by remember { mutableStateOf(false) }
    val enabled = !request.busy
    val browser = LocalUriHandler.current
    val homepage = def?.stringOrNull("homepage")?.takeIf { it.startsWith("https://") }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(def?.toolText("label").orEmpty(), Modifier.weight(1f))
        if (homepage != null) IconButton({ runCatching { browser.openUri(homepage) } }) { Icon(Icons.Default.OpenInNew, "服务官网与密钥入口") }
        IconButton({ confirm = true }, enabled = enabled) { Icon(Icons.Default.DeleteOutline, "移除搜索服务") }
    }
    if (confirm) AlertDialog(onDismissRequest = { confirm = false }, title = { Text("移除搜索服务“${row.toolText("name")}”？") },
        text = { Text("保存设置后生效。") }, dismissButton = { TextButton({ confirm = false }) { Text("取消") } },
        confirmButton = { TextButton({ confirm = false; remove() }) { Text("移除") } })
    ToolSection("服务配置")
    OutlinedTextField(row.toolText("name"), { if (it.length <= 80) update(row.edited { addProperty("name", it) }) }, Modifier.fillMaxWidth(),
        enabled = enabled, singleLine = true, label = { Text("显示名称") })
    ToolToggle("默认外部服务", default, enabled, setDefault)
    def?.rows("fields")?.forEach { f ->
        val field = f.toolText("key")
        val label = f.toolText("label")
        val opts = row.obj("options") ?: JsonObject()
        val secrets = row.obj("secret_updates") ?: JsonObject()
        fun option(value: JsonElement) = update(row.edited { add("options", opts.edited { add(field, value) }) })
        fun secret(value: String?) = update(row.edited { add("secret_updates", secrets.edited { addProperty(field, value) }) })
        if (row.toolText("kind") == "bing" && field == "language") ToolHint("跟随界面语言 · 中文")
        else when (f.toolText("type")) {
            "secret" -> {
                val exists = row.obj("has_secrets")?.toolFlag(field) == true
                val hint = if (exists) "已保存 ${row.obj("masked_secrets")?.toolText(field).orEmpty()}，留空保留" else "输入密钥"
                ToolSecret(label, secrets.toolText(field), enabled, hint, ::secret)
                if (secrets[field]?.isJsonNull == true) ToolHint("保存后删除密钥。")
                else if (exists || secrets.toolText(field).isNotEmpty()) TextButton({ secret(null) }, enabled = enabled) { Text("清除已保存密钥") }
            }
            "boolean" -> ToolToggle(label, opts.toolFlag(field), enabled) { option(JsonPrimitive(it)) }
            "select" -> ToolSelect(label, opts.toolText(field), f.rows("options").map { ToolOption(it.toolText("value"), it.toolText("label")) }, enabled) { option(JsonPrimitive(it)) }
            else -> {
                val multiline = f.toolText("type") == "textarea"
                OutlinedTextField(opts.toolText(field), { value ->
                    if (f.toolText("type") == "number") {
                        if (value.isBlank()) option(JsonNull.INSTANCE) else value.toIntOrNull()?.let { option(JsonPrimitive(it)) }
                    } else option(JsonPrimitive(value))
                }, Modifier.fillMaxWidth(), enabled = enabled, singleLine = !multiline, minLines = if (multiline) 3 else 1,
                    maxLines = if (multiline) 9 else 1, label = { Text(label) })
            }
        }
        f.stringOrNull("description")?.takeIf { it.isNotBlank() }?.let { ToolHint(it) }
    }
    ToolDisclosure("连接测试") { SearchServiceTest(api, request, row, def) }
}

private fun hasSearchParameters(schema: JsonObject?) =
    schema?.obj("properties")?.keySet()?.any { it !in setOf("query","url","urls") } == true

@Composable private fun SearchParameters(schema: JsonObject?, value: JsonObject, enabled: Boolean, changed: (JsonObject) -> Unit) {
    if (!hasSearchParameters(schema)) ToolHint("此服务没有额外搜索参数。")
    schema?.obj("properties")?.entrySet()?.forEach { (name, element) ->
        if (name in setOf("query","url","urls")) return@forEach
        val definition = element.asJsonObject
        val type = definition.stringOrNull("type") ?: definition.strings("type").find { it != "null" }
        val raw = value[name] ?: definition["default"]
        val label = definition.stringOrNull("title") ?: name
        fun set(next: JsonElement?) = changed(value.edited { if (next == null) remove(name) else add(name, next) })
        val choices = definition["enum"]?.takeIf { it.isJsonArray }?.asJsonArray?.toList()
        if (choices != null || type == "boolean") {
            val choicesById = choices?.associateBy { it.asString } ?: mapOf("true" to JsonPrimitive(true), "false" to JsonPrimitive(false))
            ToolSelect(label, raw?.takeIf { it.isJsonPrimitive }?.asString.orEmpty(),
                listOf(ToolOption("", "使用默认值")) + choicesById.keys.map {
                    ToolOption(it, if (type == "boolean") if (it == "true") "是" else "否" else it)
                }, enabled) { set(choicesById[it]) }
        } else {
            val current = if (type == "array") raw?.takeIf { it.isJsonArray }?.asJsonArray?.joinToString("\n") { it.asString }.orEmpty()
                else raw?.takeIf { it.isJsonPrimitive }?.asString.orEmpty()
            var text by remember(name, value.has(name)) { mutableStateOf(current) }
            OutlinedTextField(text, { input ->
                text = input
                if (input.isBlank()) set(null)
                else when (type) {
                    "array" -> set(JsonArray().apply { input.split('\n', ',').map(String::trim).filter(String::isNotEmpty).forEach { add(it) } })
                    "integer" -> set(input.toIntOrNull()?.let(::JsonPrimitive) ?: JsonPrimitive(input))
                    "number" -> set(input.toDoubleOrNull()?.takeIf { it.isFinite() }?.let(::JsonPrimitive) ?: JsonPrimitive(input))
                    else -> set(JsonPrimitive(input))
                }
            }, Modifier.fillMaxWidth(), enabled = enabled, label = { Text(label) }, singleLine = type != "array")
        }
        definition.stringOrNull("description")?.takeIf { it.isNotBlank() }?.let { ToolHint(it) }
    }
}

@Composable private fun SearchServiceTest(api: SettingsApi, request: ToolRequest<*>, service: JsonObject, def: JsonObject?) {
    var query by remember { mutableStateOf("") }
    var url by remember { mutableStateOf("") }
    var searchParams by remember { mutableStateOf(JsonObject()) }
    var scrapeParams by remember { mutableStateOf(JsonObject()) }
    var result by remember { mutableStateOf<JsonObject?>(null) }
    val enabled = !request.busy
    fun test(scrape: Boolean) {
        result = null
        request.run("连接测试失败，请重试。") {
            val payload = JsonObject().apply {
                add("service", service); add("parameters", if (scrape) scrapeParams else searchParams)
                if (scrape) add("urls", JsonArray().apply {
                    url.lineSequence().map(String::trim).filter(String::isNotEmpty).forEach { add(it) }
                }) else { addProperty("query", query.trim()); addProperty("ui_locale", "zh-CN") }
            }
            result = api.post(if (scrape) "/api/search/scrape" else "/api/search/test", payload).asJsonObject
        }
    }
    ToolHint("测试会向服务发送查询或网址，可能产生费用。")
    OutlinedTextField(query, { query = it }, Modifier.fillMaxWidth(), enabled = enabled, singleLine = true, label = { Text("搜索测试查询") })
    ToolDisclosure("搜索高级参数") { SearchParameters(def?.obj("search_parameters"), searchParams, enabled) { searchParams = it } }
    OutlinedButton({ test(false) }, enabled = enabled && query.isNotBlank()) { Text("测试搜索") }
    if (def?.toolFlag("supports_scrape") == true) {
        OutlinedTextField(url, { url = it }, Modifier.fillMaxWidth(), enabled = enabled, singleLine = service.toolText("kind") != "custom_js",
            maxLines = if (service.toolText("kind") == "custom_js") 5 else 1, label = { Text("抓取网页") })
        ToolDisclosure("网页读取参数") { SearchParameters(def.obj("scrape_parameters"), scrapeParams, enabled) { scrapeParams = it } }
        val urls = url.lines().map(String::trim).filter(String::isNotBlank)
        OutlinedButton({ test(true) }, enabled = enabled && urls.size in 1..5 && urls.all { it.startsWith("https://") || it.startsWith("http://") }) { Text("测试抓取") }
    }
    result?.let { response ->
        if (!response.toolFlag("ok")) Text(response.stringOrNull("message") ?: "测试失败。", color = MaterialTheme.colorScheme.error)
        else ToolCard {
            Text("测试完成")
            val data = response.obj("result") ?: return@ToolCard
            val browser = LocalUriHandler.current
            fun openLink(link: String) {
                if (link.startsWith("https://") || link.startsWith("http://")) runCatching { browser.openUri(link) }
            }
            for (key in listOf("answer","content")) data.stringOrNull(key)?.let { Text(it) }
            for (item in data.rows("items") + data.rows("urls")) {
                val link = item.toolText("url")
                Text(item.stringOrNull("title") ?: link, Modifier.clickable(link.isNotBlank()) { openLink(link) })
                (item.stringOrNull("text") ?: item.stringOrNull("content"))?.let { ToolHint(it) }
            }
            data["images"]?.takeIf { it.isJsonArray }?.asJsonArray?.forEach { image ->
                val link = if (image.isJsonPrimitive) image.asString else image.asJsonObject.toolText("url")
                if (link.isNotBlank()) TextButton({ openLink(link) }) { Text(if (image.isJsonObject) image.asJsonObject.stringOrNull("title") ?: "查看图片" else "查看图片") }
            }
        }
    }
}
