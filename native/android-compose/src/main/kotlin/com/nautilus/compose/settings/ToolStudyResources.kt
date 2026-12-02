package com.nautilus.compose.settings

import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import com.google.gson.*
import com.nautilus.compose.hub.DissolveExitBox
import com.nautilus.compose.ports.HostAppControlPort
import com.nautilus.compose.room.fields
import com.nautilus.compose.room.obj
import com.nautilus.compose.room.rows
import com.nautilus.compose.room.stringOrNull
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private const val StudyToolsPath = "/api/study-tools"

@Composable internal fun StudyToolsSettings(api: SettingsApi, control: HostAppControlPort, deleteSpeed: Float) {
    val connections = rememberToolRequest(api) { toolModels(api) to api.get(ImageModelPath).asJsonObject }
    connections.value?.let { (models, image) ->
        ToolSection("应用生图工具")
        val value = image.toolText("provider_model_id")
        ToolSelect("图像模型", value, modelOptions("image", value, models.filter { it.enabled && it.imageRoute }), !connections.busy, true) {
            connections.run("图像模型未能保存，请重试。") { connections.value = models to api.put(ImageModelPath, mediaSelection(models, it)).asJsonObject }
        }
        ToolHint("对话模型需要画图时调用。未配置时会收到原因，随后继续回答。")
        ToolSection("提供方内置工具")
        val chats = models.filter { it.chat }
        var selected by remember { mutableStateOf(chats.find { it.isDefault }?.id ?: chats.firstOrNull()?.id.orEmpty()) }
        if (chats.isEmpty()) ToolHint("请先添加模型提供方。")
        else {
            ToolSelect("对话模型", selected, chats.map { ToolOption(it.id, it.label, model = it) }, searchable = true) { selected = it }
            chats.find { it.id == selected }?.let { model ->
                val connection = remember(model) { JsonObject().apply { add("model_options", model.modelOptions ?: JsonObject()) } }
                key(model.provider, model.id) { ProviderHostedTools(api, model.providerDocument, connection, model.id) }
            }
        }
    }
    ToolStatus(connections)
    val resources = rememberToolRequest(api) { api.get(StudyToolsPath).asJsonObject }
    ToolSection("学习")
    ToolNotes(listOf("获取时间" to "读取设备的日期、时间和时区。", "标准图表" to "根据数据绘制折线、柱状或散点图。",
        "向我提问" to "在当前回答中选择，或直接输入自己的回答。", "JavaScript" to "在隔离环境中计算并返回结果。"))
    ToolSection("我的内容")
    ToolDisclosure("记忆") {
        resources.value?.let { data ->
            if (data.rows("memories").isEmpty()) ToolHint("还没有保存的记忆。")
            data.rows("memories").forEach { memory ->
                val topic = memory.toolText("topic")
                key(topic) {
                    RemovableToolRow(resources, deleteSpeed, "memories", memory,
                        { api.post("$StudyToolsPath/memories/remove", fields("topic" to topic)) }) { delete ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) { Text(topic); ToolHint(memory.toolText("content")) }
                            DeleteToolButton("删除记忆 $topic", !resources.busy, delete)
                        }
                    }
                }
            }
        }
    }
    ToolNotes(listOf("对话检索" to "检索当前身份的普通对话，包含已归档对话，排除垃圾桶。", "资料检索" to "搜索本轮选择的资料并查看来源。"))
    ToolDisclosure("工作区") { resources.value?.let { WorkspaceTools(api, control, resources, it, deleteSpeed) } }
    ToolSection("设备")
    ToolNotes(listOf("剪贴板" to "经你确认后读取或复制文字。", "朗读" to "使用系统语音朗读指定文字。", "屏幕使用时间" to "读取已授权日期的设备使用统计。",
        "系统日历" to "查询日程，或确认后在所选日历创建事件。", "手机操作" to "每次跨应用点按、滑动和输入前，都会显示目标与动作供你确认。"))
    ToolSection("扩展")
    ToolDisclosure("技能（Skill）") { resources.value?.let { SkillTools(api, resources, it.rows("skills"), deleteSpeed) } }
    ToolDisclosure("MCP 工具") { resources.value?.let { McpTools(api, resources, it.rows("servers"), deleteSpeed) } }
    ToolStatus(resources)
}

@Composable private fun ToolNotes(items: List<Pair<String,String>>) {
    items.forEach { (name, description) -> ToolDisclosure(name) { ToolHint(description) } }
}

@Composable private fun DeleteToolButton(label: String, enabled: Boolean, delete: () -> Unit) {
    IconButton(delete, enabled = enabled) { Icon(Icons.Default.DeleteOutline, label) }
}

@Composable private fun RemovableToolRow(request: ToolRequest<JsonObject>, deleteSpeed: Float, collection: String, deleted: JsonObject,
                                        remove: suspend () -> Unit,
                                        row: @Composable (delete: () -> Unit) -> Unit) {
    val gone = remember { CompletableDeferred<Unit>() }
    var exiting by remember { mutableStateOf(false) }
    DisposableEffect(Unit) { onDispose { gone.complete(Unit) } }
    DissolveExitBox(exiting, deleteSpeed, { gone.complete(Unit) }) {
        row {
            request.run("未能移除，请重新读取后重试。") {
                remove()
                exiting = true
                gone.await()
                request.value = request.value?.edited { add(collection, rows(collection).filterNot { it == deleted }.toolArray()) }
            }
        }
    }
}

@Composable private fun WorkspaceTools(api: SettingsApi, control: HostAppControlPort, request: ToolRequest<JsonObject>,
                                     data: JsonObject, deleteSpeed: Float) {
    val workspace = data.obj("workspace")
    val path = "$StudyToolsPath/workspace"
    val root = workspace?.toolText("root")
    ToolHint(if (root == null) "选择模型可以读取的学习文件夹。" else "已连接 " +
        if (root.startsWith("content://")) Uri.parse(root).lastPathSegment.orEmpty() else root)
    OutlinedButton({
        request.run("无法连接文件夹，请重新选择。") {
            val tree = control.toolDirectory() ?: return@run
            api.put(path, fields("root" to tree).apply { addProperty("allow_proposals", false) })
            request.refresh()
        }
    }, enabled = !request.busy) { Text(if (workspace == null) "选择文件夹" else "更换文件夹") }
    if (workspace != null) TextButton({
        request.run("未能断开工作区，请重试。") { api.delete(path); request.refresh() }
    }, enabled = !request.busy) { Text("断开工作区") }
    data.rows("proposals").forEach { proposal ->
        val id = proposal.toolText("id")
        val proposalPath = "$StudyToolsPath/proposals/${toolParam(id)}"
        key(id) {
            RemovableToolRow(request, deleteSpeed, "proposals", proposal, { api.delete(proposalPath) }) { remove ->
                ToolCard {
                    Text(proposal.toolText("path"))
                    Text(proposal.toolText("content"))
                    Row {
                        TextButton({ request.run("未能写入草稿，请重新读取。") { api.post("$proposalPath/approve"); request.refresh() } }, enabled = !request.busy) { Text("同意写入") }
                        TextButton(remove, enabled = !request.busy) { Text("丢弃草稿") }
                    }
                }
            }
        }
    }
}

@Composable private fun SkillTools(api: SettingsApi, request: ToolRequest<JsonObject>, skills: List<JsonObject>, deleteSpeed: Float) {
    var name by remember { mutableStateOf("") }
    var body by remember { mutableStateOf("") }
    ToolHint("启用后，模型可按需读取技能说明。")
    skills.forEach { skill ->
        val id = skill.toolText("id")
        val path = "$StudyToolsPath/skills/${toolParam(id)}"
        key(id) {
            RemovableToolRow(request, deleteSpeed, "skills", skill, { api.delete(path) }) { remove ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f)) {
                        ToolToggle(skill.toolText("name"), skill.toolFlag("enabled"), !request.busy) { enabled ->
                            request.run("未能更新技能，请重试。") {
                                api.patch(path, JsonObject().apply { addProperty("enabled", enabled) }); request.refresh()
                            }
                        }
                    }
                    DeleteToolButton("移除技能 " + skill.toolText("name"), !request.busy, remove)
                }
            }
        }
    }
    OutlinedTextField(name, { if (it.length <= 120) name = it }, Modifier.fillMaxWidth(), enabled = !request.busy, singleLine = true, label = { Text("技能名称") })
    OutlinedTextField(body, { if (it.length <= 16000) body = it }, Modifier.fillMaxWidth(), enabled = !request.busy,
        minLines = 3, maxLines = 9, label = { Text("技能说明") })
    val resolver = LocalContext.current.contentResolver
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) request.run("无法导入说明文件，请选择不超过 16000 字的文本。") {
            val (display, text) = withContext(Dispatchers.IO) {
                val title = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
                    if (cursor.moveToFirst()) cursor.getString(0) else null
                }
                val text = requireNotNull(resolver.openInputStream(uri)).bufferedReader(Charsets.UTF_8).use { reader ->
                    val buf = CharArray(2048)
                    buildString {
                        while (true) {
                            val count = reader.read(buf)
                            if (count < 0) break
                            require(length + count <= 16000)
                            append(buf, 0, count)
                        }
                    }
                }
                title.orEmpty().replace(Regex("\\.(md|txt)$", RegexOption.IGNORE_CASE), "").take(120) to text
            }
            name = display; body = text
        }
    }
    TextButton({ picker.launch(arrayOf("text/plain", "text/markdown", "text/x-markdown")) }, enabled = !request.busy) { Text("导入说明文件") }
    OutlinedButton({
        request.run("技能未能添加，请重试。") {
            api.post("$StudyToolsPath/skills", fields("name" to name.trim(), "content" to body.trim()).apply { addProperty("enabled", true) })
            name = ""; body = ""; request.refresh()
        }
    }, enabled = !request.busy && name.isNotBlank() && body.isNotBlank()) { Text("添加并启用") }
}

private val roleNames = mapOf("search_notes" to "检索外部笔记", "read_note" to "读取外部笔记", "create_note" to "创建外部笔记",
    "dictionary" to "查词与翻译", "unit_conversion" to "单位换算", "study_calculation" to "学习计算",
    "literature_search" to "检索文献", "reference_search" to "检索参考资料")

@Composable private fun McpTools(api: SettingsApi, request: ToolRequest<JsonObject>, servers: List<JsonObject>, deleteSpeed: Float) {
    var name by remember { mutableStateOf("") }
    var url by remember { mutableStateOf("") }
    var token by remember { mutableStateOf("") }
    var listing by remember { mutableStateOf<JsonObject?>(null) }
    var grants by remember { mutableStateOf(emptyMap<String,String>()) }
    fun reset() { listing = null; grants = emptyMap() }
    servers.forEach { server ->
        val id = server.toolText("id")
        key(id) {
            RemovableToolRow(request, deleteSpeed, "servers", server, { api.delete("$StudyToolsPath/mcp/${toolParam(id)}") }) { remove ->
                ToolCard {
                    Text(server.toolText("name")); ToolHint(server.rows("selections").joinToString("、") { it.toolText("remote") })
                    TextButton(remove, enabled = !request.busy) { Text("断开连接") }
                }
            }
        }
    }
    OutlinedTextField(name, { name = it.take(80) }, Modifier.fillMaxWidth(), enabled = !request.busy, singleLine = true, label = { Text("服务名称") })
    OutlinedTextField(url, { url = it.take(2048); reset() }, Modifier.fillMaxWidth(), enabled = !request.busy, singleLine = true, label = { Text("服务地址") })
    ToolSecret("访问令牌（可选）", token, !request.busy) { token = it.take(4096); reset() }
    listing?.let { tools ->
        if (tools.size() == 0) ToolHint("这个服务没有可接入的学习工具。")
        tools.entrySet().forEach { (remote, roles) ->
            ToolSelect(remote, grants[remote].orEmpty(), listOf(ToolOption("", "不启用")) + roles.asJsonArray.map {
                ToolOption(it.asString, roleNames[it.asString] ?: it.asString)
            }, !request.busy) { role -> grants = if (role.isEmpty()) grants - remote else grants + (remote to role) }
        }
    }
    OutlinedButton({
        request.run("无法连接该服务，请检查地址、令牌和所选工具。") {
            val endpoint = fields("url" to url.trim(), "token" to token.ifBlank { null })
            if (listing == null) listing = api.post("$StudyToolsPath/mcp/discover", endpoint).asJsonObject.getAsJsonObject("tools")
            else {
                api.post("$StudyToolsPath/mcp", endpoint.apply {
                    addProperty("name", name.trim())
                    add("selections", grants.map { (remote, role) -> fields("remote" to remote, "role" to role) }.toolArray())
                })
                name = ""; url = ""; token = ""; reset(); request.refresh()
            }
        }
    }, enabled = !request.busy && url.isNotBlank() && (listing == null || (name.isNotBlank() && grants.isNotEmpty()))) {
        Text(if (listing == null) "读取工具列表" else "启用所选工具")
    }
}
