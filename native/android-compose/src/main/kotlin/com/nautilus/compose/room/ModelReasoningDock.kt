package com.nautilus.compose.room

import androidx.compose.ui.draw.drawBehind

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.nautilus.compose.theme.LocalNautilusColors
import kotlin.math.roundToInt

private val cometEase = CubicBezierEasing(.19f, 1f, .22f, 1f)
private enum class RailPaint(val color: Color, val tint: Color, val gradient: Array<Pair<Float, Color>>) {
    Off(Color(0xFF7C8F9F), Color(0x247C8F9F), arrayOf(0f to Color(0xFF9FB0BE), 1f to Color(0xFF7C8F9F))),
    Low(Color(0xFF4A7FA8), Color(0x1F4A7FA8), arrayOf(0f to Color(0xFF7FB3D9), 1f to Color(0xFF4A7FA8))),
    Medium(Color(0xFF25557A), Color(0x1F25557A), arrayOf(0f to Color(0xFF62A4D4), 1f to Color(0xFF25557A))),
    High(Color(0xFFC94C38), Color(0x1AD73520), arrayOf(0f to Color(0xFF5C90B8), .38f to Color(0xFF376C96),
        .76f to Color(0xFFCF5746), 1f to Color(0xFFD73520))),
    Deep(Color(0xFFD73520), Color(0x24D73520), arrayOf(0f to Color(0xFF4F88B5), .44f to Color(0xFF8A5CA8),
        .82f to Color(0xFFD73520), 1f to Color(0xFFF05A3A)))
}

internal fun modelReasoningStops(effective: JsonObject?): List<JsonObject> {
    val cap = effective?.obj("reasoning_capability") ?: return emptyList()
    if (cap.stringOrNull("state") != "available") return emptyList()
    val efforts = cap.strings("efforts")
    val budget = cap.obj("budget")
    val choice = effective.obj("reasoning")
    return buildList {
        if (cap.stringOrNull("supports_off") == "true") add(fields("mode" to "off"))
        if (cap.stringOrNull("supports_on") == "true" && (efforts.isEmpty() || choice?.stringOrNull("mode") == "on"))
            add(fields("mode" to "on"))
        efforts.forEach { add(fields("mode" to "effort", "effort" to it)) }
        if (budget != null) {
            add(choice?.takeIf { it.stringOrNull("mode") == "budget" } ?: fields("mode" to "budget").apply {
                add("budget_tokens", budget.get("min"))
            })
        }
        if (isNotEmpty()) add(if (first().stringOrNull("mode") == "off") 1 else 0, fields("mode" to "default"))
    }
}

private fun railPaint(choice: JsonObject?) = when (choice?.stringOrNull("mode")) {
    "off" -> RailPaint.Off
    "default" -> RailPaint.Low
    "effort" -> when (choice.stringOrNull("effort")) {
        "minimal", "low" -> RailPaint.Low
        "high" -> RailPaint.High
        "xhigh", "max" -> RailPaint.Deep
        else -> RailPaint.Medium
    }
    else -> RailPaint.Medium
}

private fun stopLabel(choice: JsonObject): String = when (choice.stringOrNull("mode")) {
    "default" -> "自动"
    "budget" -> "预算"
    "effort" -> when (choice.stringOrNull("effort")) {
        "low" -> "轻度"
        "xhigh" -> "极深"
        else -> reasoningLabel(choice)
    }
    else -> reasoningLabel(choice)
}

private fun valueLabel(choice: JsonObject) = when (choice.stringOrNull("mode")) {
    "off" -> "关闭 · 直接作答"
    "default" -> "模型默认"
    "budget" -> reasoningLabel(choice)
    "effort" -> when (choice.stringOrNull("effort")) {
        "low" -> "轻度 · 快速思考"
        "medium" -> "中等 · 均衡推演"
        "high" -> "高 · 深度推理"
        "xhigh", "max" -> stopLabel(choice) + " · 完整推演"
        else -> stopLabel(choice)
    }
    else -> stopLabel(choice)
}

internal fun isChoiceSavedModelDefault(effective: JsonObject?, choice: JsonObject?): Boolean {
    val configured = effective?.obj("reasoning_default_configured") ?: return false
    if (choice?.stringOrNull("mode") == null) return false
    return listOf("mode", "effort", "budget_tokens").all { choice.stringOrNull(it) == configured.stringOrNull(it) }
}

internal fun modelReasoningIndex(stops: List<JsonObject>, choice: JsonObject?): Int =
    stops.indexOfFirst { stop ->
        stop.stringOrNull("mode") == (choice?.stringOrNull("mode") ?: "default") &&
            stop.stringOrNull("effort") == choice?.stringOrNull("effort")
    }

@Composable internal fun ModelReasoningArc(effective: JsonObject?, modifier: Modifier = Modifier.size(36.dp)) {
    val c = LocalNautilusColors.current
    val stops = remember(effective) { modelReasoningStops(effective) }
    if (stops.isEmpty()) return
    val current = effective?.obj("reasoning")
    val index = modelReasoningIndex(stops, current)
    val fraction = if (index > 0) index.toFloat() / stops.lastIndex else 0f
    val progress = animateFloatAsState(fraction, tween(320, easing = cometEase), label = "思考微弧")
    val ink = animateColorAsState(railPaint(current).color, tween(260), label = "微弧颜色")
    Canvas(modifier) {
        val unit = size.minDimension / 36f
        val radius = 15.5f * unit
        val start = center - Offset(radius, radius)
        val bounds = Size(2 * radius, 2 * radius)
        drawArc(c.line, 145f, 225f, false, start, bounds, style = Stroke(1.8f * unit, cap = StrokeCap.Round))
        if (index >= 0 && progress.value > 0f) drawArc(ink.value, 145f, 225f * progress.value,
            false, start, bounds, style = Stroke(1.9f * unit, cap = StrokeCap.Round))
    }
}

@Composable internal fun ModelReasoningDock(
    effective: JsonObject?, saving: Boolean, modelChanging: Boolean, completedWrites: Int, select: (JsonObject, Boolean) -> Unit,
) {
    val c = LocalNautilusColors.current
    val night = c.card.luminance() < .5f
    val dockHeight = 80.dp + with(LocalDensity.current) { 36.sp.toDp() }
    val stops = remember(effective) { modelReasoningStops(effective) }
    val current = effective?.obj("reasoning")
    val savedIndex = modelReasoningIndex(stops, current)
    var preview by remember { mutableStateOf<Int?>(null) }
    var userOverrideAsDefault by remember { mutableStateOf<Boolean?>(null) }
    var lastCompletedWrite by remember { mutableIntStateOf(completedWrites) }
    var editingBudget by remember { mutableStateOf(false) }
    var dragging by remember { mutableStateOf(false) }
    var pulse by remember { mutableIntStateOf(0) }
    val pendingIndex = preview?.takeIf { it in stops.indices && (dragging || saving || editingBudget) }
    val index = pendingIndex ?: savedIndex
    val choice = stops.getOrNull(index)
    val asDefault = userOverrideAsDefault ?: isChoiceSavedModelDefault(effective, current)
    val enabled = !modelChanging && effective?.stringOrNull("provider_model_id") != null
    val burst = remember { Animatable(1f) }
    LaunchedEffect(pulse) {
        if (pulse > 0) {
            burst.snapTo(0f)
            burst.animateTo(1f, tween(540, easing = LinearEasing))
        }
    }
    // A completed write may resolve "自动" to a model default or restore the previous choice on failure.
    LaunchedEffect(saving, dragging, editingBudget, completedWrites) {
        if (!saving && !dragging && !editingBudget) {
            preview = null
            if (lastCompletedWrite != completedWrites) {
                lastCompletedWrite = completedWrites
                userOverrideAsDefault = null
            }
        }
    }
    fun showLevel(next: Int) {
        if (preview != next && index != next) pulse++
        preview = next
    }
    fun commit(next: Int) {
        val value = stops[next]
        if (value.stringOrNull("mode") == "budget") editingBudget = true else select(value, asDefault)
    }
    Box(Modifier.fillMaxWidth().background(Brush.verticalGradient(
        if (night) listOf(Color(0xFF172334), Color(0xFF131E2C)) else listOf(c.surface, c.card)
    )).drawBehind {
        val shade = if (night) Color.Black.copy(.32f) else Color(0xFF182530).copy(.05f)
        val depth = 16.dp.toPx()
        drawRect(Brush.verticalGradient(listOf(Color.Transparent, shade), -depth, 0f), Offset(0f, -depth), Size(size.width, depth))
        drawLine(c.line, Offset.Zero, Offset(size.width, 0f), 1.dp.toPx())
    }.height(dockHeight).padding(start = 18.dp, top = 13.dp, end = 18.dp, bottom = 20.dp),
        contentAlignment = Alignment.Center) {
        if (stops.isEmpty()) {
            val model = effective?.stringOrNull("model_display_name") ?: effective?.stringOrNull("model_id")
            val hint = when {
                effective == null -> "正在读取…"
                model == null -> "请选择模型"
                else -> "当前所选模型不支持调节思考强度"
            }
            Text(hint, fontSize = 12.8.sp, color = c.muted, maxLines = 1, overflow = TextOverflow.Ellipsis)
        } else {
            val paint = railPaint(choice)
            val ink = animateColorAsState(paint.color, tween(240), label = "档位颜色")
            val tint = animateColorAsState(paint.tint, tween(240), label = "档位底色")
            Column(Modifier.fillMaxWidth()) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text("思考强度", fontSize = 14.sp, lineHeight = 20.sp, fontWeight = FontWeight.Bold, color = c.ink, maxLines = 1)
                    Spacer(Modifier.width(8.dp))
                    Box(Modifier.weight(1f).padding(end = 4.dp)) {
                        Text(choice?.let(::valueLabel) ?: current?.let(::reasoningLabel) ?: "模型默认",
                            Modifier.graphicsLayer {
                                val scale = popScale(burst.value, .09f, 200f)
                                scaleX = scale
                                scaleY = scale
                            }.background(tint.value, CircleShape).padding(horizontal = 9.dp, vertical = 2.dp),
                            fontSize = 11.8.sp, lineHeight = 16.sp, fontWeight = FontWeight.SemiBold,
                            color = ink.value, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    Row(Modifier.toggleable(asDefault, enabled, role = Role.Switch) { on ->
                        if (on) {
                            val concrete = (choice?.takeUnless { it.stringOrNull("mode") == "default" } ?: current)
                                ?.takeUnless { it.stringOrNull("mode") == "default" }
                            if (concrete != null) {
                                userOverrideAsDefault = true
                                select(concrete, true)
                            }
                        } else {
                            userOverrideAsDefault = false
                        }
                    }, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text("设为此模型默认", color = c.muted, fontSize = 11.8.sp, lineHeight = 16.sp)
                        val offset = animateDpAsState(if (asDefault) 13.dp else 0.dp, tween(220, easing = cometEase), label = "默认开关")
                        val background = animateColorAsState(if (asDefault) c.blue else c.line, tween(200), label = "默认开关底色")
                        Box(Modifier.size(30.dp, 17.dp).background(background.value, CircleShape).padding(2.dp)) {
                            Spacer(Modifier.offset { IntOffset(offset.value.roundToPx(), 0) }.size(13.dp).background(Color.White, CircleShape))
                        }
                    }
                }
                Spacer(Modifier.height(8.dp))
                ReasoningRail(stops, index, paint, burst, enabled, night,
                    show = { dragging = true; showLevel(it) },
                    commit = { dragging = false; commit(it) },
                    cancel = { dragging = false; preview = null })
                Row(Modifier.fillMaxWidth().padding(horizontal = 2.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                    stops.forEachIndexed { i, item ->
                        val selected = i == index
                        Text(stopLabel(item), Modifier.selectable(selected, enabled, Role.RadioButton) {
                            if (i == index) pulse++
                            showLevel(i)
                            commit(i)
                        }.padding(horizontal = 2.dp, vertical = 3.dp).offset(y = if (selected) (-1).dp else 0.dp),
                            fontSize = 12.sp, lineHeight = 16.sp, maxLines = 1,
                            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium, color = if (selected) c.ink else c.muted)
                    }
                }
            }
        }
    }
    if (editingBudget) {
        val budget = effective?.obj("reasoning_capability")?.obj("budget") ?: return
        val initial = stops.firstOrNull { it.stringOrNull("mode") == "budget" } ?: return
        var amount by remember { mutableStateOf(initial.stringOrNull("budget_tokens").orEmpty()) }
        val tokens = amount.toIntOrNull()
        val valid = tokens != null && tokens in budget["min"].asInt..(budget.stringOrNull("max")?.toIntOrNull() ?: Int.MAX_VALUE)
        fun dismiss() { editingBudget = false; preview = null }
        AlertDialog(onDismissRequest = ::dismiss, title = { Text("自定义预算") }, text = {
            OutlinedTextField(amount, { amount = it }, singleLine = true, label = { Text("思考预算（Token）") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
        }, dismissButton = { TextButton(::dismiss) { Text("取消") } }, confirmButton = {
            TextButton({ editingBudget = false; select(initial.deepCopy().apply { addProperty("budget_tokens", tokens) }, asDefault) },
                enabled = enabled && valid) { Text("应用预算") }
        })
    }
}

private fun popScale(time: Float, amount: Float, peakMs: Float): Float {
    val ms = time * 540f
    return if (ms <= peakMs) 1f + amount * cometEase.transform(ms / peakMs)
    else 1f + amount * (1f - cometEase.transform(((ms - peakMs) / 200f).coerceAtMost(1f)))
}

@Composable private fun ReasoningRail(
    stops: List<JsonObject>, index: Int, paint: RailPaint, burst: Animatable<Float, AnimationVector1D>,
    enabled: Boolean, night: Boolean, show: (Int) -> Unit, commit: (Int) -> Unit, cancel: () -> Unit,
) {
    val fraction = index.coerceAtLeast(0).toFloat() / stops.lastIndex.coerceAtLeast(1)
    val position = animateFloatAsState(fraction, tween(380, easing = cometEase), label = "档位位置")
    val ink = animateColorAsState(paint.color, tween(300), label = "滑块颜色")
    val showCurrent by rememberUpdatedState(show)
    val commitCurrent by rememberUpdatedState(commit)
    val cancelCurrent by rememberUpdatedState(cancel)
    val description = stops.getOrNull(index)?.let(::valueLabel).orEmpty()
    val rail = if (night) Color.White.copy(.09f) else Color(0xFF25557A).copy(.1f)
    Canvas(Modifier.fillMaxWidth().height(29.dp).semantics {
        contentDescription = "思考强度"
        stateDescription = description
        progressBarRangeInfo = ProgressBarRangeInfo(index.coerceAtLeast(0).toFloat(), 0f..stops.lastIndex.toFloat(), (stops.size - 2).coerceAtLeast(0))
        if (enabled) setProgress { value ->
            val next = value.roundToInt().coerceIn(stops.indices)
            showCurrent(next)
            commitCurrent(next)
            true
        } else disabled()
    }.pointerInput(stops, enabled) {
        if (!enabled) return@pointerInput
        val inset = 6.dp.toPx()
        awaitEachGesture {
            val down = awaitFirstDown()
            fun stopAt(x: Float) = (((x - inset) / (size.width - 2 * inset).coerceAtLeast(1f))
                .coerceIn(0f, 1f) * stops.lastIndex).roundToInt()
            var next = stopAt(down.position.x)
            down.consume()
            showCurrent(next)
            var released = false
            try {
                do {
                    val event = awaitPointerEvent()
                    val pointer = event.changes.firstOrNull { it.id == down.id } ?: break
                    if (pointer.isConsumed) break
                    val hit = stopAt(pointer.position.x)
                    if (hit != next) { next = hit; showCurrent(next) }
                    pointer.consume()
                    if (!pointer.pressed) { released = true; break }
                } while (true)
            } finally {
                if (released) commitCurrent(next) else cancelCurrent()
            }
        }
    }) {
        val inset = 6.dp.toPx()
        val length = (size.width - 2 * inset).coerceAtLeast(1f)
        val mid = size.height / 2f
        val railHeight = 10.dp.toPx()
        val corner = CornerRadius(railHeight / 2)
        val topLeft = Offset(inset, mid - corner.y)
        drawRoundRect(rail, topLeft, Size(length, railHeight), corner)
        val fill = length * position.value
        val time = burst.value
        if (fill > 0f) {
            val rect = Rect(topLeft, Size(fill, railHeight))
            drawRoundRect(Brush.horizontalGradient(*paint.gradient, startX = inset, endX = inset + fill), topLeft, rect.size, corner)
            if (time < 1f) {
                val race = cometEase.transform(time)
                val width = fill * .58f
                val x = inset + (-.95f + 2.9f * race) * width
                clipPath(Path().apply { addRoundRect(RoundRect(rect, corner)) }) {
                    drawRect(Brush.horizontalGradient(0f to Color.Transparent, .52f to Color.White.copy(alpha = .78f),
                        1f to Color.Transparent, startX = x, endX = x + width),
                        Offset(x, topLeft.y), Size(width, railHeight), alpha = .95f * (1f - race))
                }
            }
        }
        stops.indices.forEach { i ->
            val fractionAtTick = i.toFloat() / stops.lastIndex.coerceAtLeast(1)
            drawCircle(Color.White.copy(if (i <= index) .92f else .72f), 3.dp.toPx(),
                Offset(inset + 3.dp.toPx() + (length - 6.dp.toPx()) * fractionAtTick, mid))
        }
        if (index < 0) return@Canvas
        val thumb = Offset(inset + fill, mid)
        val scale = popScale(time, .16f, 240f)
        val radius = 11.dp.toPx() * scale
        val glow = radius + 7.dp.toPx()
        val under = thumb + Offset(0f, 3.dp.toPx())
        drawCircle(Brush.radialGradient(listOf(ink.value.copy(.30f), ink.value.copy(.16f), Color.Transparent), under, glow), glow, under)
        if (time * 540f < 520f) {
            val wave = cometEase.transform(time * 540f / 520f)
            drawCircle(ink.value.copy(alpha = .72f * (1f - wave)), (17.dp.toPx() * scale) * (.65f + 1.3f * wave),
                thumb, style = Stroke(2.dp.toPx()))
        }
        drawCircle(ink.value, radius, thumb)
        drawCircle(Color.White, radius - 2.5.dp.toPx() * scale, thumb)
    }
}
