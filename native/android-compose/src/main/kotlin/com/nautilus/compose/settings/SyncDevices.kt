package com.nautilus.compose.settings

import android.graphics.Bitmap
import android.net.Uri
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.ports.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay

interface SettingsTransferHost {
    fun restartForImport(token: String): Boolean
    suspend fun decodePairingQr(file: PickedFile): String? = null
    suspend fun pairingQrImage(code: String): Bitmap? = null
}

internal data class PairingStatus(
    val available: Boolean, val bound: Boolean, val running: Boolean,
    val deviceName: String, val invitation: String,
    val peers: List<JsonObject>, val pending: List<JsonObject>,
)
internal fun parsePairingStatus(raw: JsonObject) = PairingStatus(
    raw.lBool("available"), raw.lBool("bound"), raw.lBool("running"), raw.lString("device_name"),
    raw.lString("invitation"), raw.lObjects("peers"), raw.lObjects("pending"),
)

internal fun pairingRequest(text: String): JsonObject {
    val code = text.trim()
    require(code.length <= 96 * 1024 && code.startsWith("nautilus3:") && code.length > "nautilus3:".length) {
        "请选择另一台设备的学海无涯配对码。"
    }
    return lPayload("action" to "join", "code" to code)
}

internal fun peerCommand(action: String, peer: JsonObject) = lPayload(
    "action" to action, "peer_id" to peer.lString("id"), "pairing_id" to peer.lString("pairing_id"),
)

@Composable
internal fun SyncPages(page: String, api: SettingsApi, control: HostAppControlPort, files: HostFilePort,
                       open: (String) -> Unit, back: () -> Unit) {
    when {
        page == "sync/conflicts" -> SyncConflictList(api, open)
        page.startsWith("sync/conflict/") -> {
            val path = page.removePrefix("sync/conflict/").split("/", limit = 2)
            if (path.size == 2) SyncConflictDetail(api, Uri.decode(path[0]), Uri.decode(path[1]), back)
        }
        else -> {
            SyncDevices(api, control, files)
            val inventory = learningLoad("sync-inventory") { api.get("/api/sync/conflicts").asJsonObject }
            if (inventory.error.isNotEmpty() || inventory.data?.lBool("enabled") == true) {
                TextButton({ open("sync/conflicts") }) { Text("内容版本冲突  " + (inventory.data?.lList("items")?.let { "${it.size} 项" } ?: "重新读取") + "  ›") }
            }
            val availability = learningLoad("initial-import-availability") { api.get("/api/initial-import").asJsonObject }
            if (availability.data?.lBool("available") == true)
                TextButton({ open("import") }) { Text("从电脑导入数据  ›") }
        }
    }
}

@Composable
private fun SyncDevices(api: SettingsApi, control: HostAppControlPort, files: HostFilePort) {
    val path = "/api/sync/devices"
    val load = learningLoad(api) { api.get(path).asJsonObject }
    var review by remember { mutableStateOf<JsonObject?>(null) }
    var unpair by remember { mutableStateOf<JsonObject?>(null) }
    var code by remember { mutableStateOf("") }
    var inputOpen by remember { mutableStateOf(false) }
    val transfer = control as? SettingsTransferHost
    fun act(payload: JsonObject) = load.run {
        val action = payload.lString("action")
        try {
            val result = api.post(path, payload).asJsonObject
            load.data = result.lObject("status")
            review = result["review"]?.takeIf { it.isJsonObject }?.asJsonObject
            if (action == "join") { code = ""; inputOpen = false }
            if (action == "rename") load.notice = "设备名称已保存。"
            if (action == "unpair") load.notice = "已解除配对，已保存的内容各自保留。"
        } catch (ex: Exception) {
            if (action == "confirm-review") review = null
            throw ex
        }
    }
    val state = load.data
    val pairing = remember(state) { state?.let(::parsePairingStatus) }
    val available = pairing?.available == true
    LaunchedEffect(api, available, load.busy) {
        if (available && !load.busy) while (true) {
            delay(3000)
            try { load.data = api.get(path).asJsonObject }
            catch (ex: CancellationException) { throw ex }
            catch (_: Exception) { load.error = "暂时无法读取设备状态。"; break }
        }
    }
    LearningStatus(load)
    if (state == null || pairing == null) return
    if (!available) { Text("本机暂不支持设备配对。"); return }
    val bound = pairing.bound
    val savedName = pairing.deviceName
    var name by remember(savedName) { mutableStateOf(savedName) }
    fun acceptQr(raw: String?) {
        if (!raw.isNullOrBlank()) {
            try {
                code = pairingRequest(raw).lString("code")
                inputOpen = true
                load.error = ""
            } catch (e: IllegalArgumentException) { load.error = e.message.orEmpty() }
        }
    }
    LearningSection("01", "设备同步 · " + when { !bound -> "未配对"; pairing.running -> "已开启"; else -> "等待连接" }) {
        Text("请在同一局域网内打开两台设备上的应用。", style = MaterialTheme.typography.bodySmall)
        LearningInput("本机名称", name, !load.busy) { name = it.take(80) }
        TextButton({ act(lPayload("action" to "rename", "name" to name.trim())) },
            enabled = !load.busy && name.isNotBlank() && name != savedName) { Text("保存名称") }
        if (state.lString("error").isNotBlank()) Text("同步连接尚未恢复。")
        val currentReview = review
        if (currentReview != null) {
            val peer = currentReview.lString("peer_name")
            Text(if (peer.isBlank()) "启用设备同步" else "与“$peer”同步")
            Text("将本机已有的对话、学习记录、计划、资料及学习设置纳入同步。对方确认后开始交换内容。")
            Text("${currentReview.lString("conversations")} 个对话 · ${currentReview.lString("material_versions")} 个资料版本 · ${currentReview.lString("settings")} 组学习设置")
            Text("模型密钥、设备权限和未发送草稿留在各自设备。", style = MaterialTheme.typography.bodySmall)
            Button({ act(lPayload("action" to "confirm-review", "digest" to currentReview.lString("digest"))) }, enabled = !load.busy) {
                Text(if (peer.isBlank()) "确认并生成配对码" else "确认配对")
            }
            TextButton({ act(lPayload("action" to "cancel-review")) }, enabled = !load.busy) { Text("返回") }
        } else {
            Row {
                OutlinedButton({ act(lPayload("action" to if (bound) "invite" else "review")) }, enabled = !load.busy) { Text("生成配对码") }
                if (bound || state.lString("error").isNotBlank())
                    TextButton({ act(lPayload("action" to "retry")) }, enabled = !load.busy) { Text("重试连接") }
            }
            val invite = pairing.invitation
            if (invite.isNotBlank()) {
                val image by produceState<Bitmap?>(null, invite, transfer) {
                    value = transfer?.pairingQrImage(invite) ?: pairingQrBitmap(invite)
                }
                image?.let { Image(it.asImageBitmap(), "本机配对二维码", Modifier.size(210.dp)) }
                Text("配对码")
                SelectionContainer { Text(invite, style = MaterialTheme.typography.bodySmall) }
                Text("10 分钟内有效，一次使用。", style = MaterialTheme.typography.bodySmall)
                val clipboard = LocalClipboardManager.current
                TextButton({ clipboard.setText(AnnotatedString(invite)); load.notice = "配对码已复制。" }) { Text("复制配对码") }
            }
            Row {
                TextButton({ control.scanQrCode { result ->
                    if (result.isNullOrBlank()) load.notice = "可以从图片识别，或输入配对码。"
                    else acceptQr(result)
                } }, enabled = !load.busy) { Text("扫描配对码") }
                TextButton({
                    load.run { files.select(FileKind.Photos) { file ->
                        val decoded = transfer?.decodePairingQr(file) ?: decodeSettingsQrImage(file)
                        require(!decoded.isNullOrBlank()) { "图片中未找到配对码。" }
                        acceptQr(decoded)
                    } }
                }, enabled = !load.busy) { Text("从图片识别") }
            }
            TextButton({ inputOpen = !inputOpen }) { Text("输入另一台设备的配对码") }
            if (inputOpen) {
                LearningInput("另一台设备的配对码", code, !load.busy, true) { code = it }
                Button({
                    try { act(pairingRequest(code)) }
                    catch (ex: IllegalArgumentException) { load.error = ex.message.orEmpty() }
                }, enabled = !load.busy && code.isNotBlank()) { Text("发送配对请求") }
            }
        }
    }
    val pending = pairing.pending
    if (pending.isNotEmpty()) {
        Text("等待确认")
        pending.forEach { peer ->
            Text(peer.lString("name"))
            Text(if (peer.lBool("local_confirmed")) "本机已确认，等待对方确认" else "请在两台设备分别核对并确认。")
            if (peer.lString("error").isNotBlank()) Text("确认尚未完成，可重试或取消。")
            Row {
                if (!peer.lBool("local_confirmed") && review == null)
                    TextButton({ act(peerCommand("confirm", peer)) }, enabled = !load.busy) { Text(if (bound) "确认配对" else "查看并确认") }
                TextButton({ act(peerCommand("reject", peer)) }, enabled = !load.busy) { Text("取消配对") }
            }
        }
    }
    val peers = pairing.peers
    LearningSection("02", "已配对设备（${peers.size}）") {
        if (peers.isEmpty()) Text("暂无已配对设备")
        peers.forEach { peer ->
            Text(peer.lString("name"))
            Text(when { peer.lString("error").isNotBlank() -> "连接暂时未完成"; peer.lBool("connected") -> "已连接"; else -> "等待连接" })
            TextButton({ unpair = peer }, enabled = !load.busy) { Text("解除配对") }
        }
    }
    val revocations = state.lString("revocations_pending").toIntOrNull() ?: 0
    if (revocations > 0) Text("本机已停止与 $revocations 台设备同步，待对方上线接收解除通知。")
    unpair?.let { peer -> AlertDialog(onDismissRequest = { unpair = null }, title = { Text("解除与“${peer.lString("name")}”的配对？") },
        text = { Text("已保存的内容会各自保留。") },
        dismissButton = { TextButton({ unpair = null }) { Text("取消") } },
        confirmButton = { TextButton({ unpair = null; act(peerCommand("unpair", peer)) }) { Text("解除配对") } }) }
}
