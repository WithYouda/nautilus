package com.nautilus.compose.room

import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.*
import androidx.compose.ui.unit.*
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.theme.LocalNautilusColors
import com.nautilus.compose.theme.LocalStudyRoomMaterial
import dev.chrisbanes.haze.*

internal class ContextColors(val night: Boolean, warm: Boolean) {
    val ink = if (night) Color(0xFFECF2F8) else Color(0xFF16232E)
    val secondary = if (night) Color(0xFF98AAB9) else Color(0xFF5B6D7C)
    val muted = if (night) Color(0xFF788B9C) else Color(0xFF7C8D9C)
    val blue = if (night) Color(0xFF66A3D2) else Color(0xFF26547C)
    val red = if (night) Color(0xFFFF7A6B) else Color(0xFFD73520)
    val amber = if (night) Color(0xFFE2A164) else Color(0xFFB06526)
    val surface = if (night) Color(0xFF182332) else if (warm) Color(0xFFEFE8D8) else Color(0xFFF4F6F9)
    val sheet = if (night) Color(0xFF151F2D) else if (warm) Color(0xFFFBF8F1) else Color.White
    val line = ink.copy(alpha = if (night) .11f else .10f)
    val strong = ink.copy(alpha = if (night) .20f else .17f)
    val glass = when { night -> Color(0xFF162130).copy(alpha = .78f); warm -> Color(0xFFFAF5EA).copy(alpha = .82f); else -> Color.White.copy(alpha = .8f) }
    val glassBorder = if (warm) Color(0xFF705634).copy(alpha = .14f) else ink.copy(alpha = if (night) .14f else .12f)
    fun tone(value: String?) = when (value) { "high" -> red; "warn" -> amber; else -> blue }
}
@Composable internal fun contextColors(): ContextColors {
    val night = LocalNautilusColors.current.bg.luminance() < .35f
    val warm = LocalStudyRoomMaterial.current.id == "B2"
    return remember(night, warm) { ContextColors(night, warm) }
}

@Composable internal fun ContextText(label: String, size: Double, color: Color, modifier: Modifier = Modifier,
                                     weight: FontWeight = FontWeight.Normal, mono: Boolean = false) {
    Text(label, modifier, color = color, style = TextStyle(fontSize = size.sp, lineHeight = (size * 1.35).sp,
        fontFamily = if (mono) FontFamily.Monospace else FontFamily.SansSerif, fontWeight = weight, fontFeatureSettings = "tnum"))
}

@Composable internal fun ContextRingPill(state: ContextStatus?, haze: HazeState, enabled: Boolean, open: () -> Unit) {
    val c = contextColors()
    val tone = c.tone(state?.tone)
    val fill = if (state?.tone == "high") lerp(c.glass, c.red, .07f) else c.glass
    val stroke = when (state?.tone) { "high" -> lerp(c.glassBorder, c.red, .38f); "warn" -> lerp(c.glassBorder, c.amber, .34f); else -> c.glassBorder }
    val proportion = state?.run { triggerRatio ?: windowRatio }?.coerceIn(.05, 1.0)?.toFloat() ?: 0f
    val ratio by animateFloatAsState(proportion, tween(if (reducedMotion()) 0 else 420, easing = roomSilk), label = "上下文占用")
    val text = state?.total?.let { contextTokens(it) } ?: "—"
    Row(Modifier.height(32.dp).shadow(2.dp, CircleShape).clip(CircleShape)
        .hazeEffect(haze, HazeStyle(backgroundColor = c.sheet, tint = HazeTint(fill), blurRadius = 14.dp, noiseFactor = 0f))
        .border(1.dp, stroke, CircleShape).clickable(enabled, role = Role.Button, onClick = open)
        .semantics { contentDescription = "上下文占用与压缩，$text" }.padding(start = 7.dp, end = 9.dp),
        horizontalArrangement = Arrangement.spacedBy(5.5.dp), verticalAlignment = Alignment.CenterVertically) {
        Canvas(Modifier.size(16.dp)) {
            val radius = size.minDimension * .375f
            val arcSize = Size(radius * 2, radius * 2)
            val inset = Offset(center.x - radius, center.y - radius)
            val width = size.minDimension * .11f
            drawCircle(c.strong, radius, style = Stroke(width))
            if (ratio > 0f) drawArc(tone, -90f, ratio * 360f, false, inset, arcSize, style = Stroke(width, cap = StrokeCap.Round))
        }
        ContextText(text, 11.4, if (state?.tone in setOf("warn", "high")) tone else c.secondary, weight = FontWeight.SemiBold, mono = true)
    }
}

@Composable internal fun CompactionDivider(open: () -> Unit) {
    val c = contextColors()
    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp).alpha(.82f).clickable(role = Role.Button, onClick = open)
        .padding(horizontal = 2.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Spacer(Modifier.weight(1f).height(1.dp).background(c.strong))
        ContextText("已压缩", 11.2, c.muted, weight = FontWeight.Medium)
        Spacer(Modifier.weight(1f).height(1.dp).background(c.strong))
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable internal fun ContextChips(choices: Map<String,String>, selected: String, enabled: Boolean, change: (String) -> Unit) {
    val c = contextColors()
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        choices.forEach { (key, label) ->
            val active = key == selected
            Box(Modifier.clip(CircleShape).background(if (active) c.blue else c.surface)
                .border(1.dp, if (active) c.blue else c.strong, CircleShape).clickable(enabled, role = Role.RadioButton) { change(key) }
                .semantics { this.selected = active }.padding(horizontal = 11.dp, vertical = 6.dp)) {
                ContextText(label, 12.0, if (active) Color.White else c.ink, weight = FontWeight.Medium)
            }
        }
    }
}

@Composable internal fun ContextField(value: String, change: (String) -> Unit, hint: String, modifier: Modifier = Modifier,
                                      single: Boolean = true, mono: Boolean = false, enabled: Boolean = true) {
    val c = contextColors()
    var focused by remember { mutableStateOf(false) }
    val shape = RoundedCornerShape(if (single) 11.dp else 12.dp)
    val style = TextStyle(fontSize = 13.sp, lineHeight = 20.sp, color = c.ink,
        fontFamily = if (mono) FontFamily.Monospace else FontFamily.SansSerif)
    BasicTextField(value, change, modifier.then(if (single) Modifier.heightIn(min = 38.dp) else Modifier.height(170.dp))
        .clip(shape).background(c.surface).border(1.dp, if (focused) c.blue else c.strong, shape)
        .onFocusChanged { focused = it.isFocused }.semantics { contentDescription = hint }.padding(horizontal = 11.dp, vertical = 8.dp),
        singleLine = single, enabled = enabled, textStyle = style, cursorBrush = SolidColor(c.blue),
        decorationBox = { inner -> Box(contentAlignment = if (single) Alignment.CenterStart else Alignment.TopStart) {
            if (value.isEmpty()) Text(hint, color = c.muted, style = style)
            inner()
        } })
}

internal fun compactChoices(inherit: String, settings: Boolean = false) = linkedMapOf(
    "inherit" to inherit, "200000" to if (settings) "200K" else "200k",
    "560000" to if (settings) "560K" else "560k", "custom" to "自定义", "off" to "关闭")
