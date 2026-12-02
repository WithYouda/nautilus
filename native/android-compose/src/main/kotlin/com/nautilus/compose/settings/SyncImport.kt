package com.nautilus.compose.settings

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogProperties
import com.google.gson.JsonObject
import com.nautilus.compose.ports.*

@Composable
internal fun SyncImport(api: SettingsApi, control: HostAppControlPort, files: HostFilePort, back: () -> Unit) {
    val path = "/api/initial-import"
    val load = learningLoad(api) { api.get(path).asJsonObject }
    var review by remember { mutableStateOf<JsonObject?>(null) }
    var stageOpen by remember { mutableStateOf(false) }
    var restartToken by remember { mutableStateOf("") }
    val status = load.data
    if (!stageOpen) LearningStatus(load)
    if (status == null) return
    val allowed = status.lBool("can_import") && status.lBool("available")
    if (!allowed) {
        Text(when {
            !status.lBool("available") -> "此设备暂不支持导入。"
            status.lString("reason") == "initial_import_target_drafts" -> "请先处理此设备尚未发送的草稿。"
            else -> "此设备已有内容或设置，无法直接导入。"
        })
        return
    }
    fun restart(token: String) {
        val bridge = control as? SettingsTransferHost
        if (bridge == null) control.restartRuntime()
        else if (!bridge.restartForImport(token)) load.notice = "导入已确认，请重新打开应用。"
    }
    fun cancelStage() {
        if (load.busy || restartToken.isNotEmpty()) return
        load.run {
            api.delete(path)
            review = null
            stageOpen = false
            back()
        }
    }
    Text("选择从电脑导出的学海无涯数据文件。")
    Button({
        load.run {
            files.select(FileKind.Document) { file ->
                stageOpen = true
                review = api.upload("$path/preview", file).asJsonObject
            }
        }
    }, enabled = !load.busy) { Text("选择文件") }
    if (stageOpen) AlertDialog(
        onDismissRequest = ::cancelStage,
        properties = DialogProperties(dismissOnBackPress = !load.busy && restartToken.isEmpty(), dismissOnClickOutside = false),
        title = { Text("导入学习数据") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                when {
                    restartToken.isNotEmpty() -> Text("导入已确认，重新打开应用后生效。")
                    review != null -> {
                        val r = checkNotNull(review)
                        Text("${r.lString("conversations")} 个对话 · ${r.lString("messages")} 条消息")
                        Text("${r.lString("originals")} 份原件 · ${r.lString("material_versions")} 个资料版本")
                        Text("${r.lString("plans")} 个计划 · ${r.lString("settings")} 组设置")
                        Text("导入后，请在本机重新填写密钥并授权文件夹。")
                    }
                    load.busy -> Text("正在检查文件…")
                }
                if (load.error.isNotBlank()) Text(load.error, color = MaterialTheme.colorScheme.error)
                if (load.notice.isNotBlank()) Text(load.notice)
            }
        },
        confirmButton = {
            val r = review
            if (restartToken.isNotEmpty()) TextButton({ restart(restartToken) }) { Text("重新打开应用") }
            else if (r != null) TextButton({
                load.run {
                    val token = api.post("$path/confirm", lPayload("digest" to r.lString("digest"))).asJsonObject.lString("restart_token")
                    require(token.matches(Regex("[a-f0-9]{32}"))) { "请重新打开应用，查看导入结果。" }
                    restartToken = token
                    restart(token)
                }
            }, enabled = !load.busy) { Text("确认导入") }
        },
        dismissButton = {
            if (restartToken.isEmpty()) TextButton(::cancelStage, enabled = !load.busy) { Text(if (review == null) "返回" else "取消导入") }
        },
    )
}
