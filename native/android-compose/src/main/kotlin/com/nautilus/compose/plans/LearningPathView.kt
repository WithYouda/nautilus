package com.nautilus.compose.plans

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.room.*

@Composable internal fun LearningPathView(api: PlansApi, plan: String, state: JsonObject, writable: Boolean,
    open: OpenRoom, record: (String) -> Unit) {
    var refresh by remember { mutableIntStateOf(0) }
    Loaded(plan, refresh, load = { api.read("plans", plan, "path") }) { path ->
        val versions = (path.rows("versions") + path.rows("drafts")).filter { it["content_available"]?.asBoolean == true }
        var versionId by remember { mutableStateOf(path.stringOrNull("adopted_version_id") ?: versions.firstOrNull()?.id) }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            versions.forEach { v -> FilterChip(versionId == v.id, { versionId = v.id }, { Text(v.text("title")) }) }
        }
        val version = versions.find { it.id == versionId }
        if (version == null) Text("还没有可查看的路径。")
        else key(version.id) {
            val adopted = version.id == path.text("adopted_version_id")
            val editable = adopted && writable && path.text("status") == "active"
            val nodes = version.rows("nodes")
            val action = rememberAction()
            var selected by remember { mutableStateOf(if (adopted) path.text("current_node_id") else version.text("current_node_id")) }
            Text(if (adopted) "当前路线" else if (path.rows("drafts").any { it.id == version.id }) "候选路线" else "历史路线",
                style = MaterialTheme.typography.titleMedium)
            nodes.forEach { node ->
                val tasks = node.strings("action_ids").mapNotNull { id -> state.rows("actions").find { it.id == id && it["deleted"]?.asBoolean != true } }
                Paper(Modifier.fillMaxWidth().clickable { selected = node.id }, selected == node.id) {
                    Text(node.text("title"), style = MaterialTheme.typography.titleMedium)
                    if (adopted && node.id == path.text("current_node_id")) Badge("当前位置")
                    Text("${tasks.count { it.text("status") == "completed" }} / ${tasks.size} 项任务已完成")
                    val next = version.rows("edges").filter { it.text("source") == node.id }.mapNotNull { edge ->
                        nodes.find { it.id == edge.text("target") }?.text("title")
                    }
                    if (next.isNotEmpty()) Text("下一阶段 · " + next.joinToString("、"))
                    if (selected == node.id) {
                        if (editable && node.id != path.text("current_node_id")) TextButton({ action.run {
                            api.post("plans", plan, "path","position", body = fields("version_id" to version.id,"node_id" to node.id,
                                "request_key" to requestId()).apply { add("expected_revision",path["revision"]) })
                            refresh++
                        } }, enabled = !action.busy) { Text("设为当前位置") }
                        tasks.forEach { task ->
                            Text(task.text("title"))
                            state.rows("delegations").filter { it.text("action_id") == task.id }.forEach { d ->
                                Row {
                                    if (editable && task.text("status") == "open" && d.text("status") in listOf("ready","active")) {
                                        TextButton({ action.run {
                                            val result = api.post("plans",plan,"path","start",body = fields("version_id" to version.id,
                                                "node_id" to node.id, "delegation_id" to d.id, "request_key" to requestId()).apply {
                                                add("expected_revision", path["revision"]); add("expected_action_version", task["version"])
                                                addProperty("use_checkpoint", version.obj("checkpoint")?.get("available")?.asBoolean != false)
                                            })
                                            api.openSession(result.text("session_id"), open, result.obj("path_anchor")?.stringOrNull("conversation_id"))
                                        } }, enabled = !action.busy) { Text(if (d.text("status") == "active") "继续学习" else "开始学习") }
                                    }
                                    TextButton({ record(d.id) }) { Text("查看记录") }
                                }
                            }
                        }
                    }
                }
            }
            if (action.error.isNotEmpty()) Text(action.error)
        }
    }
}
