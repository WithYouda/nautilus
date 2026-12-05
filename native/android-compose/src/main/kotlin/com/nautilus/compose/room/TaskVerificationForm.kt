package com.nautilus.compose.room

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.plans.*
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope

internal fun verificationForRoom(brief: JsonObject, item: JsonObject): Boolean =
    brief.stringOrNull("action_id") != null && brief.stringOrNull("delegation_id") != null &&
        listOf("action_id", "delegation_id", "session_id").all { brief.stringOrNull(it) == item.stringOrNull(it) }

private data class VerificationDraft(val responses: Map<String, String> = emptyMap(), val material: String = "",
    val work: String = "", val independent: Boolean = false, val editing: Boolean = false) {
    fun payload(key: String) = fields("material" to material, "learner_work" to work, "request_key" to key,
        "evidence_condition" to if (independent) "independent" else "with_materials").apply {
        add("responses", JsonObject().also { answers -> responses.forEach { (id, answer) -> answers.addProperty(id, answer) } })
    }
}

private suspend fun GatewayRuntimeClient.verificationRequest(vararg path: String, data: JsonObject) =
    exchange("learning", "verifications", *path, method = "POST", json = data, readTimeoutSeconds = 180).asJsonObject

@Composable internal fun TaskVerificationForm(gateway: GatewayRuntimeClient, brief: JsonObject, form: PageAction, onExit: () -> Unit) {
    val delegation = brief.text("delegation_id")
    val session = brief.stringOrNull("session_id")
    val history = brief["history_only"]?.asBoolean == true
    Loaded(delegation, session, load = {
        coroutineScope {
            val completion = async { gateway.exchange("learning", "delegations", delegation, "completion") }
            val attempts = gateway.exchange("learning", "verifications").asJsonArray.map { it.asJsonObject }
                .filter { verificationForRoom(brief, it) }
            attempts to completion.await().isJsonObject
        }
    }) { (initial, completionRecorded) ->
        var attempts by remember { mutableStateOf(initial) }
        val passed = attempts.firstOrNull { it.text("status") == "passed" }
        var mode by remember { mutableStateOf((passed ?: attempts.firstOrNull())?.text("mode") ?: "ai_challenge") }
        val verification = attempts.firstOrNull { it.text("mode") == mode && it["content_purged"]?.asBoolean != true }
        val canChange = !history && !completionRecorded && passed == null
        val drafts = remember { mutableStateMapOf<String, VerificationDraft>() }
        fun update(item: JsonObject) {
            attempts = listOf(item) + attempts.filterNot { it.id == item.id }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            for ((id, label) in listOf("ai_challenge" to "AI 出题验证", "user_material" to "提交我的材料")) {
                if (canChange || attempts.any { it.text("mode") == id }) {
                    FilterChip(mode == id, { mode = id }, { Text(label) }, enabled = !form.busy)
                }
            }
        }
        if (verification == null) {
            val cleared = attempts.any { it.text("mode") == mode }
            if (cleared) Text("本次验证内容已清除。")
            if (canChange) {
                val startKey = remember(mode) { requestId() }
                Button({ form.run {
                    update(gateway.verificationRequest(data = fields("action_id" to brief.text("action_id"),
                        "delegation_id" to delegation, "session_id" to session, "mode" to mode, "request_key" to startKey)))
                } }, enabled = !form.busy) { Text(if (cleared) "重新准备验证" else "开始验证") }
            } else if (!cleared) Text(if (completionRecorded) "本次执行已记录完成。" else "本次学习尚无验证记录。")
            return@Loaded
        }
        key(verification.id) {
            val checkId = verification.id
            val submission = verification.stringOrNull("latest_submission_id")
            val evaluation = verification.obj("evaluation")
            val draft = drafts[checkId] ?: VerificationDraft()
            val answering = canChange && (submission == null || draft.editing)
            val challenge = verification.obj("challenge")
            val questions = challenge?.rows("questions").orEmpty()
            challenge?.stringOrNull("instructions")?.takeIf(String::isNotBlank)?.let { Text(it) }

            suspend fun evaluate(submissionId: String) {
                update(gateway.verificationRequest(checkId, "evaluate",
                    data = fields("submission_id" to submissionId, "request_key" to requestId())))
            }

            if (answering) {
                if (mode == "ai_challenge") {
                    val browser = LocalBrowser.current
                    questions.forEachIndexed { index, q ->
                        Text("第 ${index + 1} 题", fontWeight = FontWeight.SemiBold)
                        ThoughtMarkdown(q.text("prompt"))
                        q.strings("source_urls").forEach { url ->
                            if (url.startsWith("https://") || url.startsWith("http://")) {
                                TextButton({ browser.openExternal(url) }) { Text(url) }
                            }
                        }
                        FormInput("我的作答", draft.responses[q.id].orEmpty()) {
                            drafts[checkId] = draft.copy(responses = draft.responses + (q.id to it))
                        }
                    }
                } else {
                    FormInput("题目、参考资料或标准答案（可选）", draft.material) { drafts[checkId] = draft.copy(material = it) }
                    TaskTextFile(form) { _, text -> drafts[checkId] = draft.copy(material = text) }
                    FormInput("我的过程、理解或项目结果", draft.work) { drafts[checkId] = draft.copy(work = it) }
                }
                TaskCheck("本次作答由我独立完成，未查阅答案、资料或接受提示。", draft.independent, !form.busy) {
                    drafts[checkId] = draft.copy(independent = it)
                }
                val valid = if (mode == "ai_challenge") questions.isNotEmpty() && questions.all { !draft.responses[it.id].isNullOrBlank() }
                    else draft.work.isNotBlank() || draft.material.isNotBlank()
                val submissionKey = remember(draft) { requestId() }
                Button({ form.run {
                    val saved = gateway.verificationRequest(checkId, "submit", data = draft.payload(submissionKey))
                    update(saved)
                    drafts[checkId] = draft.copy(editing = false)
                    evaluate(saved.text("latest_submission_id"))
                } }, enabled = valid && !form.busy) { Text("保存作答并验证") }
            } else if (submission != null) {
                Loaded(checkId, submission, evaluation?.stringOrNull("id"), evaluation?.text("status"), load = {
                    gateway.exchange("learning", "verifications", checkId, query = mapOf("submission_id" to submission)).asJsonObject
                }) { review ->
                    val content = review.obj("content")
                    questions.forEachIndexed { index, q ->
                        Text("第 ${index + 1} 题", fontWeight = FontWeight.SemiBold)
                        ThoughtMarkdown(q.text("prompt"))
                        content?.obj("responses")?.stringOrNull(q.id)?.let { Text(it) }
                        review.obj("result")?.rows("question_feedback")?.firstOrNull { it.text("question_id") == q.id }
                            ?.stringOrNull("feedback")?.let { ThoughtMarkdown(it) }
                    }
                    content?.stringOrNull("material")?.takeIf(String::isNotBlank)?.let { Text(it) }
                    content?.stringOrNull("learner_work")?.takeIf(String::isNotBlank)?.let { Text(it) }
                    review.obj("result")?.let { result ->
                        result.stringOrNull("feedback")?.let { ThoughtMarkdown(it) }
                        result.stringOrNull("next_step")?.let { ThoughtMarkdown(it) }
                    }
                }
                if (canChange) {
                    if (evaluation?.text("status") != "succeeded") {
                        Text(evaluation?.stringOrNull("message") ?: "作答已保存。")
                        TextButton({ form.run { evaluate(submission) } }, enabled = !form.busy) { Text("重试已保存的作答") }
                    }
                    TextButton({ drafts[checkId] = draft.copy(editing = true, independent = false) }, enabled = !form.busy) {
                        Text("重新作答")
                    }
                    if (evaluation != null && evaluation.text("status") == "succeeded" &&
                        verification.obj("result")?.get("passed")?.asBoolean == true && verification["stop_condition_met"]?.asBoolean == true) {
                        var stop by remember(submission, evaluation.id) { mutableStateOf(false) }
                        TaskCheck("我已核对结果，并确认满足停止条件：" + verification.text("stop_conditions"), stop, !form.busy) { stop = it }
                        Button({ form.run {
                            val result = gateway.verificationRequest(checkId, "confirm", data = fields(
                                "submission_id" to submission, "evaluation_id" to evaluation.id
                            ).apply { addProperty("stop_condition_confirmed", true) })
                            update(result)
                            if (result.text("status") == "passed") onExit()
                        } }, enabled = stop && !form.busy) { Text("确认完成本次委托") }
                    }
                }
            } else Text("尚未提交作答。")
            if (completionRecorded || passed != null) Text("本次委托已完成。")
        }
    }
}
