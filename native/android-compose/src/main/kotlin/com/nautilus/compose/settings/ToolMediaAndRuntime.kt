package com.nautilus.compose.settings

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.ports.HostAppControlPort
import com.nautilus.compose.room.fields
import com.nautilus.compose.room.obj
import com.nautilus.compose.room.stringOrNull
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

internal suspend fun HostAppControlPort.toolDirectory(): String? = suspendCancellableCoroutine { continuation ->
    pickSafDirectory { result -> if (continuation.isActive) continuation.resume(result) }
}

@Composable internal fun ObsidianToolScreen(api: SettingsApi, control: HostAppControlPort) {
    val path = "/api/obsidian/connection"
    val request = rememberToolRequest(api) { api.get(path).asJsonObject }
    request.value?.let { response ->
        val connection = response.obj("connection")
        val enabled = connection?.toolFlag("enabled") == true
        ToolSection("Obsidian 笔记库")
        ToolCard {
            ToolHint(if (enabled) "已连接" else "已断开")
            connection?.let { Text(it.toolText("vault_name")) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (enabled) OutlinedButton({
                    request.run("断开失败，请重新读取设置后重试。") {
                        request.value = api.post("$path/disconnect", JsonObject().apply { add("expected_revision", connection?.get("revision")) }).asJsonObject
                        request.message = "已断开，历史引用仍保留。"
                    }
                }, enabled = !request.busy) { Text("断开连接") }
                OutlinedButton({
                    request.run("无法连接这个文件夹，请重新选择。") {
                        val tree = control.toolDirectory() ?: return@run
                        request.value = api.put(path, fields("root_path" to tree).apply { add("expected_revision", connection?.get("revision")) }).asJsonObject
                    }
                }, enabled = !request.busy) { Text(if (enabled) "更换文件夹" else if (connection != null) "重新连接" else "选择手机文件夹") }
            }
            ToolHint("只读访问笔记，选入对话的内容会发给当前模型。")
        }
    }
    ToolStatus(request)
}

@Composable internal fun GenerativeToolScreen(api: SettingsApi) {
    val path = "/api/generative-ui"
    val request = rememberToolRequest(api) { api.get(path).asJsonObject }
    request.value?.let { saved ->
        var mode by remember(saved) { mutableStateOf(saved.toolText("mode")) }
        var secret by remember(saved) { mutableStateOf("") }
        var remove by remember(saved) { mutableStateOf(false) }
        val configured = saved.toolFlag("key_configured")
        val dirty = mode != saved.toolText("mode") || secret.isNotBlank() || remove
        SettingsDirtyGuard(dirty)
        ToolSection("呈现方式")
        ToolCard {
            for ((id, title, hint) in listOf(Triple("model", "当前对话模型", "由当前模型直接生成互动内容"),
                Triple("jev", "Jev 决策服务", "由 Jev 选择呈现方式，再由模型生成"))) {
                Row(Modifier.fillMaxWidth().clickable(!request.busy) { mode = id; if (id == "jev") remove = false },
                    verticalAlignment = Alignment.CenterVertically) {
                    RadioButton(mode == id, null)
                    Column(Modifier.padding(8.dp)) { Text(title); ToolHint(hint) }
                }
            }
        }
        if (mode == "jev") {
            ToolSection("Jev 密钥")
            ToolSecret("Jev API 密钥" + if (configured) " · 已保存" else "", secret, !request.busy,
                if (configured) "填写新密钥以替换" else "输入密钥") { if (it.length <= 4096) secret = it }
            ToolHint("Jev 会读取本轮问题和最近对话。")
        } else if (configured) {
            ToolDisclosure("Jev 密钥") {
                TextButton({ remove = !remove; secret = "" }, enabled = !request.busy) { Text(if (remove) "撤销移除" else "移除已保存密钥") }
            }
        }
        if (dirty) Button({
            request.run("交互演示设置未能保存，请重新检查。") {
                val body = fields("mode" to mode).apply {
                    add("revision", saved["revision"])
                    if (remove) addProperty("clear_api_key", true) else if (secret.isNotBlank()) addProperty("api_key", secret.trim())
                }
                request.value = api.put(path, body).asJsonObject
                secret = ""
                request.message = "已保存修改。"
            }
        }, enabled = !request.busy && (mode != "jev" || configured || secret.isNotBlank())) { Text("保存修改") }
    }
    ToolStatus(request)
}

@Composable internal fun PythonToolScreen(api: SettingsApi) {
    val path = "/api/plugins/python"
    val request = rememberToolRequest(api) { api.get(path).asJsonObject }
    request.value?.let { saved ->
        var seconds by remember(saved) { mutableStateOf(saved.toolText("timeout_seconds")) }
        var memory by remember(saved) { mutableStateOf(saved.toolText("memory_mb")) }
        val valid = seconds.toIntOrNull()?.let { it in 1..300 } == true
        fun save(enabled: Boolean) {
            request.run("运行设置未能保存，请重试。") {
                val body = JsonObject().apply {
                    add("revision", saved["revision"]); addProperty("enabled", enabled)
                    addProperty("timeout_seconds", seconds.toInt()); addProperty("memory_mb", memory.toInt())
                }
                request.value = api.put(path, body).asJsonObject
                request.message = "已保存修改。"
            }
        }
        ToolCard {
            ToolToggle("允许运行 Python 代码", saved.toolFlag("enabled"), !request.busy && valid, ::save)
            ToolHint("支持 NumPy、pandas、Matplotlib")
        }
        if (!saved.toolFlag("available")) ToolHint("运行环境尚未就绪。")
        ToolDisclosure("运行预算", true) {
            OutlinedTextField(seconds, { seconds = it }, Modifier.fillMaxWidth(), enabled = !request.busy,
                label = { Text("等待时间（秒） · 1–300") }, singleLine = true)
            if (saved.stringOrNull("memory_limit") != "false") ToolSelect("内存", memory,
                listOf(128,256,512,1024).map { ToolOption(it.toString(), "$it MB") }, !request.busy) { memory = it }
            ToolHint("离线独立运行，不读取本机资料。")
            OutlinedButton({ save(saved.toolFlag("enabled")) }, enabled = valid && !request.busy) { Text("保存运行预算") }
        }
    }
    ToolStatus(request)
}

@Composable internal fun ImageModelsScreen(api: SettingsApi) {
    val request = rememberToolRequest(api) { toolModels(api, false) to api.get(OcrModelPath).asJsonObject }
    request.value?.let { (models, saved) ->
        var target by remember(saved) { mutableStateOf(saved.toolText("provider_model_id")) }
        var opened by remember { mutableStateOf<String?>(null) }
        ToolSection("文字识别模型（OCR）")
        ToolCard {
            ToolSelect("OCR 识别模型", target, modelOptions("ocr", target, models).map { if (it.id == "") it.copy(label = "暂不设置") else it },
                !request.busy, true) { target = it }
            OutlinedButton({
                request.run("识别模型未能保存，请重试。") {
                    request.value = models to api.put(OcrModelPath, mediaSelection(models, target)).asJsonObject
                    request.message = "识别模型已保存。"
                }
            }, enabled = !request.busy) { Text("保存 OCR 模型") }
        }
        ToolSection("模型图片能力")
        val modes = listOf(ToolOption("", "未确认"), ToolOption("true", "支持图片"), ToolOption("false", "仅文本"))
        if (models.isEmpty()) ToolHint("暂无可设置的模型")
        models.forEach { model ->
            key(model.id) {
                ToolCard {
                    Row(Modifier.fillMaxWidth().clickable(!request.busy) { opened = if (opened == model.id) null else model.id },
                        verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) { Text(model.label); ToolHint(model.providerName) }
                        ToolHint(modes.first { it.id == (model.vision?.toString() ?: "") }.label)
                    }
                    if (opened == model.id) {
                        var support by remember(model.vision) { mutableStateOf(model.vision?.toString().orEmpty()) }
                        ToolSelect("图片输入能力", support, modes, !request.busy) { support = it }
                        OutlinedButton({
                            request.run("图片能力未能保存，请重试。") {
                                val path = "/api/ai/providers/${toolParam(model.provider)}/models/${toolParam(model.id)}/image-capability"
                                val result = api.put(path, JsonObject().apply { addProperty("supports_image_input", support.toBooleanStrictOrNull()) }).asJsonObject
                                val vision = result.obj("model")?.obj("capabilities")?.stringOrNull("supports_image_input")?.toBooleanStrictOrNull()
                                request.value = models.map { if (it.id == model.id) it.copy(vision = vision) else it } to saved
                                request.message = "模型图片能力已保存。"
                            }
                        }, enabled = !request.busy) { Text("保存图片能力") }
                    }
                }
            }
        }
    }
    ToolStatus(request)
}
