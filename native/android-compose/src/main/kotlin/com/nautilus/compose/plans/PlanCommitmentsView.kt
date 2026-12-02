package com.nautilus.compose.plans

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.room.*
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

@Composable internal fun PlanCommitmentsView(api: PlansApi, plan: String, state: JsonObject, writable: Boolean,
    open: OpenRoom, record: (String) -> Unit, changed: () -> Unit) {
    Loaded(plan, load = { api.read("plans", plan, "commitments") }) { view ->
        val items = view.obj("current_version")?.rows("items").orEmpty()
        if (items.isEmpty()) Text("还没有近期安排。")
        val action = rememberAction()
        var changing by remember { mutableStateOf<Pair<JsonObject, String>?>(null) }
        items.forEach { item ->
            val task = state.rows("actions").find { it.id == item.text("action_id") }
            val status = item.text("status")
            Paper(Modifier.fillMaxWidth()) {
                Text(task?.text("title") ?: "学习任务", style = MaterialTheme.typography.titleMedium)
                Badge(mapOf("planned" to "待开始","started" to "已开始","deferred" to "已延期","skipped" to "已跳过","completed" to "已完成")[status] ?: "已记录")
                val date = item.stringOrNull("due_at")
                Text(date?.let { friendlyDate(it, item.stringOrNull("timezone")) } ?: "日期待定")
                val min = item.stringOrNull("estimate_min_minutes")
                val max = item.stringOrNull("estimate_max_minutes")
                Text(when {
                    min != null && max != null -> "预计 $min–$max 分钟"
                    min != null -> "预计至少 $min 分钟"
                    max != null -> "预计至多 $max 分钟"
                    else -> "用时待定"
                })
                val available = writable && view.text("route_status") == "active" && status in listOf("planned","started")
                if (available && task != null) {
                    val resume = item.strings("execution_session_ids").isNotEmpty()
                    TextButton({ action.run {
                        val result = api.post("plans",plan,"commitments","items",item.id, if (resume) "continue" else "start",
                            body = fields("request_key" to requestId()).apply { add("expected_revision",view["revision"])
                                add("expected_action_version",task["version"]); addProperty("use_checkpoint",true) })
                        api.openSession(result.text("session_id"), open, result.obj("path_anchor")?.stringOrNull("conversation_id"))
                    } }, enabled = !action.busy) { Text(if (resume) "继续学习" else "开始学习") }
                    Row {
                        listOf("改期","跳过","完成").forEach { label ->
                            TextButton({ changing = item to label }, enabled = !action.busy) { Text(label) }
                        }
                    }
                }
                TextButton({ record(item.text("delegation_id")) }) { Text("查看记录") }
            }
        }
        if (action.error.isNotEmpty()) Text(action.error)
        changing?.let { (item,label) -> CommitmentChange(api,plan,item,label,{ changing = null },changed) }
    }
}

private fun friendlyDate(value: String, zone: String?) = runCatching {
    java.time.Instant.parse(value).atZone(zone?.let { ZoneId.of(it) } ?: ZoneId.systemDefault())
        .format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm"))
}.getOrDefault(value)

@Composable private fun CommitmentChange(api: PlansApi, plan: String, item: JsonObject, label: String, close: () -> Unit, saved: () -> Unit) {
    val action = rememberAction()
    FormDialog(label + "安排", close, action) {
        if (label == "完成") {
            Text("将这项任务记为本人确认完成，验证方式为未核验。")
            var note by remember { mutableStateOf("") }
            FormInput("完成说明（可选）",note) { note = it }
            val token = remember(note) { requestId() }
            Button({ action.run {
                api.post("delegations", item.text("delegation_id"), "completion", body = fields("request_key" to token,
                    "verification_kind" to "unverified", "note" to note))
                saved()
            } }, enabled = !action.busy) { Text("确认完成") }
        } else {
            val defer = label == "改期"
            val operation = if (defer) "defer" else "skip"
            var date by remember { mutableStateOf("") }
            var preview by remember { mutableStateOf<JsonObject?>(null) }
            val zone = ZoneId.systemDefault()
            val due = runCatching { LocalDateTime.parse(date.trim().replace(' ','T')).atZone(zone).toInstant().toString() }.getOrNull()
            if (defer) FormInput("新日期 YYYY-MM-DD HH:mm（可留空）", date) { date = it; preview = null }
            val prior = preview
            val token = remember(prior) { requestId() }
            if (prior != null) {
                Text(if (defer) due?.let { "改到 " + friendlyDate(it, zone.id) } ?: "延期，日期待定。" else "将跳过本项安排。")
                if (prior.rows("affected_sessions").isNotEmpty()) Text("确认后将暂停 ${prior.rows("affected_sessions").size} 次相关学习。")
            }
            Button({ action.run {
                val body = fields("due_at" to due, "timezone" to due?.let { zone.id })
                if (prior == null) {
                    body.addProperty("operation",operation)
                    preview = api.post("plans",plan,"commitments","items",item.id,"preview", body = body)
                } else {
                    body.add("expected_revision",prior["revision"]); body.add("review_key",prior["review_key"]); body.addProperty("request_key",token)
                    api.post("plans",plan,"commitments","items",item.id,operation,body = body)
                    saved()
                }
            } }, enabled = !action.busy && (date.isBlank() || due != null)) { Text(if (prior == null) "查看影响" else "确认$label") }
        }
    }
}
