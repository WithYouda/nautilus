package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.shadow.Shadow
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInWindow
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.theme.LocalNautilusColors
import com.nautilus.compose.theme.LocalStudyReadingStyle
import com.nautilus.compose.theme.LocalStudyRoomMaterial
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

internal val userBubbleEndInset = 5.dp
internal val userDockEdge = Alignment.End

private val timeOnly = DateTimeFormatter.ofPattern("HH:mm:ss", java.util.Locale.ROOT)
private val fullDate = DateTimeFormatter.ofPattern("yyyy年M月d日 HH:mm:ss", java.util.Locale.ROOT)

internal fun formatUserMessageTimestamp(isoText: String?, now: ZonedDateTime = ZonedDateTime.now()): String {
    val sent = isoText?.let { runCatching { ZonedDateTime.parse(it).withZoneSameInstant(now.zone) }.getOrNull() } ?: return ""
    return if (sent.toLocalDate() == now.toLocalDate()) "今天 ${sent.format(timeOnly)}" else sent.format(fullDate)
}

@Composable
private fun UserBubble(night: Boolean, modifier: Modifier, editing: Boolean = false, lift: () -> Float = { 0f },
                       interaction: Modifier = Modifier, content: @Composable (TextStyle) -> Unit) {
    val c = LocalNautilusColors.current
    val reading = LocalStudyReadingStyle.current
    val material = LocalStudyRoomMaterial.current
    val shape = RoundedCornerShape(topStart = 22.dp, topEnd = 22.dp, bottomEnd = 7.dp, bottomStart = 22.dp)
    val aura = remember(material) {
        object : ShaderBrush() {
            override fun createShader(size: Size): Shader {
                // CSS 130deg is measured clockwise from the upward vertical.
                val direction = Offset(.76604444f, .6427876f)
                val half = direction * ((size.width * direction.x + size.height * direction.y) / 2f)
                val middle = Offset(size.width / 2f, size.height / 2f)
                return LinearGradientShader(middle - half, middle + half,
                    listOf(material.auraWarm, material.auraMiddle, material.auraCool))
            }
        }
    }
    Box(modifier.padding(end = userBubbleEndInset, bottom = 5.dp)
        .dropShadow(shape, Shadow(radius = 8.dp, brush = aura, offset = DpOffset(3.dp, 3.5.dp), alpha = .72f))
        .dropShadow(shape, Shadow(radius = 16.dp, color = Color(0x0D182530), offset = DpOffset(0.dp, 4.dp)))) {
        Box(Modifier.graphicsLayer {
            this.shape = shape
            shadowElevation = (8f * lift()).dp.toPx()
            ambientShadowColor = if (night) Color.Black else material.auraCool
            spotShadowColor = ambientShadowColor
        }.background(material.bubbleBg, shape)
            .innerShadow(shape, Shadow(radius = 0.dp, color = Color.White.copy(alpha = .35f), offset = DpOffset(0.dp, 1.dp)))
            .border(1.dp, if (editing) c.blue.copy(alpha = .45f) else material.bubbleBorder, shape)
            .clip(shape).then(interaction).padding(horizontal = 16.dp, vertical = 11.dp)) {
            content(LocalTextStyle.current.copy(color = c.ink, fontFamily = reading.fontFamily,
                fontSize = reading.sizeSp.sp, letterSpacing = reading.trackSp.sp,
                lineHeight = (reading.sizeSp * reading.leading).sp))
        }
    }
}

@Composable
internal fun UserMessageRow(message: RoomMessage, night: Boolean, lifted: Boolean, canLift: Boolean,
                            editing: TextFieldValue?, change: (TextFieldValue) -> Unit, cancel: () -> Unit,
                            send: () -> Unit, copy: (String) -> Unit, reportBottom: (Float) -> Unit, awaken: (Float) -> Unit) {
    val c = LocalNautilusColors.current
    var origin by remember(message.id) { mutableFloatStateOf(0f) }
    BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
        val rowWidth = maxWidth
        Column(if (editing == null) Modifier else Modifier.onGloballyPositioned {
            reportBottom(it.positionInWindow().y + it.size.height)
        }, horizontalAlignment = Alignment.End) {
            if (editing == null) {
                UserBubble(night, Modifier.widthIn(max = rowWidth * .82f)
                    .onGloballyPositioned { origin = it.positionInWindow().y }.alpha(if (lifted) 0f else 1f),
                    interaction = Modifier.combinedClickable(onClick = {}, onLongClickLabel = "复制全文",
                        onLongClick = { copy(message.content) }, onDoubleClick = if (canLift) ({ awaken(origin) }) else null)) {
                    Text(message.content, style = it)
                }
            } else {
                val requester = remember { FocusRequester() }
                UserBubble(night, Modifier.width(rowWidth * .88f), editing = true) { style ->
                    BasicTextField(editing, change, Modifier.fillMaxWidth().focusRequester(requester),
                        textStyle = style, cursorBrush = SolidColor(c.blue), maxLines = 8)
                }
                LaunchedEffect(message.id) { requester.requestFocus() }
                Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.height(34.dp).clip(CircleShape).background(c.card).border(1.dp, c.line, CircleShape)
                        .clickable(onClick = cancel).padding(horizontal = 14.dp), contentAlignment = Alignment.Center) {
                        Text("取消", color = c.inkSecondary, fontSize = 13.sp)
                    }
                    val enabled = editing.text.isNotBlank()
                    Box(Modifier.size(34.dp).clip(CircleShape).background(if (enabled) c.blue else c.line)
                        .clickable(enabled, onClick = send), contentAlignment = Alignment.Center) {
                        Icon(StudyIcons.ArrowUp, "发送", Modifier.size(21.dp), tint = if (night) Color(0xFF0F1722) else Color.White)
                    }
                }
            }
        }
    }
}

@Composable
internal fun ImmersiveUserBubbleOverlay(message: RoomMessage, origin: Int, night: Boolean, canEdit: Boolean,
                                       copy: (String) -> Unit, onEdit: () -> Unit, onClosing: () -> Unit, onDismiss: () -> Unit) {
    val c = LocalNautilusColors.current
    MessageLiftOverlay(message, origin, 0.dp, onClosing, onDismiss) { lift, dock, close ->
        val available = with(LocalDensity.current) {
            (constraints.maxWidth - 2 * 14.dp.roundToPx()).coerceAtLeast(0).toDp()
        }
        val bubbleLimit = (maxHeight - 100.dp).coerceAtLeast(0.dp)
        Column(Modifier.width(available), horizontalAlignment = userDockEdge) {
            UserBubble(night, Modifier.align(Alignment.End).widthIn(max = available * .82f), lift = { lift.value }) {
                Box(Modifier.heightIn(max = bubbleLimit).verticalScroll(rememberScrollState())) {
                    SelectionContainer { Text(message.content, style = it) }
                }
            }
            Spacer(Modifier.height(10.dp))
            Row(Modifier.padding(end = userBubbleEndInset).then(dock).shadow(10.dp, CircleShape).clip(CircleShape).background(if (night) Color(0xFF182434) else Color.White)
                .border(1.dp, c.line, CircleShape).padding(horizontal = 14.dp, vertical = 7.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                val stamp = remember(message.fields) { formatUserMessageTimestamp(message.fields.stringOrNull("created_at")) }
                if (stamp.isNotEmpty()) {
                    Text(stamp, fontSize = 12.sp, color = c.inkSecondary, style = TextStyle(fontFeatureSettings = "tnum"))
                    Spacer(Modifier.size(1.dp, 14.dp).background(c.line))
                }
                Box(Modifier.size(36.dp).clip(CircleShape).clickable { copy(message.content); close(null) }, contentAlignment = Alignment.Center) {
                    Icon(StudyIcons.Copy, "复制", Modifier.size(18.dp), tint = c.ink)
                }
                Box(Modifier.size(36.dp).clip(CircleShape).clickable(canEdit, onClick = onEdit), contentAlignment = Alignment.Center) {
                    Icon(StudyIcons.Pencil, "编辑", Modifier.size(18.dp), tint = if (canEdit) c.ink else c.inkSecondary)
                }
            }
        }
    }
}
