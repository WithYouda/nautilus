package com.nautilus.compose.library

import android.graphics.Paint
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.plans.*
import com.nautilus.compose.room.*
import com.nautilus.compose.theme.LocalNautilusColors
import kotlin.math.abs

internal data class NodeBox(val id: String, val x: Float, val y: Float) {
    fun contains(px: Float, py: Float) = abs(px - x) <= WIDTH / 2 && abs(py - y) <= HEIGHT / 2
    companion object { const val WIDTH = 134f; const val HEIGHT = 48f }
}

// Breadth-first layers keep successors close and still place cycles and isolated outcomes.
internal fun graphLayout(ids: List<String>, edges: List<Pair<String,String>>): List<NodeBox> {
    val vertices = ids.toSet()
    val links = edges.filter { it.first in vertices && it.second in vertices }
    val outgoing = links.groupBy({ it.first }, { it.second })
    val targets = links.map { it.second }.toSet()
    val visited = mutableSetOf<String>()
    val result = mutableListOf<NodeBox>()
    var row = 0
    for (root in (ids.filter { it !in targets } + ids)) {
        if (!visited.add(root)) continue
        var layer = listOf(root)
        var depth = 0
        var rows = 1
        while (layer.isNotEmpty()) {
            layer.forEachIndexed { i, id -> result += NodeBox(id, 84f + depth * 170f, 48f + (row+i)*76f) }
            rows = maxOf(rows, layer.size)
            layer = layer.flatMap { outgoing[it].orEmpty() }.filter { visited.add(it) }
            depth++
        }
        row += rows
    }
    return result
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun OutcomeGraphScreen(api: LibraryApi, back: () -> Unit, record: (String) -> Unit) {
    var selected by rememberSaveable { mutableStateOf<String?>(null) }
    BackHandler { if (selected != null) selected = null else back() }
    Column(Modifier.fillMaxSize()) {
        PageHeading("成果图") { TextButton(back) { Text("返回") } }
        Loaded(api,load = { api.read("outcome-graph") }) { graph ->
            val nodes = graph.rows("nodes")
            if (nodes.isEmpty()) Text("还没有学习成果。") else {
                val relations = graph.rows("relations").filter { it.text("status") == "active" }
                val edges = relations.map { it.text("source_outcome_id") to it.text("target_outcome_id") }
                val boxes = remember(graph) { graphLayout(nodes.map { it.id },edges) }
                val positions = remember(boxes) { boxes.associateBy { it.id } }
                val byId = remember(graph) { nodes.associateBy { it.id } }
                var zoom by rememberSaveable { mutableFloatStateOf(1f) }
                var dx by rememberSaveable { mutableFloatStateOf(0f) }
                var dy by rememberSaveable { mutableFloatStateOf(0f) }
                val density = LocalDensity.current.density
                val c = LocalNautilusColors.current
                val paint = remember(c.ink) { Paint(Paint.ANTI_ALIAS_FLAG).apply { color = c.ink.toArgb(); textAlign = Paint.Align.CENTER; textSize = 14f } }
                Canvas(Modifier.fillMaxWidth().weight(1f).background(c.surface)
                    .semantics { contentDescription = "学习成果关系图，双指缩放，拖动查看" }
                    .pointerInput(boxes,density) {
                        detectTransformGestures { center, pan, scale, _ ->
                            val z = (zoom * scale).coerceIn(.2f,3.5f)
                            val ratio = z/zoom
                            dx = center.x / density - (center.x / density - dx) * ratio + pan.x / density
                            dy = center.y / density - (center.y / density - dy) * ratio + pan.y / density
                            zoom = z
                        }
                    }.pointerInput(boxes,density) { detectTapGestures { point ->
                        selected = boxes.firstOrNull { it.contains((point.x / density - dx)/zoom,(point.y / density - dy)/zoom) }?.id
                    } }) {
                    val canvas = drawContext.canvas.nativeCanvas
                    canvas.save()
                    canvas.scale(density,density); canvas.translate(dx,dy); canvas.scale(zoom,zoom)
                    val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeWidth = 2f }
                    relations.forEach { edge ->
                        val a = positions[edge.text("source_outcome_id")]
                        val b = positions[edge.text("target_outcome_id")]
                        if (a != null && b != null) {
                            stroke.color = if (edge.text("relation_type") == "prerequisite") c.red.toArgb() else c.blue.toArgb()
                            canvas.drawLine(a.x,a.y,b.x,b.y,stroke)
                        }
                    }
                    boxes.forEach { box ->
                        val node = byId.getValue(box.id)
                        val x = box.x - NodeBox.WIDTH/2
                        val y = box.y - NodeBox.HEIGHT/2
                        stroke.color = if (node.text("kind") == "composite") c.red.toArgb() else c.blue.toArgb()
                        canvas.drawRoundRect(x,y,x+NodeBox.WIDTH,y+NodeBox.HEIGHT,12f,12f,stroke)
                        stroke.color = c.card.toArgb()
                        canvas.drawRoundRect(x+2,y+2,x+NodeBox.WIDTH-2,y+NodeBox.HEIGHT-2,10f,10f,stroke)
                        val title = node.text("object_description")
                        val fit = paint.breakText(title,true,NodeBox.WIDTH-24,null)
                        canvas.drawText(if (fit == title.length) title else title.take(fit)+"…",box.x,box.y-(paint.ascent()+paint.descent())/2,paint)
                    }
                    canvas.restore()
                }
                var index by remember { mutableStateOf(false) }
                Row {
                    TextButton({ zoom = 1f; dx = 0f; dy = 0f }) { Text("复位") }
                    TextButton({ index = true }) { Text("选择成果") }
                }
                if (index) ModalBottomSheet({ index = false }) {
                    Column(Modifier.verticalScroll(rememberScrollState())) {
                        nodes.forEach { node -> TextButton({ selected = node.id; index = false }) { Text(node.text("object_description")) } }
                    }
                }
                selected?.let { id -> ModalBottomSheet({ selected = null }) {
                    Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(16.dp),verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(byId[id]?.text("object_description").orEmpty(),style = MaterialTheme.typography.titleLarge)
                        Loaded(id,load = { api.read("outcomes",id,"review") }) { detail ->
                            Text(detail.obj("outcome")?.text("behavior").orEmpty())
                            Text("学习依据",style = MaterialTheme.typography.titleMedium)
                            val claims = detail.rows("claims").filter { it["available"]?.asBoolean == true }
                            val attempts = detail.rows("attempts").filter { it["available"]?.asBoolean == true }
                            if (claims.isEmpty() && attempts.isEmpty()) Text("尚无可查看的依据。")
                            claims.forEach { it.stringOrNull("statement")?.let { statement -> Text(statement) } }
                            attempts.forEach { Text(it.stringOrNull("feedback") ?: it.text("action_title")) }
                            Text("关联记录",style = MaterialTheme.typography.titleMedium)
                            val links = detail.rows("records")
                            if (links.isEmpty()) Text("暂无关联记录。")
                            links.forEach { item -> TextButton({ record(item.id) }) { Text(item.text("title") + " ›") } }
                        }
                    }
                } }
            }
        }
    }
}
