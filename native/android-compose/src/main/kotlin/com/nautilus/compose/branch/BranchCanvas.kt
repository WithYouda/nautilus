package com.nautilus.compose.branch

import android.graphics.Paint
import android.graphics.PathMeasure
import android.graphics.Typeface
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.nautilus.compose.theme.LocalNautilusColors
import kotlin.math.max
import kotlin.math.min

internal data class BranchWire(val path: Path, val tip: Offset, val label: Offset, val mergeIndex: Int?)

internal fun wire(link: Link, positions: Map<String, Offset>, wide: Boolean): BranchWire? {
    val points = route(link, positions, wide)
    if (points.size < 2) return null
    val start = points.first()
    val end = points.last()
    val box = Rect(min(start.x, end.x), min(start.y, end.y), max(start.x, end.x), max(start.y, end.y)).inflate(2f)
    val forward = if (wide) end.x > start.x else end.y > start.y
    val curved = forward && positions.none { (id, p) -> id != link.from && id != link.to && bounds(p).overlaps(box) }
    val path = Path().apply {
        moveTo(start.x, start.y)
        if (curved) {
            val mid = (start + end) / 2f
            if (wide) cubicTo(mid.x, start.y, mid.x, end.y, end.x, end.y)
            else cubicTo(start.x, mid.y, end.x, mid.y, end.x, end.y)
        } else points.drop(1).forEach { lineTo(it.x, it.y) }
    }
    val label = if (link.mergeIndex != null) {
        val measure = PathMeasure(path.asAndroidPath(), false)
        val xy = FloatArray(2)
        measure.getPosTan(measure.length / 2f, xy, null)
        Offset(xy[0], xy[1])
    } else Offset.Zero
    return BranchWire(path, end, label, link.mergeIndex)
}

@Composable
internal fun WireCanvas(wires: List<BranchWire>, pan: Offset, scale: Float, wide: Boolean) {
    val c = LocalNautilusColors.current
    val textPaint = remember(c.red) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = c.red.toArgb(); textSize = 9.5f; typeface = Typeface.DEFAULT_BOLD; textAlign = Paint.Align.CENTER
        }
    }
    val dot = (if (c.night) Color(0xFF5C7184) else Color(0xFFA7B8C5)).copy(alpha = .62f)
    val grid = Modifier.drawWithCache {
        val step = 16.dp.toPx()
        val boardSize = size
        val points = buildList<Offset> {
            var y = step / 2f
            while (y < boardSize.height) {
                var x = step / 2f
                while (x < boardSize.width) { add(Offset(x,y)); x += step }
                y += step
            }
        }
        onDrawBehind { drawPoints(points, PointMode.Points, dot, strokeWidth = 1.65.dp.toPx(), cap = StrokeCap.Round) }
    }
    Canvas(Modifier.fillMaxSize().then(grid)) {
        val unit = density
        withTransform({
            translate(pan.x * unit, pan.y * unit)
            scale(scale * unit, scale * unit, Offset.Zero)
        }) {
            wires.forEach { wire ->
                val merged = wire.mergeIndex != null
                val ink = if (merged) c.red else c.blue
                drawPath(wire.path, ink, style = Stroke(if (merged) 2.2f else 2f, cap = StrokeCap.Round, join = StrokeJoin.Round))
                if (merged) {
                    val dir = if (wide) Offset(1f, 0f) else Offset(0f, 1f)
                    val tip = wire.tip - dir * 1.5f
                    val wing = Offset(-dir.y, dir.x) * 4.3f
                    val base = tip - dir * 8.5f
                    drawPath(Path().apply {
                        moveTo(tip.x, tip.y); lineTo(base.x + wing.x, base.y + wing.y)
                        lineTo(base.x - wing.x, base.y - wing.y); close()
                    }, ink)
                    drawCircle(if (c.night) c.board else c.card, 8.5f, wire.label)
                    drawCircle(ink, 8.5f, wire.label, style = Stroke(1.3f))
                    drawContext.canvas.nativeCanvas.drawText(if (wire.mergeIndex == 0) "A" else "B",
                        wire.label.x, wire.label.y - (textPaint.ascent() + textPaint.descent()) / 2, textPaint)
                }
            }
        }
    }
}

@Composable
internal fun GraphLegend(modifier: Modifier = Modifier) {
    val c = LocalNautilusColors.current
    Row(modifier, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
        Spacer(Modifier.size(15.dp, 2.dp).background(c.blue))
        BranchText("分支", 11f, color = c.muted)
        Spacer(Modifier.width(4.dp))
        Canvas(Modifier.size(17.dp, 8.dp)) {
            val w = size.width; val h = size.height
            drawPath(Path().apply {
                moveTo(0f,h*.38f); lineTo(w*.68f,h*.38f); lineTo(w*.68f,0f); lineTo(w,h*.5f)
                lineTo(w*.68f,h); lineTo(w*.68f,h*.62f); lineTo(0f,h*.62f); close()
            }, c.red)
        }
        BranchText("合并", 11f, color = c.muted)
    }
}

@Composable
internal fun GraphNode(node: BranchNode, displayTitle: String, current: Boolean, selected: Boolean,
                       ticket: Int, scale: Float, modifier: Modifier) {
    val c = LocalNautilusColors.current
    val merged = !node.mergeSources.isNullOrEmpty()
    val rim = when {
        selected || merged -> c.red
        current -> Color(0xFF203F54)
        else -> c.nodeLine
    }
    val fill = when {
        current -> null
        merged -> if (c.night) Color(0xFF392830) else Color(0xFFFFF6F4)
        else -> c.card
    }
    Column(modifier.size((nodeWidth * scale).dp, (nodeHeight * scale).dp).alpha(if (node.available) 1f else .55f)
        .drawWithCache {
            val unit = scale.dp.toPx()
            fun tile(inset: Float, bottom: Float) = Path().apply {
                val left = inset * unit
                val right = size.width - left
                val cut = 8f * unit
                moveTo(left, left); lineTo(right - cut, left); lineTo(right, left + cut)
                lineTo(right, size.height - bottom * unit); lineTo(left, size.height - bottom * unit); close()
            }
            val outer = tile(0f, 0f)
            val inner = tile(if (selected) 2f else 1f, if (selected) 3f else 2.5f)
            val gradient = Brush.linearGradient(listOf(Color(0xFF284A61), Color(0xFF1B3549)),
                start = Offset.Zero, end = Offset(size.width, size.width * .42f))
            val bar = Path().apply {
                moveTo(0f, 14f * unit); lineTo(3.5f * unit, 13f * unit)
                lineTo(3.5f * unit, 37f * unit); lineTo(0f, 38f * unit); close()
            }
            onDrawBehind {
                drawPath(outer, rim)
                if (fill == null) drawPath(inner, gradient) else drawPath(inner, fill)
                if (current) drawPath(bar, Color(0xFFFA7056))
            }
        }.padding(horizontal = (13 * scale).dp, vertical = (7 * scale).dp),
        verticalArrangement = Arrangement.spacedBy((4 * scale).dp, Alignment.CenterVertically)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            BranchText(when { current -> "当前对话"; merged -> "合并对话"; node.parentId == null -> "起点"; else -> "分支" },
                10.5f * scale, Modifier.weight(1f), if (current) Color(0xFFC7DCE8) else if (merged) c.red else c.muted,
                FontWeight.SemiBold, maxLines = 1)
            if (ticket >= 0) SourceBadge(if (ticket == 0) "A" else "B", size = (17 * scale).dp, textSize = 10 * scale,
                fill = if (c.night) c.soft else Color(0xFFF7E8E4), ink = if (c.night) c.blue else Color(0xFF963720))
        }
        BranchText(displayTitle, 13.5f * scale, color = if (current) Color.White else c.ink,
            weight = FontWeight(650), line = 17.3f * scale, maxLines = 2)
    }
}
