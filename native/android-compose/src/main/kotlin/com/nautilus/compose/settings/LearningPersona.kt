package com.nautilus.compose.settings

import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import com.google.gson.*
import com.nautilus.compose.ports.*
import java.io.ByteArrayOutputStream
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private val styleLabels = mapOf("neutral" to "平和", "warm" to "温和支持", "direct" to "直接明确", "plain" to "自然简洁", "lively" to "生动有趣",
    "formal" to "严谨正式", "concise" to "简短", "balanced" to "适中", "detailed" to "充分说明", "gentle" to "温和提醒")
@Composable
private fun PersonaSummary(version: JsonObject) {
    val style = version.lObject("style")
    style.lString("character_name").takeIf { it.isNotBlank() }?.let { Text("角色自称  $it") }
    style.lString("identity").takeIf { it.isNotBlank() }?.let { Text(it) }
    Text("称呼用户  " + style.lString("address").ifBlank { "不特别称呼" } + " · 语气  " + styleLabels[style.lString("tone")].orEmpty())
    Text(listOf("phrasing" to "措辞", "detail" to "详略", "reminders" to "提醒").mapNotNull { (key, label) ->
        styleLabels[style.lString(key)]?.let { "$label  $it" }
    }.joinToString(" · "))
    style.lList("traits").forEach { Text("· ${it.asString}") }
    val scenarios = style.lList("scenario_rules")
    if (scenarios.isNotEmpty()) { Text("不同场景"); scenarios.forEach { Text("· ${it.asString}") } }
}
private suspend fun readPersona(file: PickedFile): JsonElement = withContext(Dispatchers.IO) {
    val bytes = file.openStream().use { input ->
        val buffer = ByteArray(8192)
        val result = ByteArrayOutputStream()
        while (true) {
            val size = input.read(buffer)
            if (size < 0) break
            require(size + result.size() <= 65536) { "人格文件不能超过 64 KB。" }
            result.write(buffer, 0, size)
        }
        result.toByteArray()
    }
    try { JsonParser.parseString(bytes.toString(Charsets.UTF_8)) }
    catch (_: JsonParseException) { throw IllegalArgumentException("请选择有效的人格文件。") }
}
@Composable
internal fun LearningPersona(api: SettingsApi, files: HostFilePort, export: HostExportPort) {
    val path = "/api/personas"
    val load = learningLoad(api) { api.get(path).asJsonObject }
    LearningStatus(load)
    val data = load.data ?: return
    val profiles = data.lObjects("profiles")
    val active = data.lString("active_id")
    var selected by remember { mutableStateOf("") }
    var editing by remember { mutableStateOf(false) }
    var editingId by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var description by remember { mutableStateOf("") }
    var preview by remember { mutableStateOf<JsonObject?>(null) }
    val profile = profiles.firstOrNull { it.lString("id") == selected }
    val versions = profile?.lObjects("versions").orEmpty()
    val latest = versions.lastOrNull()
    val before = if (editingId.isBlank()) null else latest
    SettingsDirtyGuard(editing && (preview != null || name != before?.lString("name").orEmpty() || description != before?.lString("description").orEmpty()))
    fun edit(id: String, source: JsonObject?) {
        editingId = id
        name = source?.lString("name").orEmpty()
        description = source?.lString("description").orEmpty()
        preview = null
        editing = true
        load.error = ""
        load.notice = ""
    }
    fun change(action: String, more: JsonObject = JsonObject()) = load.run {
        val body = revisionBody(data).apply {
            addProperty("action", action)
            more.entrySet().forEach { (key, value) -> add(key, value) }
        }
        val next = api.post("$path/changes", body).asJsonObject
        load.data = next
        if (action == "confirm") selected = next.lString("active_id")
        editing = false
        preview = null
        load.notice = if (action == "disable") "人格已停用。" else "人格已启用，作为全局默认。"
    }
    if (editing) LearningSection("01", "人格预览") {
        LearningInput("人格名称", name, !load.busy) { name = it.take(60); preview = null }
        LearningInput("人格描述", description, !load.busy, true) { description = it; preview = null }
        Row {
            TextButton({ load.run {
                preview = api.post("$path/previews", lPayload("name" to name, "description" to description, "request_key" to UUID.randomUUID().toString()).apply {
                    if (editingId.isNotBlank()) addProperty("profile_id", editingId)
                }).asJsonObject
            } }, enabled = !load.busy && name.isNotBlank() && description.isNotBlank()) { Text("生成人格预览") }
            TextButton({ editing = false; preview = null }, enabled = !load.busy) { Text("取消编辑") }
        }
        preview?.let { p ->
            val pack = p.lObject("package")
            Text(pack.lString("name"), style = MaterialTheme.typography.titleMedium)
            PersonaSummary(pack)
            p.lString("sample_reply").takeIf { it.isNotBlank() }?.let { Text("说话示例"); Text(it) }
            p.lList("issues").forEach { Text(it.asString, color = MaterialTheme.colorScheme.error) }
            Button({ change("confirm", lPayload("preview_id" to p.lString("preview_id"))) }, enabled = p.lBool("can_confirm") && !load.busy) { Text("确认并启用") }
        }
    } else {
        LearningSection("01", "默认人格") {
            val choices = mapOf("" to "未启用") + profiles.associate { p -> p.lString("id") to p.lObjects("versions").lastOrNull()?.lString("name").orEmpty() }
            LearningChoice("默认老师人格", active, choices, !load.busy) {
                if (it != active) { if (it.isEmpty()) change("disable") else change("activate", lPayload("profile_id" to it)) }
            }
            if (active.isNotBlank()) TextButton({ change("disable") }, enabled = !load.busy) { Text("停用") }
        }
        LearningSection("02", "已保存人格（${profiles.size}）") {
            Row {
                TextButton({ edit("", null) }, enabled = !load.busy) { Text("新建人格") }
                TextButton({ load.run {
                    files.select(FileKind.Document) { file ->
                        val content = readPersona(file)
                        val result = api.post("$path/previews", lPayload("request_key" to UUID.randomUUID().toString()).apply { add("package", content) }).asJsonObject
                        edit("", result.lObject("package"))
                        preview = result
                    }
                } }, enabled = !load.busy) { Text("导入") }
            }
            if (profiles.isEmpty()) Text("暂无已保存人格")
            profiles.forEach { item ->
                val id = item.lString("id")
                val version = item.lObjects("versions").lastOrNull()
                val style = version?.lObject("style")
                Row {
                    TextButton({ selected = if (selected == id) "" else id }, modifier = androidx.compose.ui.Modifier.weight(1f)) {
                        Column {
                            Text(version?.lString("name").orEmpty() + if (id == active) " · 默认" else "")
                            Text(listOfNotNull(styleLabels[style?.lString("tone")], styleLabels[style?.lString("detail")]).joinToString(" · "), style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Switch(checked = id == active, onCheckedChange = { if (it) change("activate", lPayload("profile_id" to id)) else change("disable") }, enabled = !load.busy)
                }
            }
        }
        if (latest != null && profile != null) {
            Text(latest.lString("name"), style = MaterialTheme.typography.titleMedium)
            TextButton({ edit(selected, latest) }, enabled = !load.busy) { Text("编辑") }
            LearningFold("人格详情与历史") {
                PersonaSummary(latest)
                LearningFold("原始描述") { Text(latest.lString("description")) }
                TextButton({ load.run {
                    val result = api.get("$path/${Uri.encode(selected)}/export").asJsonObject
                    val safeName = result.lString("name").map { if (it in "\\/:*?\"<>|" || it.isISOControl()) '_' else it }.joinToString("")
                    if (export.saveBytes("$safeName.persona.json", "application/json", result.toString().toByteArray())) load.notice = "人格文件已导出。"
                } }, enabled = !load.busy) { Text("导出当前人格") }
                versions.asReversed().forEach { item ->
                    LearningFold("第${item.lString("version")}版 · ${syncDate(item.lString("created_at"))}") {
                        Text(item.lString("name"))
                        PersonaSummary(item)
                        if (item["version"] != latest["version"])
                            TextButton({ change("restore", lPayload("profile_id" to selected).apply { add("version", item["version"]) }) }, enabled = !load.busy) { Text("恢复并启用此版") }
                    }
                }
            }
        }
    }
}
