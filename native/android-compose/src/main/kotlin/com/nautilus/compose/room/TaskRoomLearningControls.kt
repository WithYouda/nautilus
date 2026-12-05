package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.plans.*
import com.nautilus.compose.ports.FileKind
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

@Composable
internal fun TaskRoomLearningControls(brief: JsonObject, branchBusy: Boolean, onExit: () -> Unit) {
    val gateway = LocalGateway.current
    val c = LocalNautilusColors.current
    val delegation = brief.stringOrNull("delegation_id")
    val review = brief.stringOrNull("continuity_review_id")
    val historyOnly = brief["history_only"]?.asBoolean == true
    val action = rememberAction()
    var page by rememberSaveable(delegation, brief.stringOrNull("session_id")) { mutableStateOf("") }
    var expanded by rememberSaveable(delegation) { mutableStateOf(false) }
    HorizontalDivider(Modifier.padding(vertical = 6.dp), color = c.line)
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp)) {
        TextButton({ expanded = !expanded }) {
            Text(listOfNotNull("学习安排", brief.stringOrNull("action_title")).joinToString(" · "))
        }
        if (expanded) {
            val details = listOf(
                listOfNotNull(brief.stringOrNull("goal_title"), brief.stringOrNull("plan_title")).filter(String::isNotBlank).joinToString(" / "),
                listOf(brief.text("outcome_object"), brief.text("outcome_behavior")).filter(String::isNotBlank)
                    .joinToString("；").takeIf(String::isNotEmpty)?.let { "成果　$it" },
                brief.stringOrNull("boundaries")?.takeIf(String::isNotBlank)?.let { "边界　$it" },
                brief.stringOrNull("stop_conditions")?.takeIf(String::isNotBlank)?.let { "停止　$it" }
            )
            details.filterNotNull().filter(String::isNotBlank).forEach {
                Text(it, Modifier.padding(vertical = 2.dp), color = c.inkSecondary, fontSize = 12.sp)
            }
        }
        TextButton({
            action.run {
                val card = gateway.exchange("learning", "return-review")
                if (!card.isJsonNull) {
                    val id = card.asJsonObject.id
                    gateway.exchange("learning", "return-review", id, "choice", method = "POST",
                        json = fields("kind" to "stop_for_now", "request_key" to "room-stop:$id"))
                }
                onExit()
            }
        }, enabled = !branchBusy && !action.busy) { Text("今天先停") }
        if (delegation != null && !historyOnly) {
            TextButton({ page = "completion" }, enabled = !action.busy) { Text("记录本次完成") }
        }
        if (review != null) {
            TextButton({ action.run {
                gateway.exchange("learning", "return-review", review, "choice", method = "POST",
                    json = fields("kind" to "corrected", "request_key" to "corrected:$review"))
                onExit()
            } }, enabled = !action.busy) { Text("恢复错了，重新选择") }
        }
        if (delegation != null && brief.stringOrNull("action_id") != null) {
            TextButton({ page = "verification" }, enabled = !action.busy && !branchBusy) {
                Text(if (historyOnly) "查看验证结果" else "进入验证")
            }
        }
        if (action.error.isNotEmpty()) Text(action.error, color = c.red, fontSize = 12.sp)
    }
    if (page.isNotEmpty() && delegation != null) {
        val form = rememberAction()
        val back: () -> Unit = { if (!form.busy) page = "" }
        Dialog(onDismissRequest = back, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            Column(Modifier.fillMaxSize().background(c.bg).safeDrawingPadding().imePadding()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(back, enabled = !form.busy) { Icon(StudyIcons.ArrowLeft, "返回学习室") }
                    Text(if (page == "completion") "记录本次完成" else "验证本次学习",
                        fontWeight = FontWeight.Bold, color = c.ink)
                }
                Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    brief.stringOrNull("action_title")?.let { Text(it, color = c.inkSecondary) }
                    if (page == "completion") TaskCompletionForm(gateway, delegation, form, onExit)
                    else TaskVerificationForm(gateway, brief, form, onExit)
                    if (form.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                    if (form.error.isNotEmpty()) Text(form.error, color = c.red)
                }
            }
        }
    }
}

internal data class TaskCompletionDraft(
    val kind: String = "unverified", val note: String = "", val method: String = "", val result: String = "",
    val includeWork: Boolean = false, val materialKind: String = "result", val label: String = "", val text: String = ""
) {
    val hasMaterial get() = kind == "external_material" || (kind == "unverified" && includeWork)
    val canSave get() = (kind == "unverified" || (method.isNotBlank() && result.isNotBlank())) &&
        (!hasMaterial || (label.isNotBlank() && label.length <= 200 && text.isNotBlank()))

    fun payload(key: String) = fields("request_key" to key, "verification_kind" to kind, "note" to note.trim()).apply {
        if (kind != "unverified") add("report", fields("method" to method.trim(), "result" to result.trim()))
        if (hasMaterial) add("material", fields("kind" to if (kind == "unverified") "work" else materialKind,
            "label" to label.trim(), "text" to text.trim()))
    }
}

@Composable private fun TaskCompletionForm(gateway: GatewayRuntimeClient, delegation: String, form: PageAction, onExit: () -> Unit) {
    Loaded(delegation, load = { gateway.exchange("learning", "delegations", delegation, "completion") }) { existing ->
        if (existing.isJsonObject) {
            val record = existing.asJsonObject
            Text("已记录完成", fontWeight = FontWeight.Bold)
            TaskCompletionKindLabels[record.text("verification_kind")]?.let { Text(it) }
            record.obj("content")?.let { content ->
                content.stringOrNull("note")?.takeIf(String::isNotBlank)?.let { Text(it) }
                content.obj("report")?.let { Text(it.text("method") + " · " + it.text("result")) }
                content.obj("material")?.let { Text(it.text("label")); Text(it.text("text")) }
            }
            return@Loaded
        }
        var draft by remember(delegation) { mutableStateOf(TaskCompletionDraft()) }
        val token = remember(draft) { requestId() }
        Text("实际验证情况", fontWeight = FontWeight.SemiBold)
        TaskCompletionKindLabels.forEach { (kind, label) ->
            FilterChip(draft.kind == kind, { draft = draft.copy(kind = kind) }, { Text(label) }, enabled = !form.busy)
        }
        if (draft.kind == "unverified") {
            TaskCheck("同时保存原始作答或作品", draft.includeWork, !form.busy) { draft = draft.copy(includeWork = it) }
        } else {
            FormInput("原验证方式", draft.method) { draft = draft.copy(method = it) }
            FormInput("用户报告的验证结果", draft.result) { draft = draft.copy(result = it) }
            Text("按本人报告记录，平台尚未核验。")
        }
        if (draft.hasMaterial) {
            if (draft.kind == "external_material") {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    listOf("work" to "原始作答或作品", "result" to "验证结果材料").forEach { (kind, label) ->
                        FilterChip(draft.materialKind == kind, { draft = draft.copy(materialKind = kind) },
                            { Text(label) }, enabled = !form.busy)
                    }
                }
            }
            FormInput("材料名称", draft.label) { draft = draft.copy(label = it.take(200)) }
            FormInput("材料文字", draft.text) { draft = draft.copy(text = it) }
            TaskTextFile(form) { name, text -> draft = draft.copy(label = name.take(200), text = text) }
        }
        FormInput("补充说明（可选）", draft.note) { draft = draft.copy(note = it) }
        Button({ form.run {
            gateway.exchange("learning", "delegations", delegation, "completion", method = "POST", json = draft.payload(token))
            onExit()
        } }, enabled = !form.busy && draft.canSave) { Text("记录本次完成") }
    }
}

private val TaskCompletionKindLabels = linkedMapOf("unverified" to "未经过验证",
    "external_material" to "已有非 AI 验证，提供材料", "external_report" to "已有外部验证，暂不提供材料")

@Composable internal fun TaskCheck(label: String, checked: Boolean, enabled: Boolean, change: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled = enabled) { change(!checked) }, verticalAlignment = Alignment.CenterVertically) {
        Checkbox(checked, null, enabled = enabled)
        Text(label, Modifier.padding(start = 8.dp))
    }
}

@Composable internal fun TaskTextFile(action: PageAction, loaded: (String, String) -> Unit) {
    val files = LocalFiles.current
    var error by remember { mutableStateOf("") }
    TextButton({ action.run {
        error = ""
        var selected = false
        files.select(FileKind.Document) { file ->
            if (selected) return@select
            selected = true
            if (file.name.substringAfterLast('.', "").lowercase() !in setOf("txt", "md", "json", "py", "js", "ts")) {
                error = "请选择 txt、md、json、py、js 或 ts 文本文件。"
            } else {
                val runtime = Runtime.getRuntime()
                val budget = (runtime.maxMemory() - runtime.totalMemory() + runtime.freeMemory()) / 8
                val text = if (file.sizeBytes > budget) null else withContext(Dispatchers.IO) {
                    file.openStream().bufferedReader().use { reader ->
                        val output = StringBuilder()
                        val buffer = CharArray(8192)
                        var count = reader.read(buffer)
                        while (count != -1) {
                            if (output.length.toLong() + count > budget) return@use null
                            output.append(buffer, 0, count)
                            count = reader.read(buffer)
                        }
                        output.toString()
                    }
                }
                if (text == null) error = "当前设备内存不足以完整读取这份文件。"
                else loaded(file.name, text)
            }
        }
    } }, enabled = !action.busy) { Text("读取本地文本文件") }
    if (error.isNotEmpty()) Text(error, color = LocalNautilusColors.current.red)
}
