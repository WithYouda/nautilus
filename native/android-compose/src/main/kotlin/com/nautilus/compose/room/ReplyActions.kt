package com.nautilus.compose.room

import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.theme.LocalNautilusColors
import java.util.Locale

@Composable internal fun CompactAction(icon: ImageVector,label: String,enabled: Boolean = true,action: () -> Unit) {
    IconButton(action,Modifier.size(40.dp),enabled = enabled) { Icon(icon,label,Modifier.size(19.dp)) }
}
@Composable internal fun ReplyActions(message: RoomMessage,latest: Boolean,retry: () -> Unit,copy: (String) -> Unit,
                                      canBranch: Boolean, createBranch: () -> Unit) {
    val c = LocalNautilusColors.current
    val hits = remember(message) { processRows(message).flatMap { it.obj("result")?.rows("items").orEmpty() }.distinctBy { it.stringOrNull("url") } }
    var info by remember { mutableStateOf(false) }
    var more by remember { mutableStateOf(false) }
    var sources by remember { mutableStateOf(false) }
    Row(verticalAlignment = Alignment.CenterVertically) {
        CopyAction(cleanResponse(message.content),copy)
        if (latest) CompactAction(Icons.Default.Refresh,"重新生成",action = retry)
        Box {
            CompactAction(Icons.Default.Info,"回答信息") { info = true }
            DropdownMenu(info,{ info = false },containerColor = c.card) {
                val config = message.fields.obj("model_config"); val trace = message.fields.obj("generation_trace")
                val usage = trace?.obj("usage")
                val duration = usage?.stringOrNull("generation_ms")?.toDoubleOrNull()
                val elapsed = duration ?: trace?.stringOrNull("elapsed_ms")?.toDoubleOrNull()
                val output = usage?.stringOrNull("output_tokens")
                val speed = if (duration != null && duration > 0 && output?.toDoubleOrNull() != null)
                    String.format(Locale.ROOT,"%.1f token/s",output.toDouble()*1000/duration) else "—"
                listOf("模型" to (config?.stringOrNull("model_display_name") ?: config?.stringOrNull("model_id")),
                    "思考强度" to config?.obj("reasoning")?.let(::reasoningLabel),
                    "输入（缓存）" to ((usage?.stringOrNull("input_tokens") ?: "—")+"（"+(usage?.stringOrNull("cached_tokens") ?: "—")+"）"),
                    "输出" to output,"速度" to speed,"生成时长" to elapsed?.let { String.format(Locale.ROOT,"%.2f 秒",it/1000) }
                ).forEach { (label,value) -> Row(Modifier.widthIn(min = 215.dp,max = 280.dp).padding(horizontal = 12.dp,vertical = 4.dp)) {
                    Text(label,Modifier.width(82.dp),fontSize = 13.sp,color = c.muted)
                    Text(value ?: "—",fontSize = 13.sp,color = c.ink)
                } }
            }
        }
        Box {
            CompactAction(Icons.Default.MoreHoriz,"更多") { more = true }
            DropdownMenu(more,{ more = false },containerColor = c.card) {
                DropdownMenuItem(text = { Text("创建分支") }, enabled = canBranch, onClick = { more = false; createBranch() })
                if (hits.isNotEmpty()) DropdownMenuItem(text = { Text("搜索来源") },onClick = { more = false; sources = true })
            }
        }
    }
    if (sources) SourcesSheet(hits,{ sources = false })
}
