package com.nautilus.compose.room

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.theme.LocalNautilusColors
import com.google.gson.JsonObject
import kotlinx.coroutines.CancellationException
import java.util.Locale

private val LocalDockActions = compositionLocalOf { false }

@Composable internal fun CompactAction(icon: ImageVector,label: String,enabled: Boolean = true, iconSize: Dp = 16.dp,
                                       selected: Boolean = false, action: () -> Unit) {
    val c = LocalNautilusColors.current
    if (LocalDockActions.current) {
        val night = c.card != Color.White
        val copied = icon == StudyIcons.Check
        val fill = when {
            selected -> c.blue
            copied -> if (night) Color(0x2E4ADE80) else Color(0x2415803D)
            else -> Color.Transparent
        }
        val tint = when {
            selected -> if (night) Color(0xFF0F1722) else Color.White
            copied -> if (night) Color(0xFF86EFAC) else Color(0xFF15803D)
            else -> c.blue
        }
        val halo = if (selected) Modifier.shadow(4.dp, CircleShape, ambientColor = c.blue.copy(alpha = .36f),
            spotColor = c.blue.copy(alpha = .36f)) else Modifier
        Box(Modifier.size(36.dp).then(halo).clip(CircleShape).background(fill)
            .clickable(enabled = enabled, onClick = action), contentAlignment = Alignment.Center) {
            Icon(icon, if (icon == StudyIcons.Copy) "复制全文" else label, Modifier.size(18.dp), tint = tint.copy(alpha = if (enabled) 1f else .45f))
        }
        return
    }
    val color = if (c.card == Color.White) Color(0xFF67869B) else Color(0xFF8FC6EB)
    Box(Modifier.size(34.dp).clip(RoundedCornerShape(7.dp)).clickable(enabled = enabled,onClick = action),
        contentAlignment = Alignment.Center) { Icon(icon,label,Modifier.size(iconSize),tint = color.copy(alpha = if (enabled) 1f else .45f)) }
}
@Composable
private fun ReplyActionRow(dock: Boolean, count: Int, actions: @Composable RowScope.() -> Unit) {
    if (dock) BoxWithConstraints {
        val gap = ((maxWidth - 36.dp * count) / (count - 1).coerceAtLeast(1)).coerceIn(0.dp, 16.dp)
        CompositionLocalProvider(LocalDockActions provides true) {
            Row(horizontalArrangement = Arrangement.spacedBy(gap), verticalAlignment = Alignment.CenterVertically, content = actions)
        }
    } else Row(verticalAlignment = Alignment.CenterVertically, content = actions)
}

@Composable internal fun ReplyActions(message: RoomMessage,canRegenerate: Boolean,retry: () -> Unit,copy: (String) -> Unit,
                                      canBranch: Boolean, createBranch: () -> Unit, thinkingOpen: Boolean? = null,
                                      toggleThinking: (() -> Unit)? = null) {
    val c = LocalNautilusColors.current
    val hits = remember(message) { processRows(message).flatMap { it.obj("result")?.rows("items").orEmpty() }.distinctBy { it.stringOrNull("url") } }
    var info by remember { mutableStateOf(false) }
    var more by remember { mutableStateOf(false) }
    var sources by remember { mutableStateOf(false) }
    val scope = message.fields.obj("source_scope")?.takeIf { it.stringOrNull("mode") != "unspecified" || it.stringOrNull("purged") == "true" }
    var materials by remember { mutableStateOf(false) }
    val dock = thinkingOpen != null
    val hasMore = scope != null || hits.isNotEmpty()
    val count = 2 + listOf(toggleThinking != null, canRegenerate, canBranch, hasMore).count { it }
    ReplyActionRow(dock, count) {
        if (toggleThinking != null) CompactAction(StudyIcons.Sparkles, "思考展示", selected = thinkingOpen == true, action = toggleThinking)
        CopyAction(cleanResponse(message.content),copy)
        if (canRegenerate) CompactAction(StudyIcons.RefreshCw,"重新生成",action = retry)
        if (canBranch || !dock) CompactAction(StudyIcons.GitBranch,"创建分支",canBranch,action = createBranch)
        Box {
            CompactAction(StudyIcons.CircleAlert,"回答信息",iconSize = 18.dp) { info = true }
            DropdownMenu(info,{ info = false },modifier = Modifier.width(236.dp),shape = RoundedCornerShape(6.dp),border = BorderStroke(1.dp,c.line),containerColor = c.card) {
                val config = message.fields.obj("model_config"); val trace = message.fields.obj("generation_trace")
                val usage = trace?.obj("usage")
                val duration = usage?.stringOrNull("generation_ms")?.toDoubleOrNull()
                val elapsed = duration ?: trace?.stringOrNull("elapsed_ms")?.toDoubleOrNull()
                val output = usage?.stringOrNull("output_tokens")
                val speed = if (duration != null && duration > 0 && output?.toDoubleOrNull() != null)
                    String.format(Locale.ROOT,"%.1f",output.toDouble()*1000/duration) else "—"
                listOf("模型" to (config?.stringOrNull("model_display_name") ?: config?.stringOrNull("model_id")),
                    "思考强度" to config?.obj("reasoning")?.let(::reasoningLabel),
                    "输入（缓存）" to ((usage?.stringOrNull("input_tokens") ?: "—")+"（"+(usage?.stringOrNull("cached_tokens") ?: "—")+"）"),
                    "输出" to output,"速度" to speed,"生成时长" to elapsed?.let { String.format(Locale.ROOT,"%.2f",it/1000) }
                ).forEachIndexed { index, (label,value) ->
                    if (index == 2) HorizontalDivider(Modifier.padding(horizontal = 12.dp),color = c.line)
                    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp,vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(label,fontSize = 13.sp,color = c.muted)
                        Text(value ?: "—", Modifier.weight(1f), textAlign = TextAlign.End,
                            style = TextStyle(fontFeatureSettings = "tnum"), fontSize = 13.sp,color = c.ink)
                        if (index >= 2) Text(" " + listOf("token","token","token/s","秒")[index-2],fontSize = 10.sp,color = c.muted)
                    }
                }
            }
        }
        if (hasMore) Box {
            CompactAction(StudyIcons.Ellipsis,"更多",iconSize = 17.dp) { more = true }
            DropdownMenu(more,{ more = false },containerColor = c.card) {
                if (scope != null) DropdownMenuItem(text = { Text("回答资料范围") },onClick = { more = false; materials = true })
                if (hits.isNotEmpty()) DropdownMenuItem(text = { Text("搜索来源") },onClick = { more = false; sources = true })
            }
        }
    }
    if (materials && scope != null) StudySheet("回答资料范围", { materials = false }) {
        if (scope.stringOrNull("purged") == "true") Text("资料已清除。") else {
            Text(if (scope.stringOrNull("mode") == "only") "只依据所选资料" else "参考所选资料")
            scope.stringOrNull("knowledge_base_name")?.let { Text(it) }
            val convId = LocalPictureRoom.current.state.value.id
            val gateway = LocalGateway.current
            var versions by remember(convId, gateway) { mutableStateOf<List<JsonObject>?>(null) }
            LaunchedEffect(convId, gateway) {
                if (convId != null) {
                    try {
                        versions = StudyRoomTools(gateway).materials(convId)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (_: Exception) {
                        // The reply retains its material titles and recorded input modes.
                    }
                }
            }
            scope.rows("materials").forEach { item ->
                val id = item.stringOrNull("id")
                val title = item.stringOrNull("title") ?: "资料"
                val version = versions?.firstOrNull { it.stringOrNull("id") == id }
                val kind = version?.obj("attachment")?.stringOrNull("kind")
                val unavailable = versions != null && version == null
                val visual = kind == "image" || kind == "pdf" || item.stringOrNull("input_mode") == "image"
                val shape = RoundedCornerShape(10.dp)
                Row(
                    Modifier.fillMaxWidth().background(c.surface, shape).border(1.dp, c.line, shape).padding(8.dp),
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (visual && !unavailable && convId != null && id != null) {
                        ZoomableImage(materialPreviewUrl(convId, id), title, Modifier.size(68.dp).clip(RoundedCornerShape(8.dp)),
                            crop = true, materialThumbnail = true, pagePreview = kind != "image")
                    } else {
                        Box(Modifier.size(52.dp).background(c.card, RoundedCornerShape(8.dp)), contentAlignment = Alignment.Center) {
                            Icon(StudyIcons.FileText, null, Modifier.size(20.dp), tint = c.blue)
                        }
                    }
                    Column(Modifier.weight(1f)) {
                        Text(title, maxLines = 2, overflow = TextOverflow.Ellipsis, color = c.ink)
                        val label = when {
                            unavailable -> "资料暂不可用"
                            visual && convId != null && id != null -> "图片 · 点缩略图查看大图"
                            else -> "文档"
                        }
                        Text(label, fontSize = 12.sp, color = c.muted)
                    }
                }
            }
        }
    }
    if (sources) SourcesSheet(hits,{ sources = false })
}
