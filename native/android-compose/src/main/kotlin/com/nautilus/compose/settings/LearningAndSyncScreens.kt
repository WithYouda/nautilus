package com.nautilus.compose.settings

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.data.GatewayHttpException
import com.nautilus.compose.ports.*
import com.nautilus.compose.theme.LocalNautilusColors
import java.time.ZoneId
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

internal fun JsonObject.lString(key: String, fallback: String = "") =
    get(key)?.takeIf { it.isJsonPrimitive }?.asString ?: fallback
internal fun JsonObject.lBool(key: String) = get(key)?.takeIf { it.isJsonPrimitive }?.asBoolean ?: false
internal fun JsonObject.lList(key: String) = get(key)?.takeIf { it.isJsonArray }?.asJsonArray?.toList().orEmpty()
internal fun JsonObject.lObjects(key: String) = lList(key).filter { it.isJsonObject }.map { it.asJsonObject }
internal fun JsonObject.lObject(key: String) = get(key)?.takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject()
internal fun lPayload(vararg values: Pair<String,String>) = JsonObject().apply {
    values.forEach { (key, value) -> addProperty(key, value) }
}
internal fun revisionBody(state: JsonObject) = JsonObject().apply {
    add("expected_revision", state.get("revision"))
    addProperty("request_key", UUID.randomUUID().toString())
}
internal class LearningLoad(private val scope: CoroutineScope, private val reader: suspend () -> JsonObject) {
    var data by mutableStateOf<JsonObject?>(null)
    var busy by mutableStateOf(false)
        private set
    var error by mutableStateOf("")
    var notice by mutableStateOf("")
    var readEpoch by mutableIntStateOf(0)
        private set
    fun run(block: suspend () -> Unit) {
        if (busy) return
        busy = true
        error = ""
        notice = ""
        scope.launch {
            try { block() }
            catch (ex: CancellationException) { throw ex }
            catch (ex: Exception) {
                error = ex.message?.takeIf { msg -> msg.any { it.code in 0x3400..0x9fff } } ?: when ((ex as? GatewayHttpException)?.status) {
                    409 -> "内容或预览已变化，请重新读取后再操作。"
                    422 -> "设置未保存，请检查填写的内容。"
                    else -> "操作未完成，请重试。"
                }
            }
            finally { busy = false }
        }
    }
    fun refresh() = run { data = reader(); readEpoch++ }
}
@Composable
internal fun learningLoad(key: Any, reader: suspend () -> JsonObject): LearningLoad {
    val scope = rememberCoroutineScope()
    val load = remember(key) { LearningLoad(scope, reader) }
    LaunchedEffect(load) { load.refresh() }
    return load
}
@Composable
internal fun LearningStatus(load: LearningLoad) {
    when {
        load.error.isNotEmpty() -> {
            Text(load.error, color = MaterialTheme.colorScheme.error)
            TextButton(onClick = load::refresh, enabled = !load.busy) { Text("重新读取") }
        }
        load.notice.isNotEmpty() -> Text(load.notice, color = LocalNautilusColors.current.blue)
        load.data == null -> Text("正在读取…", color = LocalNautilusColors.current.muted)
    }
}
@Composable
internal fun LearningSection(number: String, title: String, content: @Composable ColumnScope.() -> Unit) {
    val colors = LocalNautilusColors.current
    Row(Modifier.padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(number, color = colors.red, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.Bold)
        Text("  //  $title", color = colors.ink, style = MaterialTheme.typography.labelLarge)
    }
    Surface(Modifier.fillMaxWidth(), shape = RoundedCornerShape(5.dp), color = colors.card, border = BorderStroke(1.dp, colors.line)) {
        Column(Modifier.padding(horizontal = 14.dp, vertical = 9.dp), verticalArrangement = Arrangement.spacedBy(7.dp), content = content)
    }
}
@Composable
internal fun LearningToggle(label: String, checked: Boolean, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        Switch(checked, change, enabled = enabled)
    }
}
@Composable
internal fun LearningChoice(label: String, value: String, values: Map<String,String>, enabled: Boolean, choose: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    TextButton({ expanded = !expanded }, enabled = enabled, modifier = Modifier.fillMaxWidth()) {
        Text(label, Modifier.weight(1f), color = LocalNautilusColors.current.ink)
        Text(values[value].orEmpty() + if (expanded) "  ▴" else "  ▾")
    }
    if (expanded) values.forEach { (key, text) ->
        TextButton({ choose(key); expanded = false }, enabled = enabled, modifier = Modifier.fillMaxWidth()) {
            Text(text + if (key == value) "  ✓" else "")
        }
    }
}
@Composable
internal fun LearningFold(label: String, content: @Composable () -> Unit) {
    var open by remember { mutableStateOf(false) }
    Text(label + if (open) "  ▴" else "  ▾", Modifier.fillMaxWidth().clickable { open = !open }.padding(vertical = 10.dp),
        style = MaterialTheme.typography.bodyMedium, color = LocalNautilusColors.current.blue)
    if (open) content()
}
@Composable
internal fun LearningInput(label: String, value: String, enabled: Boolean = true, multiline: Boolean = false, change: (String) -> Unit) {
    OutlinedTextField(value, change, Modifier.fillMaxWidth(), enabled = enabled,
        label = { Text(label) }, singleLine = !multiline, maxLines = if (multiline) 7 else 1)
}

internal val learningMethods = linkedMapOf("stepwise" to "分步讲解", "socratic" to "提问引导", "feynman" to "费曼复述",
    "practice_first" to "练习优先", "project" to "项目实践", "adaptive" to "个人自适应")

@Composable
internal fun LearningAndSyncScreens(
    page: String, api: SettingsApi, appControl: HostAppControlPort, files: HostFilePort,
    export: HostExportPort, open: (String) -> Unit, back: () -> Unit,
) = key(page, api) {
    when (page.substringBefore('/')) {
        "general", "materials", "display", "statistics" -> LearningPreferences(page, api)
        "adaptive" -> LearningAdaptive(api)
        "persona" -> LearningPersona(api, files, export)
        "coach", "reminders" -> LearningCoach(page, api, appControl)
        "sync" -> SyncPages(page, api, appControl, files, open, back)
        "import" -> SyncImport(api, appControl, files, back)
        "diagnostics" -> SyncDiagnostics(page, api, appControl, export, open)
    }
}

@Composable
private fun LearningPreferences(page: String, api: SettingsApi) {
    val path = "/api/preferences"
    val load = learningLoad(api) { api.get(path).asJsonObject }
    LearningStatus(load)
    val saved = load.data ?: return
    var draft by remember(saved, load.readEpoch) { mutableStateOf(saved.deepCopy()) }
    val dirty = saved != draft
    SettingsDirtyGuard(dirty)
    fun edit(key: String, value: String?) { draft = draft.deepCopy().apply { addProperty(key, value) } }
    when (page) {
        "general" -> LearningSection("01", "老师称呼与教法") {
            LearningInput("老师展示名", draft.lString("teacher_display_name", "老师"), !load.busy) { edit("teacher_display_name", it.take(40)) }
            LearningChoice("默认学习方式", draft.lString("teaching_mode"), learningMethods, !load.busy) { edit("teaching_mode", it) }
            val hint = mapOf("feynman" to "先自己复述，再查漏补缺。", "practice_first" to "先做题，再按反馈讲解。",
                "project" to "围绕小作品边做边改。", "adaptive" to "按已确认偏好自动调整教法。")[draft.lString("teaching_mode")]
            if (hint != null) Text(hint)
        }
        "materials" -> LearningSection("01", "资料与回答") {
            LearningChoice("资料冲突默认方式", draft.lString("conflict_policy"), mapOf("ask" to "询问我（推荐）", "balanced" to "由 AI 综合判断", "materials" to "以所选资料为准"), !load.busy) { edit("conflict_policy", it) }
        }
        "statistics" -> LearningSection("01", "统计时区") {
            val custom = draft.get("statistics_timezone")?.isJsonPrimitive == true
            LearningChoice("统计时区", if (custom) "custom" else "device", mapOf("device" to "跟随当前设备", "custom" to "指定时区"), !load.busy) {
                edit("statistics_timezone", if (it == "custom") ZoneId.systemDefault().id else null)
            }
            if (custom) LearningInput("指定时区", draft.lString("statistics_timezone"), !load.busy) { edit("statistics_timezone", it) }
            LearningFold("统计说明") { Text("仅统计主动计时时长，暂停不计入。切换时区不影响原始记录。") }
        }
        "display" -> {
            LearningSection("01", "回答底部信息") {
                LearningToggle("在每条回答底部显示生成信息", draft.lBool("show_answer_metrics"), !load.busy) {
                    draft = draft.deepCopy().apply { addProperty("show_answer_metrics", it) }
                }
            }
            LearningSection("02", "预览") {
                Text("设矩阵 A 具有 n 个线性无关的特征向量，则可构造可逆矩阵 P，使 P⁻¹AP 为对角矩阵。")
                if (draft.lBool("show_answer_metrics")) Text("deepseek-reasoner · 思考强度：高 · 4.2s · 618 tokens", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
    Button(onClick = {
        load.run {
            val merged = api.get(path).asJsonObject
            draft.entrySet().filter { (key, value) -> saved.get(key) != value }.forEach { (key, value) -> merged.add(key, value) }
            merged.remove("default_prompts")
            val result = api.put(path, merged).asJsonObject
            load.data = result
            draft = result.deepCopy()
            load.notice = "设置已保存。"
        }
    }, enabled = dirty && !load.busy) { Text("保存设置") }
}
