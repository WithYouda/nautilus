package com.nautilus.compose.settings

import androidx.compose.foundation.layout.Row
import androidx.compose.material3.*
import androidx.compose.runtime.*
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayHttpException

private val scenarios = mapOf("general" to "一般学习", "concepts" to "理解概念", "problem_solving" to "解题", "coding" to "写代码", "project" to "做项目")
private val methods = learningMethods.filterKeys { it != "adaptive" } + mapOf("direct_answer" to "直接给答案", "full_explanation" to "完整讲解")
private val starts = mapOf("auto" to "按任务安排", "example_first" to "先看例子", "try_first" to "先自己试", "explain_first" to "先听讲解")
private val helps = mapOf("auto" to "按情况帮助", "one_hint" to "先给一个提示", "explain_when_stuck" to "卡住时再讲解")
private fun validStart(method: String, start: String) = when (method) {
    "practice_first", "feynman" -> start == "auto" || start == "try_first"
    "direct_answer", "full_explanation" -> start != "try_first"
    else -> true
}
private fun adaptiveSummary(config: JsonObject) = listOfNotNull(scenarios[config.lString("scenario")], methods[config.lString("method")],
    starts[config.lString("start").takeUnless { it == "auto" }], helps[config.lString("help").takeUnless { it == "auto" }]).joinToString(" · ")

@Composable
private fun RuleSource(value: JsonObject) {
    LearningFold("原话与依据") {
        value["source"]?.takeIf { it.isJsonObject }?.asJsonObject?.let {
            Text(if (it.lString("kind") == "conversation") "来源于学习对话中的反馈" else "来源于题目讨论中的反馈")
        }
        Text(value.lString("original_text").ifBlank { "来源原话已不可用。" })
        value.lString("reason").takeIf { it.isNotBlank() }?.let { Text(it) }
    }
}
@Composable
internal fun LearningAdaptive(api: SettingsApi) {
    val path = "/api/adaptive-learning"
    val load = learningLoad(api) { api.get(path).asJsonObject }
    var retry by remember { mutableStateOf<JsonObject?>(null) }
    LearningStatus(load)
    val data = load.data ?: return
    val rules = data.lObjects("rules")
    val drafts = data.lObjects("drafts")
    LaunchedEffect(data, load.readEpoch) { retry = null }
    val editable = !load.busy && retry == null
    fun save(body: JsonObject) {
        val attempt = body.deepCopy().apply {
            if (!has("request_key")) revisionBody(data).entrySet().forEach { (key, value) -> add(key, value) }
        }
        load.run {
            retry = attempt
            try {
                load.data = api.post("$path/changes", attempt).asJsonObject
            } catch (ex: GatewayHttpException) {
                if (ex.status in 400..499) retry = null
                if (ex.status == 409) {
                    load.data = api.get(path).asJsonObject
                    throw IllegalStateException("偏好已变化。已读取最新内容，请核对后再操作。")
                }
                throw ex
            }
            retry = null
            load.notice = "个人学习偏好已保存。"
        }
    }
    LearningSection("01", "待确认建议（${drafts.size}）") {
        if (drafts.isEmpty()) Text("暂无待确认建议")
        drafts.forEach { item -> key(item.lString("id")) {
            val config = item.lObject("configuration")
            Text(adaptiveSummary(config))
            item.lString("original_text").takeIf { it.isNotBlank() }?.let { Text(it) }
            RuleSource(item)
            if (rules.any { it.lObject("configuration").lString("scenario") == config.lString("scenario") }) Text("采纳后会替换这个情境的现有偏好。")
            Row {
                TextButton({ save(lPayload("action" to "accept", "candidate_id" to item.lString("id"))) }, enabled = editable) { Text("采纳") }
                TextButton({ save(lPayload("action" to "dismiss", "candidate_id" to item.lString("id"))) }, enabled = editable) { Text("忽略") }
            }
        } }
    }
    LearningSection("02", "已确认偏好（${rules.size}）") {
        if (rules.isEmpty()) Text("暂无已确认偏好")
        rules.forEach { rule -> key(rule.lString("id"), data.lString("revision")) {
            val original = rule.lObject("configuration")
            Text(adaptiveSummary(original) + if (!rule.lBool("enabled")) " · 已停用" else "")
            RuleSource(rule)
            LearningFold("编辑偏好") {
                var config by remember { mutableStateOf(original.deepCopy()) }
                var enabled by remember { mutableStateOf(rule.lBool("enabled")) }
                val dirty = enabled != rule.lBool("enabled") || config != original
                SettingsDirtyGuard(dirty)
                fun edit(field: String, value: String) {
                    config = config.deepCopy().apply {
                        addProperty(field, value)
                        if (!validStart(lString("method"), lString("start"))) addProperty("start", "auto")
                    }
                }
                val active = editable
                LearningChoice("适用情境", config.lString("scenario"), scenarios, active) { edit("scenario", it) }
                LearningChoice("学习方式", config.lString("method"), methods, active) { edit("method", it) }
                LearningChoice("如何开始", config.lString("start"), starts.filterKeys { validStart(config.lString("method"), it) }, active) { edit("start", it) }
                LearningChoice("需要帮助时", config.lString("help"), helps, active) { edit("help", it) }
                val unavailable = rule.get("source")?.isJsonObject != true && !rule.lBool("enabled")
                LearningToggle("启用这条偏好", enabled, active && !unavailable) { enabled = it }
                if (unavailable) Text("来源原话已不可用，这条偏好保持停用。")
                TextButton({ save(lPayload("action" to "edit", "rule_id" to rule.lString("id")).apply {
                    addProperty("enabled", enabled); add("configuration", config)
                }) }, enabled = active && dirty) { Text("保存偏好") }
            }
            TextButton({ save(lPayload("action" to "remove", "rule_id" to rule.lString("id"))) }, enabled = editable) { Text("删除偏好") }
        } }
    }
    val ignored = data.lObjects("ignored")
    if (ignored.isNotEmpty()) LearningFold("已忽略建议（${ignored.size}）") {
        ignored.forEach { item ->
            Text(adaptiveSummary(item.lObject("configuration")))
            RuleSource(item)
            TextButton({ save(lPayload("action" to "reconsider", "candidate_id" to item.lString("id"))) }, enabled = editable) { Text("重新考虑") }
        }
    }
    val history = data.lObjects("history")
    if (history.isNotEmpty()) LearningFold("偏好历史（${history.size}）") {
        history.forEach { item ->
            val version = item.lString("revision")
            Text(if (version == "0") "初始状态" else syncDate(item.lString("created_at")))
            val previous = item.lObjects("rules")
            if (previous.isEmpty()) Text("尚无个人偏好")
            previous.forEach { Text(adaptiveSummary(it.lObject("configuration")) + if (it.lBool("enabled")) "" else " · 已停用") }
            TextButton({ save(lPayload("action" to "restore").apply { add("version", item["revision"]) }) },
                enabled = editable && version != data.lString("revision")) { Text("恢复这份偏好") }
        }
    }
    retry?.takeIf { load.error.isNotBlank() }?.let { attempt ->
        TextButton({ save(attempt) }, enabled = !load.busy) { Text("重试保存") }
    }
}
