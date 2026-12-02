package com.nautilus.compose.settings

import android.net.Uri
import androidx.compose.material3.*
import androidx.compose.runtime.*
import com.google.gson.*
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

internal fun syncDate(value: String) = runCatching {
    Instant.parse(value).atZone(ZoneId.systemDefault()).format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss"))
}.getOrDefault(value)

internal data class SyncField(val path: List<String>, val label: String, val content: String)
internal fun syncFields(value: JsonElement, path: List<String> = emptyList(), labels: List<String> = emptyList()): List<SyncField> {
    fun leaf(content: String) = listOf(SyncField(path, labels.joinToString(" · "), content))
    if (value.isJsonNull) return leaf("未设置")
    if (value.isJsonPrimitive) {
        val primitive = value.asJsonPrimitive
        return leaf(if (primitive.isBoolean) { if (primitive.asBoolean) "是" else "否" }
            else syncValues[primitive.asString] ?: primitive.asString.ifBlank { "空" })
    }
    if (value.isJsonObject && value.asJsonObject.has("source_body"))
        return syncFields(value.asJsonObject["source_body"], path, labels)
    val children = if (value.isJsonArray) value.asJsonArray.flatMapIndexed { index, child ->
        syncFields(child, path + index.toString(), labels + "第 ${index+1} 项")
    } else value.asJsonObject.entrySet().filter { it.key !in syncHidden }.flatMap { (key, child) ->
        syncFields(child, path + key, labels + (syncLabels[key] ?: "内容"))
    }
    return children.ifEmpty { leaf("无") }
}
internal fun syncDifferences(versions: List<List<SyncField>>): Set<List<String>> {
    val values = versions.map { fields -> fields.associate { it.path to it.content } }
    return values.flatMap { it.keys }.filterTo(mutableSetOf()) { path -> values.map { it[path] }.distinct().size > 1 }
}
internal fun resolveVersion(preview: JsonObject, selected: String): JsonObject {
    val heads = preview.lList("heads")
    require(heads.size >= 2 && heads.any { it.asString == selected }) { "版本已变化，请重新读取。" }
    return lPayload("kind" to preview.lString("kind"), "object_id" to preview.lString("object_id"), "selected_head" to selected).apply {
        add("expected_heads", preview["heads"].deepCopy())
    }
}

@Composable
internal fun SyncConflictList(api: SettingsApi, open: (String) -> Unit) {
    val load = learningLoad(api) { api.get("/api/sync/conflicts").asJsonObject }
    LearningStatus(load)
    val value = load.data ?: return
    val items = value.lObjects("items")
    if (items.isEmpty()) Text(if (value.lBool("enabled")) "没有待选择的版本。" else "设备同步尚未开启。")
    else {
        Text("选择要保留使用的版本。")
        items.forEachIndexed { index, item ->
            val kind = item.lString("kind")
            OutlinedButton({ open("sync/conflict/${Uri.encode(kind)}/${Uri.encode(item.lString("object_id"))}") },
                enabled = item.lBool("resolvable")) {
                Text("${syncNames[kind] ?: "学习内容"} ${index + 1} · ${item.lString("versions")} 个版本 · " +
                    if (item.lBool("resolvable")) "查看差异" else "暂时无法选择")
            }
        }
    }
}

@Composable
internal fun SyncConflictDetail(api: SettingsApi, kind: String, id: String, back: () -> Unit) {
    val load = learningLoad(api) { api.get("/api/sync/conflicts/preview", mapOf("kind" to kind, "identifier" to id)).asJsonObject }
    LearningStatus(load)
    val preview = load.data ?: return
    val versions = preview.lObjects("versions")
    var chosen by remember(preview) { mutableStateOf("") }
    val details = remember(preview) { versions.map { syncFields(it.lObject("body")) } }
    val diff = remember(details) { syncDifferences(details) }
    val devices = versions.flatMap { listOf(it.lObject("revision").lString("origin_device_id")) + it.lObjects("history").map { entry -> entry.lString("source_device_id") } }.distinct()
    val histories = versions.map { v -> v.lObjects("history").map { it.lObject("event").lString("event_id") }.toSet() }
    val shared = histories.reduceOrNull { first, second -> first intersect second }.orEmpty()
    Text("所选版本将用于后续学习，其他版本仍保留在历史中。")
    versions.forEachIndexed { index, version ->
        val revision = version.lString("revision_id")
        val header = version.lObject("revision")
        LearningSection((index + 1).toString().padStart(2, '0'), "版本 ${index + 1}" + if (revision == preview.lString("selected")) " · 当前使用" else "") {
            TextButton({ chosen = revision }, enabled = !load.busy) { Text(if (revision == chosen) "✓ 已选择" else "选择此版本") }
            Text("设备 ${1 + devices.indexOf(header.lString("origin_device_id"))} · ${syncDate(header.lString("created_at"))}")
            if (kind == "learning_stream") {
                val (common, different) = version.lObjects("history").partition { it.lObject("event").lString("event_id") in shared }
                if (different.isEmpty()) Text("此版本没有额外的学习记录。")
                different.forEach { LearningEvent(it, devices) }
                if (common.isNotEmpty()) LearningFold("共同历史 · ${common.size} 条") { common.forEach { LearningEvent(it, devices) } }
            } else {
                val (different, common) = details[index].partition { it.path in diff }
                if (different.isEmpty()) Text("没有不同的内容。")
                different.forEach { Text(it.label + "  " + it.content) }
                if (common.isNotEmpty()) LearningFold("查看相同内容") { common.forEach { Text(it.label + "  " + it.content) } }
            }
        }
    }
    Button({ load.run { api.post("/api/sync/conflicts/resolve", resolveVersion(preview, chosen)); back() } },
        enabled = !load.busy && chosen.isNotEmpty() && preview.lList("heads").size > 1) { Text("使用所选版本") }
}
private fun collectEventDetails(value: JsonElement, rows: MutableSet<Pair<String,String>>) {
    if (value.isJsonArray) value.asJsonArray.forEach { collectEventDetails(it, rows) }
    else if (value.isJsonObject) value.asJsonObject.entrySet().forEach { (key, child) ->
        if (child.isJsonPrimitive && key in eventLabels) {
            val text = child.asString
            if (text.isNotBlank() && (key !in setOf("status","decision","intent","relation_type","disposition") || text in eventMeanings))
                rows.add(eventLabels.getValue(key) to (eventMeanings[text] ?: text))
        } else collectEventDetails(child, rows)
    }
}
@Composable
private fun LearningEvent(entry: JsonObject, devices: List<String>) {
    val event = entry.lObject("event")
    Text(eventNames[event.lString("event_type")] ?: "学习记录变更", style = MaterialTheme.typography.titleSmall)
    Text("设备 ${devices.indexOf(entry.lString("source_device_id"))+1} · ${syncDate(event.lString("occurred_at"))}")
    val rows = remember(entry) {
        val values = linkedSetOf<Pair<String,String>>()
        fun packed(source: String) {
            if (source.isNotBlank()) runCatching { JsonParser.parseString(source) }.getOrNull()?.let { collectEventDetails(it, values) }
        }
        packed(event.lString("payload_json"))
        entry.lObjects("private_content").forEach { record ->
            val row = record.lObject("row")
            if (record.lString("source_table") == "learning_raw_artifact") {
                row.lString("content").takeIf { it.isNotBlank() }?.let { values.add("学习原文" to it) }
            } else packed(row.lString("content_json"))
        }
        values
    }
    rows.forEach { (key, value) -> Text("$key  $value") }
    if (entry.lBool("content_cleared")) Text("相关内容已清除")
}

private val syncNames = mapOf(
    "business_setting" to "学习设置", "reading_state" to "阅读与资料选择", "criterion_availability" to "验证标准",
    "display_profile" to "个人信息", "dashboard_layout" to "首页布局", "conversation" to "对话",
    "material_membership" to "资料归属", "reminder_preferences" to "提醒设置", "learning_stream" to "学习记录",
)

private val syncLabels = mapOf(
    "value" to "设置", "family" to "设置类别", "display_name" to "展示名",
    "timezone" to "时区", "teacher_display_name" to "老师展示名", "statistics_timezone" to "统计时区",
    "teaching_mode" to "学习方式", "conflict_policy" to "资料与通用知识不一致时", "search" to "搜索",
    "mode" to "模式", "result_size" to "搜索结果数", "max_requests" to "搜索次数",
    "knowledge_max_requests" to "知识库检索次数", "title" to "标题", "status" to "状态",
    "deleted_at" to "移除时间", "title_source" to "标题来源", "context_scope" to "上下文",
    "kind" to "类型", "target_id" to "关联内容", "plan_id" to "计划",
    "task_id" to "任务", "links" to "关联内容", "link_role" to "用途",
    "conversation_id" to "对话", "scope_kind" to "范围", "scope_id" to "关联内容",
    "state" to "当前选择", "leaf_id" to "回答", "paths" to "分支",
    "source_scope" to "资料范围", "version_ids" to "资料", "image_version_ids" to "图片资料",
    "knowledge_base" to "知识库", "search_override" to "本次搜索", "reason" to "可用状态",
    "changed_at" to "变更时间", "in_library" to "保留在资料库", "library_created_at" to "加入时间",
    "library_removed_at" to "移除时间", "native_versions" to "原始资料", "version_id" to "资料版本",
    "settings" to "设置", "followup_enabled" to "追加提醒", "quiet_enabled" to "免打扰",
    "study_times" to "学习时间", "weekdays" to "星期", "time" to "时间",
    "followup_delay_minutes" to "追加间隔（分钟）", "max_per_day" to "每日上限", "quiet_start" to "免打扰开始",
    "quiet_end" to "免打扰结束", "config" to "当前布局", "templates" to "保存的布局",
    "modules" to "模块", "source_template_id" to "使用的布局", "type" to "类型",
    "visible" to "显示", "enabled" to "启用", "order" to "顺序",
    "width" to "宽度", "height" to "高度", "x" to "横向位置",
    "y" to "纵向位置", "rules" to "已确认偏好", "configuration" to "偏好",
    "scenario" to "场景", "method" to "方法", "start" to "开始方式",
    "help" to "帮助方式", "history" to "历史", "suppressed" to "停用的偏好",
    "handled" to "已处理建议", "dismissed" to "已忽略建议", "reconsidered" to "重新考虑的建议",
    "source" to "来源", "candidate_id" to "原建议", "end" to "结束位置",
    "active_id" to "当前人格", "profiles" to "人格", "versions" to "版本",
    "assignments" to "指定范围", "name" to "名称", "description" to "说明",
    "style" to "风格", "character_name" to "角色名", "identity" to "身份",
    "scenario_rules" to "场景规则", "address" to "称呼", "tone" to "语气",
    "phrasing" to "表达", "detail" to "详略", "reminders" to "提醒风格",
    "traits" to "特点", "version" to "版本", "model" to "生成时模型",
    "origin" to "分支来源", "origins" to "分支来源", "merges" to "合并来源",
    "merge" to "合并", "run_id" to "回答记录", "format" to "格式",
    "provider_profile_id" to "提供方", "provider_model_id" to "模型",
)

private val syncValues = mapOf(
    "learning-preferences" to "学习偏好", "search-settings" to "搜索偏好", "adaptive-learning" to "自适应偏好",
    "persona-profiles" to "人格", "stepwise" to "逐步讲解", "socratic" to "启发式提问",
    "feynman" to "费曼学习", "practice_first" to "先练后学", "project" to "项目实践",
    "adaptive" to "个人自适应", "ask" to "先询问", "balanced" to "综合考虑",
    "materials" to "以资料为准", "off" to "关闭", "native" to "模型内置搜索",
    "external" to "联网搜索", "unspecified" to "未指定", "reference" to "参考",
    "only" to "仅使用选定资料", "active" to "使用中", "archived" to "已归档",
    "retired" to "已停用", "available" to "可用", "manual" to "手动命名",
    "ai" to "自动命名", "fallback" to "从问题生成", "placeholder" to "默认标题",
    "conversation" to "对话", "discussion" to "讨论", "plan" to "计划",
    "task" to "任务", "primary" to "主要关联", "obsidian_local" to "Obsidian",
    "independent" to "独立学习",
)
private val syncHidden = setOf(
    "owner_id", "id", "schema_version", "revision", "created_at", "updated_at",
    "last_message_at", "title_generated_at", "title_revision", "title_proof", "conversation_kind", "source_kind",
    "conversation_schema", "reading_schema", "material_schema", "assessment_schema", "evidence_schema", "selection_schema",
    "native_history", "replaces", "baseline_fences", "private_dispositions", "claim_dispositions", "material_tombstones",
    "message_tombstones", "turn_tombstones", "erased_runs", "cleared_versions",
)

private val eventNames = mapOf(
    "setup.confirmed" to "确认学习目标与计划", "goal.status_changed" to "调整目标状态", "plan.step_added" to "添加学习步骤",
    "action.created" to "创建学习行动", "action.removed" to "移除学习行动", "action.completed" to "完成学习行动",
    "outcome.created" to "创建学习成果", "delegation.created" to "确认学习要求", "delegation.completed" to "完成本次委托",
    "session.started" to "开始学习", "session.ended" to "结束学习", "artifact.created" to "保存学习记录",
    "verification.artifact_recorded" to "保存验证作答", "artifact.corrected" to "修订学习记录", "artifact.soft_deleted" to "移除学习记录",
    "artifact.restored" to "恢复学习记录", "artifact.withdrawn" to "撤回证据用途", "artifact.purged" to "清除学习内容",
    "organization.initialized" to "整理学习计划", "organization.module_created" to "添加模块", "organization.module_revised" to "修改模块",
    "organization.task_added" to "添加任务", "organization.task_placed" to "移动任务", "organization.task_removed" to "移除任务",
    "organization.children_ordered" to "调整顺序", "organization.content_purged" to "清除计划内容", "path.draft_saved" to "保存路径草稿",
    "path.decision_confirmed" to "确认学习路径", "path.position_selected" to "调整学习位置", "path.content_purged" to "清除路径内容",
    "path.transfer_departed" to "转到另一学习路径", "graph.relation_created" to "添加成果关系", "graph.relation_revised" to "修改成果关系",
    "graph.relation_revoked" to "撤销成果关系", "graph.relation_purged" to "清除关系内容", "graph.run_started" to "开始生成关系建议",
    "graph.run_finished" to "生成关系建议结束", "graph.run_canceled" to "取消生成关系建议", "graph.run_purged" to "清除关系建议",
    "graph.candidate_reviewed" to "处理关系建议", "commitment.draft_saved" to "保存学习安排草稿", "commitment.confirmed" to "确认学习安排",
    "commitment.item_started" to "开始学习安排", "commitment.item_changed" to "调整学习安排", "commitment.route_changed" to "调整安排路径",
    "commitment.availability_saved" to "设置可用时间", "commitment.content_purged" to "清除安排内容", "commitment.run_started" to "开始生成学习安排",
    "commitment.run_finished" to "生成学习安排结束", "commitment.run_canceled" to "取消生成学习安排", "commitment.run_purged" to "清除安排建议",
    "feedback.recorded" to "记录学习反馈", "feedback.purged" to "清除学习反馈", "coach.settings_saved" to "调整学习教练设置",
    "coach.signal_recorded" to "记录学习情况", "coach.signal_corrected" to "修订学习情况", "coach.run_claimed" to "开始准备教练建议",
    "coach.run_sent" to "开始生成教练建议", "coach.run_finished" to "生成教练建议结束", "coach.run_canceled" to "取消生成教练建议",
    "coach.run_purged" to "清除教练建议", "coach.candidate_decided" to "处理教练建议",
)

private val eventLabels = mapOf(
    "title" to "标题", "name" to "名称", "description" to "说明",
    "object_description" to "成果", "behavior" to "预期表现", "content" to "内容",
    "text" to "内容", "summary" to "摘要", "reason" to "原因",
    "rationale" to "理由", "note" to "备注", "notes" to "备注",
    "message" to "内容", "body" to "内容", "boundaries" to "学习范围",
    "stop_conditions" to "停止条件", "time_budget_minutes" to "时间预算（分钟）", "disposition" to "结束方式",
    "status" to "状态", "decision" to "选择", "intent" to "调整方式",
    "relation_type" to "关系", "label" to "名称", "future_due_at" to "计划时间",
    "due_at" to "计划时间", "timezone" to "时区", "estimate_min_minutes" to "预计最少分钟",
    "estimate_max_minutes" to "预计最多分钟",
)

private val eventMeanings = mapOf(
    "ended" to "已结束", "interrupted" to "已中断", "running" to "进行中",
    "active" to "使用中", "completed" to "已完成", "achieved" to "已达成",
    "paused" to "已暂停", "stopped" to "停止追踪", "canceled" to "已取消",
    "succeeded" to "已完成", "failed" to "未完成", "accepted" to "已采纳",
    "adopted" to "已采纳", "rejected" to "未采纳", "dismissed" to "已忽略",
    "confirmed" to "已确认", "purged" to "内容已清除", "draft" to "草稿",
    "visible" to "可见", "hidden" to "已隐藏", "open" to "待完成",
)
