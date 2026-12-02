package com.nautilus.compose.library

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.plans.*
import com.nautilus.compose.room.*

@Composable internal fun RecordDetailScreen(api: LibraryApi, id: String, label: String?, open: OpenRoom, back: () -> Unit) {
    BackHandler(onBack = back)
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()),verticalArrangement = Arrangement.spacedBy(10.dp)) {
        PageHeading("记录详情") { TextButton(back) { Text("返回") } }
        Loaded(id,load = { api.read("records",id) }) { detail ->
            val row = detail.getAsJsonObject("record")
            val brief = detail.obj("brief")
            val sessions = detail.rows("sessions")
            val checks = detail.rows("verifications")
            val action = rememberAction()
            Paper(Modifier.fillMaxWidth()) {
                Text(row.text("title"),style = MaterialTheme.typography.titleLarge)
                Badge(label ?: recordLabel(row,emptySet(),emptySet()))
                brief?.let { Text(it.text("outcome_behavior")); Text(it.text("stop_conditions")) }
                Text("${sessions.size} 次学习 · ${checks.size} 次验证")
                row.stringOrNull("session_id")?.let { session ->
                    Loaded(session,load = { api.read("sessions",session,"room") }) { room ->
                        val conversation = room.stringOrNull("conversation_id")
                        if (conversation != null) TextButton({ open(conversation,row.text("title"),"independent",null,false) }) { Text("查看原学习对话") }
                    }
                }
                if (brief?.get("history_only")?.asBoolean != true && row.text("status") in listOf("ready","active")) {
                    val plans = remember(api) { PlansApi(api.gateway) }
                    TextButton({ action.run { plans.start(id,open) } }, enabled = !action.busy) { Text(if (sessions.isEmpty()) "开始学习" else "继续学习") }
                }
                if (action.error.isNotEmpty()) Text(action.error)
            }
            Text("验证与作答",style = MaterialTheme.typography.titleMedium)
            if (checks.isEmpty()) Text("尚无验证记录。")
            var selected by rememberSaveable(id) { mutableStateOf<String?>(null) }
            checks.forEachIndexed { index, check ->
                Paper(Modifier.fillMaxWidth()) {
                    val purged = check.stringOrNull("purged_at") != null
                    TextButton({ selected = if (selected == check.id) null else check.id },enabled = !purged) {
                        Text("验证 ${checks.size - index} · " + if (purged) "内容已清除" else if (check.text("mode") == "ai_challenge") "AI 出题" else "提交材料")
                    }
                    if (selected == check.id && !purged) VerificationHistory(api,check.id)
                }
            }
            if (sessions.isNotEmpty()) {
                Text("学习进度",style = MaterialTheme.typography.titleMedium)
                sessions.forEach { session ->
                    Text("${session.text("started_at")} · " + if (session.text("status") == "running") "正在学习" else "本次学习已结束")
                }
            }
        }
    }
}

@Composable private fun VerificationHistory(api: LibraryApi, id: String) {
    var submission by rememberSaveable(id) { mutableStateOf<String?>(null) }
    var evaluation by rememberSaveable(id) { mutableStateOf<String?>(null) }
    Loaded(id,submission,evaluation,load = {
        api.read("verifications",id,query = listOfNotNull(submission?.let { "submission_id" to it },evaluation?.let { "evaluation_id" to it }).toMap())
    }) { detail ->
        val attempts = detail.rows("submissions")
        if (attempts.isEmpty()) Text("还没有提交作答。")
        Row(Modifier.horizontalScroll(rememberScrollState())) {
            attempts.forEachIndexed { index, item -> FilterChip(item.id == detail.text("selected_submission_id"), {
                submission = item.id; evaluation = null
            }, { Text("作答 ${attempts.size - index}") }) }
        }
        detail.obj("content")?.let { content ->
            content.stringOrNull("material")?.let { Text(it) }
            content.stringOrNull("learner_work")?.let { Text(it) }
        }
        val evaluations = detail.rows("evaluations")
        if (evaluations.size > 1) Row(Modifier.horizontalScroll(rememberScrollState())) {
            evaluations.forEachIndexed { i, item ->
                FilterChip(item.id == detail.text("selected_evaluation_id"), { evaluation = item.id }, { Text("评估 ${evaluations.size-i}") })
            }
        }
        detail.obj("result")?.stringOrNull("feedback")?.let { Text(it) }
        val questions = detail.obj("verification")?.obj("challenge")?.rows("questions").orEmpty()
        questions.forEach { q ->
            Text(q.stringOrNull("prompt") ?: q.text("text"),style = MaterialTheme.typography.titleSmall)
            detail.obj("content")?.obj("responses")?.stringOrNull(q.id)?.let { Text(it) }
            val feedback = detail.obj("result")?.rows("question_feedback")?.find { it.text("question_id") == q.id }
            feedback?.let {
                Text(it.text("feedback"))
                val sub = detail.stringOrNull("selected_submission_id")
                val ev = detail.stringOrNull("selected_evaluation_id")
                if (sub != null && ev != null) PracticeAction(api,id,sub,ev,q.id)
            }
        }
    }
}

@Composable private fun PracticeAction(api: LibraryApi, verification: String, submission: String, evaluation: String, question: String) {
    var visible by rememberSaveable { mutableStateOf(false) }
    TextButton({ visible = !visible }) { Text(if (visible) "收起补练" else "练习这道题") }
    if (!visible) return
    val refs = mapOf("submission_id" to submission,"evaluation_id" to evaluation,"question_id" to question)
    var revision by remember { mutableIntStateOf(0) }
    Loaded(refs,revision,load = {
        api.gateway.exchange("learning","verifications",verification,"practices",query = refs).asJsonArray.map { it.asJsonObject }
    }) { items ->
        val practice = items.firstOrNull { it.text("operation") == "exercise" && it.text("status") in listOf("running","ready","started") && it["available"]?.asBoolean != false }
        val action = rememberAction()
        val token = remember { requestId() }
        if (practice == null) Button({ action.run {
            api.post("verifications",verification,"practices",body = fields(*refs.toList().toTypedArray(),"request_key" to token,
                "operation" to "exercise","requested_kind" to "redo"))
            revision++
        } }, enabled = !action.busy) { Text("生成补练") } else {
            practice.obj("content")?.obj("exercise")?.stringOrNull("prompt")?.let { Text(it) }
            when (practice.text("status")) {
                "running" -> { Text("正在准备练习…"); LaunchedEffect(practice.id) { kotlinx.coroutines.delay(1500); revision++ } }
                "ready" -> TextButton({ action.run {
                    api.post("practices",practice.id,"choice",body = fields("choice" to "start")); revision++
                } }, enabled = !action.busy) { Text("开始练习") }
                "started" -> {
                    var answer by rememberSaveable { mutableStateOf("") }
                    var condition by rememberSaveable { mutableStateOf("") }
                    practice.rows("attempts").forEach { it.stringOrNull("answer")?.let { text -> Text(text) } }
                    FormInput("我的作答",answer) { answer = it }
                    Choices(listOf("独立作答","参考了资料"),condition) { condition = it }
                    val key = remember(answer,condition) { requestId() }
                    Button({ action.run {
                        api.post("practices",practice.id,"attempts",body = fields("answer" to answer,"request_key" to key,
                            "evidence_condition" to if (condition == "独立作答") "independent" else "with_materials"))
                        revision++
                    } }, enabled = !action.busy && answer.isNotBlank() && condition.isNotEmpty()) { Text("保存作答") }
                }
            }
        }
        if (action.error.isNotEmpty()) Text(action.error)
    }
}
