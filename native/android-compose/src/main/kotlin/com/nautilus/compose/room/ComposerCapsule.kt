package com.nautilus.compose.room

import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.*
import androidx.compose.ui.platform.*
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.ports.HostSessionSnapshot
import com.nautilus.compose.theme.LocalStudyRoomMaterial
import dev.chrisbanes.haze.HazeState

private val silkEase = CubicBezierEasing(.19f, 1f, .22f, 1f)

@Composable internal fun ComposerCapsule(
    state: RoomState, session: HostSessionSnapshot, haze: HazeState, scrollGlint: Float,
    effective: JsonObject?, voice: VoiceState, visible: Boolean, canConfigure: Boolean, plusOpen: Boolean,
    micEnabled: Boolean, canSend: Boolean, interrupt: Boolean, edit: (String) -> Unit,
    plus: () -> Unit, models: () -> Unit, clock: () -> Unit, microphone: () -> Unit, send: () -> Unit,
    hasAttachments: Boolean, attachments: @Composable () -> Unit,
) {
    val material = LocalStudyRoomMaterial.current
    val c = material.colors
    val density = LocalDensity.current
    val focus = LocalFocusManager.current
    var inputFocused by remember { mutableStateOf(false) }
    val imeInsets = WindowInsets.ime
    val imeVisible by remember(density, imeInsets) {
        derivedStateOf { imeInsets.getBottom(density) > 0 }
    }
    var keyboardWasVisible by remember { mutableStateOf(false) }
    LaunchedEffect(imeVisible) {
        if (!imeVisible && keyboardWasVisible && inputFocused) focus.clearFocus()
        keyboardWasVisible = imeVisible
    }

    val reduced = reducedMotion()
    val expanded = inputFocused || state.draft.isNotEmpty() || hasAttachments
    val progress by animateFloatAsState(if (expanded) 1f else 0f, tween(if (reduced) 0 else 420, easing = silkEase), label = "输入栏展开")
    val clockMotion by animateFloatAsState(if (expanded) 1f else 0f,
        tween(if (reduced) 0 else 420, delayMillis = if (expanded && !reduced) 55 else 0, easing = silkEase), label = "计时入口")
    val clockOpacity by animateFloatAsState(if (expanded) 1f else 0f,
        tween(if (reduced) 0 else 220, delayMillis = if (expanded && !reduced) 55 else 0), label = "计时入口显隐")
    var textHeight by remember { mutableStateOf(24.dp) }
    val expandedHeight by animateDpAsState(maxOf(94.dp, 66.dp + textHeight), tween(if (reduced) 0 else 420, easing = silkEase), label = "输入行高")
    val attachmentSpace by animateDpAsState(if (hasAttachments) 40.dp else 0.dp,
        tween(if (reduced) 0 else 420, easing = silkEase), label = "附件行")
    val height = 54.dp + (expandedHeight - 54.dp) * progress + attachmentSpace
    val radius = (27 - progress).dp
    val pale = Color.White.copy(alpha = if (session.isNight) .11f else .56f)
    val edge = Color.White.copy(alpha = if (session.isNight) .16f else .85f)
    val plusAngle by animateFloatAsState(if (plusOpen) 45f else 0f, tween(if (reduced) 0 else 220, easing = silkEase), label = "工具")
    val modelId = effective?.stringOrNull("model_id")
    val brandFlip = remember { Animatable(0f) }
    var lastModel by remember { mutableStateOf(modelId) }
    LaunchedEffect(modelId) {
        val flipped = lastModel != null && lastModel != modelId
        lastModel = modelId
        if (flipped && !reduced) { brandFlip.snapTo(0f); brandFlip.animateTo(360f, tween(450)) }
    }

    BoxWithConstraints(Modifier.fillMaxWidth().height(height)) {
        ComposerGlass(session, haze, radius, state.busy, scrollGlint)
        // One text field and one copy of each control survive every point of the morph.
        val fieldStart = (52 - 36 * progress).dp
        val fieldEnd = (134 - 118 * progress).dp
        val fieldTop = (15 - 3 * progress).dp + attachmentSpace
        if (hasAttachments) Box(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 8.dp)
            .height(attachmentSpace).clipToBounds(), contentAlignment = Alignment.CenterStart) { attachments() }
        BasicTextField(state.draft, edit,
            Modifier.fillMaxWidth().padding(start = fieldStart, end = fieldEnd, top = fieldTop)
                .heightIn(min = 24.dp, max = (24 + 88 * progress).dp)
                .onFocusChanged { inputFocused = it.isFocused }.semantics { contentDescription = "消息" },
            readOnly = !visible, textStyle = TextStyle(color = c.ink, fontSize = 15.5.sp,
                fontWeight = FontWeight.Medium, lineHeight = 23.sp),
            maxLines = 5, cursorBrush = SolidColor(c.blue),
            onTextLayout = { textHeight = with(density) { it.size.height.toDp().coerceIn(24.dp, 112.dp) } },
            decorationBox = { field -> Box(contentAlignment = Alignment.CenterStart) {
                if (state.draft.isEmpty()) Text("输入消息", color = c.inkSecondary.copy(alpha = .78f), fontSize = 15.5.sp)
                field()
            } })
        Box(Modifier.align(Alignment.BottomStart).offset(9.dp, (-9).dp).size(36.dp)
            .clip(CircleShape).background(if (plusOpen) c.blue else pale).border(.7.dp, edge, CircleShape)
            .clickable(visible, onClick = plus), contentAlignment = Alignment.Center) {
            Icon(StudyIcons.Plus, "更多工具", Modifier.size(19.dp).rotate(plusAngle), tint = if (plusOpen) c.bg else c.blue)
        }
        val closedModelStart = maxWidth - 128.dp
        Box(Modifier.align(Alignment.BottomStart)
            .offset(closedModelStart + (51.dp - closedModelStart) * progress, (-9).dp)
            .size(36.dp).clip(CircleShape).clickable(canConfigure, onClick = models)
            .semantics { contentDescription = "选择模型与思考强度" }, contentAlignment = Alignment.Center) {
            ModelReasoningArc(effective)
            StaticBrandIcon(effective?.modelBrand(), Modifier.size(20.dp).graphicsLayer { rotationY = brandFlip.value })
        }
        val clockTarget = if (expanded && visible) Modifier.clickable(onClick = clock).semantics { contentDescription = "学习计时" }
            else Modifier.clearAndSetSemantics {}
        Box(Modifier.align(Alignment.BottomStart).offset((83 + 8 * clockMotion).dp, (-10).dp).size(34.dp)
            .graphicsLayer { alpha = clockOpacity; scaleX = .76f + .24f * clockMotion; scaleY = scaleX }
            .clip(CircleShape).then(clockTarget), contentAlignment = Alignment.Center) {
            Icon(StudyIcons.Clock3, null, Modifier.size(19.dp), tint = c.blue)
        }
        Box(Modifier.align(Alignment.BottomEnd).offset((-50).dp, (-10).dp).size(34.dp).drawBehind {
            if (voice.phase == VoicePhase.Listening) drawCircle(c.blue.copy(alpha = .14f + .24f * voice.level),
                radius = (16.dp + 6.dp * voice.level).toPx())
        }.clip(CircleShape).background(pale).border(.7.dp, edge, CircleShape).clickable(micEnabled, onClick = microphone),
            contentAlignment = Alignment.Center) {
            Icon(StudyIcons.Mic, "语音输入", Modifier.size(16.dp), tint = c.blue)
        }
        Box(Modifier.align(Alignment.BottomEnd).offset((-9).dp, (-9).dp).size(36.dp)
            .alpha(if (canSend) 1f else .62f).shadow(3.dp, CircleShape).clip(CircleShape)
            .background(if (interrupt) Color(0xFFD73520) else material.sendBg).clickable(canSend, onClick = send),
            contentAlignment = Alignment.Center) {
            Icon(if (interrupt) StudyIcons.Zap else if (state.busy) StudyIcons.SquareFilled else StudyIcons.ArrowUp,
                if (interrupt) "立即打断并发送" else if (state.busy) "停止生成" else "发送",
                Modifier.size(if (interrupt) 18.dp else if (state.busy) 13.dp else 19.dp), tint = Color.White)
        }
    }
}
