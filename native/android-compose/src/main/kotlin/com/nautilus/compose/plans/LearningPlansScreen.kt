package com.nautilus.compose.plans

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.MenuBook
import androidx.compose.ui.graphics.Color
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.room.*
import com.nautilus.compose.theme.LocalNautilusColors

@Composable internal fun PageHeading(title: String, action: @Composable () -> Unit = {}) {
    val c = LocalNautilusColors.current
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text("/", color = c.red, style = MaterialTheme.typography.headlineMedium, fontWeight = FontWeight.Bold)
        Text(title, Modifier.weight(1f).padding(start = 8.dp), style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
        action()
    }
}

@Composable internal fun Paper(modifier: Modifier = Modifier, selected: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    val c = LocalNautilusColors.current
    Surface(modifier, shape = RoundedCornerShape(14.dp), color = if (selected) c.surface else c.card,
        contentColor = c.ink, border = BorderStroke(1.dp, if (selected) c.blue else c.line)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
    }
}
@Composable internal fun Badge(label: String) {
    val c = LocalNautilusColors.current
    Text(label, Modifier.background(c.surface, RoundedCornerShape(20.dp)).padding(horizontal = 9.dp, vertical = 3.dp),
        color = c.blue, style = MaterialTheme.typography.labelMedium)
}
@Composable internal fun Choices(labels: List<String>, selected: String, select: (String) -> Unit) {
    val c = LocalNautilusColors.current
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        labels.forEach { label ->
            FilterChip(selected == label, { select(label) }, { Text(label) }, shape = RoundedCornerShape(100.dp),
                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = c.blue, selectedLabelColor = c.bg, labelColor = c.ink))
        }
    }
}
@Composable private fun ProgressBar(tasks: List<JsonObject>) {
    val p = progress(tasks)
    val c = LocalNautilusColors.current
    Text("${p.completed} / ${p.total} · ${p.percent}%", color = c.inkSecondary, style = MaterialTheme.typography.labelMedium)
    LinearProgressIndicator(progress = { p.percent / 100f }, modifier = Modifier.fillMaxWidth(), color = c.blue, trackColor = c.line)
}

@Composable
fun LearningPlansScreen(
    gateway: GatewayRuntimeClient,
    initialPlanId: String? = null,
    initialActionId: String? = null,
    onOpenRoom: (conversationId: String?, title: String?, scope: String, targetId: String?, newConversation: Boolean) -> Unit,
    onOpenRecord: (delegationId: String) -> Unit,
    modifier: Modifier = Modifier,
    onOpenSession: (String, String?, JsonObject?) -> Unit = { id, title, _ ->
        onOpenRoom(id, title, "independent", null, false)
    },
) {
    val api = remember(gateway) { PlansApi(gateway) }
    var revision by remember { mutableIntStateOf(0) }
    var selection by rememberSaveable(initialPlanId, initialActionId) { mutableStateOf(initialPlanId) }
    var dialog by rememberSaveable { mutableStateOf("") }
    var segment by rememberSaveable(initialPlanId, initialActionId) { mutableStateOf("任务") }
    val c = LocalNautilusColors.current
    Column(modifier.fillMaxSize().background(c.bg).verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Loaded(api, revision, load = { api.read("state") }) { state ->
            val plans = state.rows("plans")
            val selectedId = selection ?: state.rows("action_links").find { it.text("action_id") == initialActionId }?.text("plan_id") ?: plans.firstOrNull()?.id
            PageHeading("学习计划") { CreatePlanButton("+ 新建计划") { dialog = "新建计划" } }
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (plan in plans) {
                    Paper(Modifier.width(174.dp).clickable { selection = plan.id }, plan.id == selectedId) {
                        Text(plan.text("title"), fontWeight = FontWeight.Bold)
                        ProgressBar(planTasks(state, plan.id))
                    }
                }
            }
            val plan = plans.find { it.id == selectedId }
            val goal = state.rows("goals").find { it.id == plan?.text("goal_id") }
            if (plans.isEmpty()) Surface(Modifier.fillMaxWidth(), shape = RoundedCornerShape(10.dp), color = c.cardElevated,
                border = BorderStroke(1.dp,c.line)) {
                Column(Modifier.fillMaxWidth().padding(vertical = 30.dp), horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Icon(Icons.Outlined.MenuBook, null, tint = c.blue)
                    Text("从一个小计划开始", color = c.ink, style = MaterialTheme.typography.titleMedium)
                    CreatePlanButton("创建学习计划") { dialog = "新建计划" }
                }
            } else if (plan == null) Text("请选择一个可查看的计划。")
            if (plan != null) key(plan.id) {
                val tasks = planTasks(state, plan.id)
                val writable = plan.text("status") == "active" && goal?.text("status") !in goalActions.keys
                Paper(Modifier.fillMaxWidth()) {
                    Badge(goalLabel((goal ?: plan).text("status")))
                    Text((goal ?: plan).text("title"), style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
                    (goal ?: plan).text("description").takeIf { it.isNotEmpty() }?.let { Text(it) }
                    ProgressBar(tasks)
                    if (goal != null) TextButton({ dialog = "调整目标状态" }) { Text("调整目标状态") }
                }
                var utility by rememberSaveable { mutableStateOf("") }
                Row { for (label in listOf("计划模型", "自动复盘")) TextButton({ utility = if (utility == label) "" else label }) {
                    Text(label + if (utility == label) " ▴" else " ▾")
                } }
                when (utility) {
                    "计划模型" -> ModelPanel(api, "plan", plan.id)
                    "自动复盘" -> CoachPanel(api, plan.id)
                }
                Choices(listOf("任务", "路径图", "近期安排"), segment) { segment = it }
                when (segment) {
                    "路径图" -> LearningPathView(api, plan.id, state, writable, onOpenSession, onOpenRecord)
                    "近期安排" -> PlanCommitmentsView(api, plan.id, state, writable, onOpenSession, onOpenRecord) { revision++ }
                    else -> {
                        if (writable) Row {
                            TextButton({ dialog = "新增任务" }) { Text("+ 新增任务") }
                            TextButton({ dialog = "计划整理" }) { Text("计划整理") }
                        }
                        if (tasks.isEmpty()) Text("还没有任务。")
                        tasks.forEach { task -> key(task.id) {
                            TaskCard(api, state, task, writable, task.id == initialActionId, onOpenSession, onOpenRecord)
                        } }
                    }
                }
            }
            if (dialog.isNotEmpty()) PlanDialog(dialog, api, state, plan, goal, { dialog = "" }) { newPlan ->
                dialog = ""
                if (newPlan != null) selection = newPlan
                revision++
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable private fun TaskCard(api: PlansApi, state: JsonObject, task: JsonObject, writable: Boolean,
    focus: Boolean, open: OpenRoom, record: (String) -> Unit) {
    val bring = remember { BringIntoViewRequester() }
    LaunchedEffect(focus) { if (focus) bring.bringIntoView() }
    val action = rememberAction()
    val sessions = state.rows("sessions").filter { it.text("action_id") == task.id }
    Paper(Modifier.fillMaxWidth().bringIntoViewRequester(bring), selected = focus) {
        Text(task.text("title"), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
        Badge(when {
            task.text("status") == "completed" -> "已完成"
            !writable -> "未完成"
            sessions.any { it.text("status") == "running" } -> "正在学习"
            sessions.isNotEmpty() -> "待继续"
            else -> "已保存"
        })
        state.rows("delegations").filter { it.text("action_id") == task.id }.forEach { d ->
            Text(d.text("behavior"))
            Row {
                if (writable && task.text("status") == "open" && d.text("status") in listOf("active","ready"))
                    TextButton({ action.run { api.start(d.id, open) } }, enabled = !action.busy) {
                        Text(if (d.text("status") == "ready") "开始学习" else "继续学习")
                    }
                TextButton({ record(d.id) }) { Text("查看记录") }
            }
        }
        if (action.error.isNotEmpty()) Text(action.error)
        var expanded by rememberSaveable { mutableStateOf(false) }
        TextButton({ expanded = !expanded }) { Text(if (expanded) "任务模型 ▴" else "任务模型 ▾") }
        if (expanded) ModelPanel(api, "task", task.id)
    }
}


@Composable private fun CreatePlanButton(label: String, click: () -> Unit) {
    val night = LocalNautilusColors.current.bg != Color.White
    Button(click, shape = RoundedCornerShape(9.dp), colors = ButtonDefaults.buttonColors(
        containerColor = if (night) Color(0xFFFF8A76) else Color(0xFFA02C18),
        contentColor = if (night) Color(0xFF0F1722) else Color.White)) { Text(label) }
}
