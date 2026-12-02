package com.nautilus.compose.room

import androidx.compose.animation.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.*
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayHttpException
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.*

@Composable internal fun StudyQuestionDock(state: RoomState,composer: @Composable (Boolean) -> Unit) {
    val gateway = LocalGateway.current
    val api = remember(gateway) { StudyRoomTools(gateway) }
    var question by remember(state.id,state.runId) { mutableStateOf<JsonObject?>(null) }
    var disconnected by remember(state.id,state.runId) { mutableStateOf(false) }
    val resolved = remember(state.id,state.runId) { mutableSetOf<String>() }
    LaunchedEffect(state.id,state.runId,state.busy) {
        val id = state.id ?: return@LaunchedEffect
        if (!state.busy || state.runId == null) return@LaunchedEffect
        while (isActive) {
            try {
                question = api.questions(id).firstOrNull { it.stringOrNull("run_id") == state.runId && it.stringOrNull("id") !in resolved }
                disconnected = false
            } catch (e: CancellationException) { throw e } catch (_: Exception) { disconnected = true }
            delay(1000)
        }
    }
    val pending = question.takeIf { state.busy && state.runId != null }
    if (disconnected && state.busy) Text("暂时无法读取提问，正在重连…",color = LocalNautilusColors.current.muted)
    AnimatedContent(pending,transitionSpec = {
        (slideInVertically { it } + fadeIn()) togetherWith (slideOutVertically { if (targetState == null) -it else it } + fadeOut())
    },contentKey = { it?.stringOrNull("id") },label = "提问") { item ->
        if (item == null) composer(pending == null) else QuestionCard(item,api) { id ->
            resolved.add(id)
            if (question?.stringOrNull("id") == id) question = null
        }
    }
}

@Composable private fun QuestionCard(item: JsonObject,api: StudyRoomTools,done: (String) -> Unit) {
    val c = LocalNautilusColors.current; val scope = rememberCoroutineScope()
    val id = item["id"].asString
    var text by remember(id) { mutableStateOf("") }
    var choices by remember(id) { mutableStateOf(emptyList<String>()) }
    var sending by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf(false) }
    fun submit(selected: List<String>,cancel: Boolean = false) {
        if (sending || (!cancel && text.isBlank() && selected.isEmpty())) return
        sending = true
        scope.launch {
            try {
                if (cancel) api.gateway.exchange("study-questions",id,method = "DELETE") else api.answer(id,selected,text)
                done(id)
            } catch (e: CancellationException) { throw e } catch (e: Exception) {
                if (e is GatewayHttpException && e.status == 404) done(id) else { error = true; sending = false }
            }
        }
    }
    Column(Modifier.fillMaxWidth().background(c.card,RoundedCornerShape(14.dp)).border(1.dp,c.line,RoundedCornerShape(14.dp))
        .heightIn(max = 400.dp).verticalScroll(rememberScrollState()).padding(12.dp)) {
        val question = item["question"].asString.split('\n',limit = 2)
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(question.first(),Modifier.weight(1f),color = c.ink)
            TextButton({ submit(emptyList(),true) },enabled = !sending) { Text("取消提问") }
        }
        question.getOrNull(1)?.let { Text(it,color = c.inkSecondary) }
        item.strings("options").forEach { option ->
            val selected = option in choices
            OutlinedButton({
                if (item.stringOrNull("mode") == "multiple") choices = if (selected) choices-option else choices+option
                else submit(listOf(option))
            },Modifier.fillMaxWidth(),enabled = !sending) { Text((if (selected) "✓ " else "")+option) }
        }
        if (error) Text("回答未送达，请重试。",color = c.red)
        Row(Modifier.fillMaxWidth().background(c.surface,RoundedCornerShape(12.dp)).padding(6.dp),verticalAlignment = Alignment.CenterVertically) {
            BasicTextField(text,{ if (it.length <= 4000) text = it },Modifier.weight(1f).semantics { contentDescription = "自己输入回答" },
                readOnly = sending,textStyle = TextStyle(color = c.ink,fontSize = 16.sp),maxLines = 4,decorationBox = {
                    Box { if (text.isEmpty()) Text("自己输入回答…",color = c.muted); it() }
                })
            CompactAction(Icons.Default.ArrowUpward,"发送回答",!sending && (choices.isNotEmpty() || text.isNotBlank())) { submit(choices) }
        }
    }
}
