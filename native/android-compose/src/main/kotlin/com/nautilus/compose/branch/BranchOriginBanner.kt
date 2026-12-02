package com.nautilus.compose.branch

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.google.gson.Gson
import com.nautilus.compose.data.ConversationDetail
import com.nautilus.compose.data.RoomMessage

@Composable
internal fun JumpMark() {
    Canvas(Modifier.padding(start = 4.dp).size(14.dp)) {
        val path = Path().apply {
            moveTo(size.width * .21f, size.height * .15f); lineTo(size.width * .82f, size.height / 2)
            lineTo(size.width * .21f, size.height * .85f); close()
        }
        drawPath(path, Color.White, style = Stroke(3.dp.toPx()))
        drawPath(path, Color.Black, style = Stroke(1.4.dp.toPx()))
    }
}

/** Call after each message body. Only the merge seed or the fork's exact inherited answer emits UI. */
@Composable
fun BranchOriginBanner(detail: ConversationDetail, message: RoomMessage, onNavigate: (String, String) -> Unit) {
    val sources = remember(detail.fields, message.fields) {
        val fields = message.fields
        val merged = fields["merge_sources"]?.takeIf { it.isJsonArray }?.asJsonArray
        val origin = detail.fields["branch_origin"]?.takeIf { it.isJsonObject }?.asJsonObject
        val inherited = fields["inherited_from"]?.takeIf { it.isJsonObject }?.asJsonObject
        when {
            message.role != "assistant" -> emptyList()
            fields["branch_conclusion"]?.takeUnless { it.isJsonNull }?.asBoolean == true && merged != null ->
                merged.map { Gson().fromJson(it, BranchSource::class.java) }
            origin != null && inherited != null && listOf("conversation_id", "message_id").all { inherited[it] == origin[it] } ->
                listOf(BranchSource(origin["conversation_id"].asString, origin["message_id"].asString,
                    origin["title"]?.takeUnless { it.isJsonNull }?.asString ?: "来源对话", origin["available"]?.asBoolean == true))
            else -> emptyList()
        }
    }
    if (sources.isNotEmpty()) Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
        sources.forEachIndexed { index, source ->
            TextButton({ onNavigate(source.id, source.sourceId) }, enabled = source.available) {
                Text(if (!source.available) "来源对话已删除" else if (sources.size == 1) "分支自「${source.title}」"
                    else "${if (index == 0) "A" else "B"} · ${source.title}", maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f, fill = false))
                JumpMark()
            }
        }
    }
}
