package com.nautilus.compose.settings

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.ports.HostAppControlPort
import com.nautilus.compose.room.fields
import com.nautilus.compose.room.obj
import com.nautilus.compose.room.rows
import com.nautilus.compose.room.stringOrNull
import com.nautilus.compose.room.strings
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope

internal const val ImageModelPath = "/api/ai/image-generation-model"
internal const val OcrModelPath = "/api/material-ocr/settings"
internal const val PreferencesPath = "/api/preferences"

@Composable internal fun DefaultModelsAndToolsScreens(page: String, api: SettingsApi, appControl: HostAppControlPort,
                                                     open: (String) -> Unit, back: () -> Unit, deleteSpeed: Float = 1.5f) {
    when (page.substringBefore('/')) {
        "models" -> DefaultModelsScreen(api)
        "images" -> ImageModelsScreen(api)
        "generative" -> GenerativeToolScreen(api)
        "python" -> PythonToolScreen(api)
        "obsidian" -> ObsidianToolScreen(api, appControl)
        "tools" -> StudyToolsSettings(api, appControl, deleteSpeed)
        "search" -> SearchToolScreen(page, api, open, back)
    }
}

internal data class ToolModel(val provider: String, val providerName: String, val baseUrl: String, val protocol: String,
                              val id: String, val remote: String, val label: String, val enabled: Boolean,
                              val chat: Boolean, val image: Boolean, val vision: Boolean?, val isDefault: Boolean,
                              val providerDocument: JsonObject, val modelOptions: JsonObject?) {
    val imageRoute get() = protocol in setOf("openai_responses","openai_compatible")
    fun selection() = fields("provider_profile_id" to provider, "provider_model_id" to id)
}

internal suspend fun toolModels(api: SettingsApi, connections: Boolean = true): List<ToolModel> = coroutineScope {
    api.get("/api/ai/providers").asJsonArray.map { element ->
        async {
            val p = element.asJsonObject
            val options = if (connections) api.get("/api/ai/providers/${toolParam(p.toolText("id"))}/connection")
                .asJsonObject.obj("model_options") else null
            parseToolModels(p, options)
        }
    }.awaitAll().flatten()
}

internal fun parseToolModels(provider: JsonObject, options: JsonObject?): List<ToolModel> = provider.rows("models").map { model ->
    val remote = model.toolText("model_id")
    val config = options?.obj(remote)
    val caps = model.obj("capabilities")
    val imageName = remote.startsWith("gpt-image", true) || remote.startsWith("dall-e", true)
    val type = config?.stringOrNull("type") ?: when {
        imageName -> "image"
        remote.contains("embedding", true) -> "embedding"
        else -> "chat"
    }
    val outputs = if (config?.get("outputs")?.isJsonArray == true) config.strings("outputs") else caps?.strings("output_modalities").orEmpty()
    ToolModel(provider.toolText("id"), provider.toolText("display_name"), provider.toolText("base_url"),
        config?.obj("route")?.stringOrNull("protocol") ?: provider.stringOrNull("api_protocol") ?: "openai_compatible",
        model.toolText("id"), remote, model.stringOrNull("display_name")?.takeIf(String::isNotBlank) ?: remote,
        provider.toolFlag("enabled") && provider.toolFlag("has_api_key") && model.toolFlag("enabled") &&
            model.toolText("discovery_status") != "unavailable", type == "chat",
        type == "image" || imageName || "image" in outputs, caps?.stringOrNull("supports_image_input")?.toBooleanStrictOrNull(),
        provider.toolFlag("is_default") && provider.stringOrNull("default_model_id") == model.stringOrNull("id"), provider, options)
}

private val modelLabels = linkedMapOf(
    "suggestion_model" to ("建议生成模型" to "生成下一步学习建议"),
    "title_model" to ("标题生成模型" to "自动概括并命名新的学习对话"),
    "image" to ("图像生成模型" to "对话模型需要画图时调用此模型生成图片"),
    "ocr" to ("默认 OCR 模型" to "所选对话模型不支持识图时，自动调用此模型提取文字"))
internal val promptLabels = linkedMapOf("title" to "标题生成提示词", "chat" to "聊天回复提示词",
    "suggestion" to "建议生成提示词", "ocr" to "OCR 识别提示词")

internal data class DefaultChoices(val models: Map<String, String>, val prompts: Map<String,String?>, val defaults: Map<String,String>,
                                  val context: ContextDefaults = ContextDefaults()) {
    fun prompt(key: String) = prompts[key] ?: defaults[key].orEmpty()
    fun editPrompt(key: String, text: String) = copy(prompts = prompts + (key to text.takeIf { it.isNotBlank() && it != defaults[key] }))
}

internal fun defaultChoices(prefs: JsonObject, image: JsonObject, ocr: JsonObject) = DefaultChoices(
    modelLabels.keys.associateWith { key ->
        val selection = when (key) { "image" -> image; "ocr" -> ocr; else -> prefs.obj(key) }
        selection?.toolText("provider_model_id").orEmpty()
    },
    promptLabels.keys.associateWith { prefs.obj("prompts")?.stringOrNull(it) },
    promptLabels.keys.associateWith { prefs.obj("default_prompts")?.toolText(it).orEmpty() }, contextDefaults(prefs))

internal fun mergeDefaultPreferences(latest: JsonObject, before: DefaultChoices, after: DefaultChoices,
                                     models: List<ToolModel>): JsonObject = latest.edited {
    remove("default_prompts")
    if (before.context != after.context) add("context_compaction", after.context.json())
    for (key in listOf("suggestion_model", "title_model")) {
        if (before.models[key] != after.models[key]) add(key, models.find { it.id == after.models[key] }?.selection() ?: JsonNull.INSTANCE)
    }
    val prompts = obj("prompts")?.deepCopy() ?: JsonObject()
    promptLabels.keys.forEach { key ->
        if (before.prompts[key] != after.prompts[key]) prompts.addProperty(key, after.prompts[key])
    }
    add("prompts", prompts)
}

internal fun mediaSelection(models: List<ToolModel>, id: String?) = models.firstOrNull { it.id == id }?.selection()
    ?: fields("provider_profile_id" to null, "provider_model_id" to null)

internal fun modelOptions(key: String, value: String, models: List<ToolModel>): List<ToolOption> {
    val separate = key == "image" || key == "ocr"
    val rows = when (key) {
        "ocr" -> models.filter { it.enabled && it.vision == true }
        "image" -> models.sortedByDescending { it.image }
        else -> models
    }
    return buildList {
        add(ToolOption("", if (separate) "未配置" else "跟随当前对话模型"))
        rows.forEach { m ->
            val group = if (key != "image") null else if (m.image) "图像模型" else "其他模型"
            add(ToolOption(m.id, m.label, m.enabled && (key != "image" || m.imageRoute), m, group))
        }
        if (value.isNotBlank() && rows.none { it.id == value }) add(ToolOption(value, "原模型不可用", false))
    }
}

private data class DefaultData(val models: List<ToolModel>, val choices: DefaultChoices)

@Composable private fun DefaultModelsScreen(api: SettingsApi) {
    val request = rememberToolRequest(api) { coroutineScope {
        val providers = async { toolModels(api) }
        val prefs = async { api.get(PreferencesPath).asJsonObject }
        val image = async { api.get(ImageModelPath).asJsonObject }
        val ocr = async { api.get(OcrModelPath).asJsonObject }
        DefaultData(providers.await(), defaultChoices(prefs.await(), image.await(), ocr.await()))
    } }
    val data = request.value
    if (data != null) {
        var baseline by remember { mutableStateOf(data.choices) }
        var draft by remember { mutableStateOf(baseline) }
        var openPrompt by remember { mutableStateOf<String?>(null) }
        val dirty = draft != baseline
        SettingsDirtyGuard(dirty)
        ToolSection("默认模型")
        modelLabels.forEach { (key, copy) ->
            ToolCard {
                val value = draft.models[key].orEmpty()
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(copy.first, Modifier.weight(1f), fontWeight = FontWeight.SemiBold)
                    ToolHint(if (value.isNotBlank()) "已指定" else if (key == "image" || key == "ocr") "未配置" else "跟随对话")
                }
                ToolHint(copy.second)
                ToolSelect(copy.first, value, modelOptions(key, value, data.models), !request.busy, searchable = true, labelAbove = false) {
                    draft = draft.copy(models = draft.models + (key to it))
                }
            }
        }
        GlobalCompactSettings(draft.context, data.models, !request.busy) { draft = draft.copy(context = it) }
        ToolSection("提示词")
        promptLabels.forEach { (key, label) ->
            ToolCard {
                val custom = draft.prompts[key] != null
                Column(Modifier.fillMaxWidth().clickable { openPrompt = if (openPrompt == key) null else key }) {
                    Row { Text(label, Modifier.weight(1f), fontWeight = FontWeight.SemiBold); ToolHint(if (custom) "已自定义" else "默认") }
                    Text(draft.prompt(key).lineSequence().firstOrNull().orEmpty(), color = LocalNautilusColors.current.muted,
                        overflow = TextOverflow.Ellipsis, maxLines = 1)
                }
                if (openPrompt == key) {
                    var text by remember(key) { mutableStateOf(draft.prompt(key)) }
                    OutlinedTextField(text, { value ->
                        if (value.codePointCount(0, value.length) <= 8000) { text = value; draft = draft.editPrompt(key, value) }
                    }, Modifier.fillMaxWidth(), enabled = !request.busy, minLines = 3, maxLines = 10, label = { Text(label) })
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("${text.codePointCount(0,text.length)} 字", Modifier.weight(1f))
                        TextButton({ draft = draft.editPrompt(key, ""); text = draft.prompt(key) }, enabled = !request.busy && (custom || text.isBlank())) { Text("恢复默认") }
                    }
                }
            }
        }
        if (dirty) Button({
            request.run("修改未全部保存，请重试。") {
                if (baseline.context != draft.context || baseline.prompts != draft.prompts || listOf("suggestion_model", "title_model").any { baseline.models[it] != draft.models[it] }) {
                    val latest = api.get(PreferencesPath).asJsonObject
                    val saved = api.put(PreferencesPath, mergeDefaultPreferences(latest, baseline, draft, data.models)).asJsonObject
                    val choices = defaultChoices(saved, JsonObject(), JsonObject())
                    val updated = choices.models.filterKeys { it == "suggestion_model" || it == "title_model" }
                    baseline = baseline.copy(context = choices.context, prompts = choices.prompts, models = baseline.models + updated)
                    draft = draft.copy(context = choices.context, prompts = choices.prompts, models = draft.models + updated)
                }
                for ((key, path) in listOf("image" to ImageModelPath, "ocr" to OcrModelPath)) {
                    if (baseline.models[key] != draft.models[key]) {
                        val saved = api.put(path, mediaSelection(data.models, draft.models[key])).asJsonObject.toolText("provider_model_id")
                        baseline = baseline.copy(models = baseline.models + (key to saved))
                        draft = draft.copy(models = draft.models + (key to saved))
                    }
                }
                request.message = "已保存修改。"
            }
        }, enabled = !request.busy && draft.context.valid) { Text("保存设置") }
    }
    ToolStatus(request)
}
