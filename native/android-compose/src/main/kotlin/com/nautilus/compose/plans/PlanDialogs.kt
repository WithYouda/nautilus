package com.nautilus.compose.plans

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.room.*

@Composable internal fun FormDialog(title: String, dismiss: () -> Unit, action: PageAction, content: @Composable ColumnScope.() -> Unit) {
    AlertDialog(onDismissRequest = { if (!action.busy) dismiss() }, title = { Text(title) },
        text = { Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            content()
            if (action.error.isNotEmpty()) Text(action.error)
            if (action.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        } }, confirmButton = { TextButton(dismiss, enabled = !action.busy) { Text("关闭") } })
}

@Composable internal fun FormInput(label: String, value: String, change: (String) -> Unit) {
    OutlinedTextField(value, change, Modifier.fillMaxWidth(), label = { Text(label) })
}

@Composable internal fun PlanDialog(kind: String, api: PlansApi, state: JsonObject, plan: JsonObject?, goal: JsonObject?,
    dismiss: () -> Unit, saved: (String?) -> Unit) {
    val action = rememberAction()
    FormDialog(kind, dismiss, action) {
        when (kind) {
            "新建计划" -> {
                var title by remember { mutableStateOf("") }
                var description by remember { mutableStateOf("") }
                var goalId by remember { mutableStateOf<String?>(null) }
                FormInput("计划名称", title) { title = it }
                FormInput("说明（可选）", description) { description = it }
                Text("关联目标")
                TextButton({ goalId = null }) { Text(if (goalId == null) "✓ 暂不关联" else "暂不关联") }
                state.rows("goals").filter { it.text("status") in listOf("active","hypothesis") }.forEach {
                    TextButton({ goalId = it.id }) { Text((if (goalId == it.id) "✓ " else "") + it.text("title")) }
                }
                val token = remember(title, description, goalId) { requestId() }
                Button({ action.run { saved(api.post("plans", body = fields("title" to title.trim(), "description" to description.trim(),
                    "goal_id" to goalId, "request_key" to token)).text("plan_id")) } }, enabled = !action.busy && title.isNotBlank()) { Text("创建计划") }
            }
            "调整目标状态" -> if (goal != null) Loaded(goal.id, load = { api.read("goals", goal.id, "review") }) { review ->
                val current = review.getAsJsonObject("goal")
                val counts = review.getAsJsonObject("counts")
                Text(current.text("title"))
                Text("${counts.text("completed_tasks")} / ${counts.text("total_tasks")} 项任务已完成")
                val closed = current.text("status") in goalActions.keys
                if (!closed && counts["running_sessions"].asInt > 0) Text("确认后将结束 ${counts.text("running_sessions")} 次正在进行的学习，已有记录会保留。")
                var choice by remember { mutableStateOf("") }
                val choices = if (closed) mapOf("active" to "重新开启") else goalActions
                for ((status, label) in choices) FilterChip(choice == status, { choice = status }, { Text(label) })
                val token = remember(choice) { requestId() }
                Button({ action.run {
                    api.post("goals", goal.id, "status", body = fields("status" to choice, "review_key" to review.text("review_key"),
                        "idempotency_key" to token).apply { add("expected_version", current["version"]) })
                    saved(null)
                } }, enabled = !action.busy && choice.isNotEmpty()) { Text("确认修改") }
            }
            else -> if (plan != null) Loaded(plan.id, load = { api.read("plans", plan.id, "organization") }) { org ->
                if (kind == "新增任务") {
                    var title by remember { mutableStateOf("") }
                    var subject by remember { mutableStateOf("") }
                    var behavior by remember { mutableStateOf("") }
                    var stop by remember { mutableStateOf("") }
                    var context by remember { mutableStateOf("本次学习") }
                    FormInput("任务名称", title) { title = it }
                    FormInput("学习对象", subject) { subject = it }
                    FormInput("预期能做到什么", behavior) { behavior = it }
                    FormInput("学习情境", context) { context = it }
                    FormInput("何时可以结束", stop) { stop = it }
                    val token = remember(title, subject, behavior, stop, context) { requestId() }
                    Button({ action.run {
                        api.post("plans", plan.id, "tasks", body = fields("action_title" to title, "object_description" to subject,
                            "context_key" to context, "outcome_context_key" to context, "behavior" to behavior,
                            "stop_conditions" to stop, "request_key" to token).apply { add("expected_revision", org["revision"]) })
                        saved(null)
                    } }, enabled = !action.busy && listOf(title, subject, behavior, stop, context).all { it.isNotBlank() }) { Text("添加任务") }
                } else OrganizationEditor(api, plan.id, org, action) { saved(null) }
            }
        }
    }
}

@Composable private fun OrganizationEditor(api: PlansApi, plan: String, org: JsonObject, action: PageAction, done: () -> Unit) {
    var name by remember { mutableStateOf("") }
    var task by remember { mutableStateOf<String?>(null) }
    var module by remember { mutableStateOf<String?>(null) }
    val token = remember(name, task, module) { requestId() }
    FormInput("新分组名称", name) { name = it }
    TextButton({ action.run {
        api.post("plans", plan, "modules", body = fields("title" to name, "request_key" to token).apply { add("expected_revision", org["revision"]) })
        done()
    } }, enabled = !action.busy && name.isNotBlank()) { Text("添加分组") }
    Text("调整任务分组")
    val modules = org.rows("modules")
    org.rows("tasks").filter { it.text("status") != "cancelled" }.forEach { item ->
        val parent = org.rows("children").firstOrNull { it.id == item.id && it.text("kind") == "task" }?.stringOrNull("parent_module_id")
        val label = modules.find { it.id == parent }?.text("title") ?: "未分组"
        FilterChip(task == item.id, { task = item.id; module = parent }, { Text("${item.text("title")} · $label") })
    }
    task?.let { id ->
        Text("移到")
        TextButton({ module = null }) { Text(if (module == null) "✓ 未分组" else "未分组") }
        modules.forEach { FilterChip(module == it.id, { module = it.id }, { Text(it.text("title")) }) }
        Button({ action.run {
            api.post("plans", plan, "tasks", id, "placement", body = fields("module_id" to module, "request_key" to token)
                .apply { add("expected_revision", org["revision"]) })
            done()
        } }, enabled = !action.busy) { Text("保存分组") }
    }
}

@Composable internal fun ModelPanel(api: PlansApi, kind: String, id: String) {
    var refresh by remember { mutableIntStateOf(0) }
    Loaded(id, refresh, load = { api.gateway.exchange("model-config", kind, id).asJsonObject to StudyRoomTools(api.gateway).providers() }) { (config, providers) ->
        val effective = config.obj("effective")
        val current = config.obj("override")?.obj("model")
        val act = rememberAction()
        Paper(Modifier.fillMaxWidth()) {
            Text("当前模型 · " + (effective?.stringOrNull("model_display_name") ?: effective?.stringOrNull("model_id") ?: "尚未设置"))
            fun apply(model: JsonObject?) = act.run {
                val override = config.getAsJsonObject("override").deepCopy()
                override.remove("model")
                override.remove("reasoning")
                override.remove("reasoning_model")
                if (model != null) override.add("model", model)
                api.gateway.exchange("model-config", kind, id, method = "PUT", json = fields("expected_revision" to config.text("revision"))
                    .apply { add("override", override) })
                refresh++
            }
            TextButton({ apply(null) }, enabled = !act.busy && current != null) { Text("使用上级模型") }
            providers.filter { it["enabled"]?.asBoolean == true }.forEach { provider ->
                provider.rows("models").filter { it["enabled"]?.asBoolean == true && it.text("discovery_status") != "unavailable" }.forEach { model ->
                    TextButton({ apply(fields("provider_profile_id" to provider.id, "provider_model_id" to model.id)) }, enabled = !act.busy) {
                        Text("${provider.text("display_name")} · ${model.text("display_name")}")
                    }
                }
            }
            if (act.error.isNotEmpty()) Text(act.error)
        }
    }
}

@Composable internal fun CoachPanel(api: PlansApi, plan: String) {
    var refresh by remember { mutableIntStateOf(0) }
    Loaded(plan, refresh, load = { api.gateway.exchange("learning", "coach", query = mapOf("scope" to "plan", "plan_id" to plan)).asJsonObject }) { view ->
        val action = rememberAction()
        val active = view.obj("active_run") != null
        Paper(Modifier.fillMaxWidth()) {
            Text(if (active) "正在复盘…" else if (view.obj("settings")?.get("enabled")?.asBoolean == true) "自动复盘已开启" else "自动复盘已关闭")
            view.rows("candidates").forEach { suggestion -> Text(suggestion.text("title")); Text(suggestion.text("explanation")) }
            TextButton({ action.run {
                api.post("coach","checks", body = fields("scope" to "plan","plan_id" to plan,"trigger" to "manual","request_key" to requestId()))
                refresh++
            } }, enabled = !active && !action.busy) { Text("复盘这个计划") }
            if (active) LaunchedEffect(plan,refresh) { kotlinx.coroutines.delay(2000); refresh++ }
            if (action.error.isNotEmpty()) Text(action.error)
        }
    }
}
