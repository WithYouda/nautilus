package com.nautilus.compose.room

import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.LocalTextSelectionColors
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.text.selection.TextSelectionColors
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.awaitCancellation

private val overlayEase = CubicBezierEasing(.22f, 1f, .36f, 1f)

internal fun immersiveOverlayTopPx(originTopPx: Float, overlayHeightPx: Float, topSafePx: Float, bottomSafePx: Float): Float {
    val lastTop = (bottomSafePx - overlayHeightPx).coerceAtLeast(topSafePx)
    return originTopPx.coerceIn(topSafePx, lastTop)
}

@Composable
internal fun ImmersiveAnswerOverlay(
    message: RoomMessage, originTopPx: Int, canRegenerate: Boolean, retry: () -> Unit,
    copy: (String) -> Unit, canBranch: Boolean, createBranch: () -> Unit,
    onClosing: () -> Unit = {}, onDismiss: () -> Unit,
) {
    val c = LocalNautilusColors.current
    val night = c.card != Color.White
    val reduced = reducedMotion()
    val lift = remember(message.id) { Animatable(if (reduced) 1f else 0f) }
    var closing by remember(message.id) { mutableStateOf(false) }
    var thinkingOpen by remember(message.id) { mutableStateOf(false) }
    var afterClose by remember(message.id) { mutableStateOf<(() -> Unit)?>(null) }
    val dismiss by rememberUpdatedState(onDismiss)
    fun close(action: (() -> Unit)? = null) {
        if (closing) return
        afterClose = action
        closing = true
        thinkingOpen = false
        onClosing()
    }
    BackHandler { close() }
    LaunchedEffect(message.id, closing, reduced) {
        val target = if (closing) 0f else 1f
        if (reduced) lift.snapTo(target) else lift.animateTo(target, tween(340, easing = overlayEase))
        if (closing) {
            dismiss()
            afterClose?.invoke()
        }
    }

    val liftColor = if (night) Color(0xFF162232) else Color.White
    val hasProcess = remember(message) { processRows(message).isNotEmpty() }
    val scrim = if (night) Color(0x8F04080E) else Color(0x2E0F1B28)
    val shape = RoundedCornerShape(14.dp)
    BoxWithConstraints(Modifier.fillMaxSize()) {
        // The room host has already removed system insets. These are the additional breathing spaces.
        val safeBand = (maxHeight - 12.dp - 16.dp).coerceAtLeast(0.dp)
        val bodyLimit = minOf(205.dp, safeBand * .28f)
        val proseLimit by animateDpAsState(if (thinkingOpen) 335.dp else 495.dp,
            tween(if (reduced) 0 else 340, easing = overlayEase), label = "正文视窗")
        val cardWidth = (maxWidth - 20.dp).coerceAtLeast(0.dp)
        val cardLimit = (safeBand - 60.dp).coerceAtLeast(0.dp)
        val density = LocalDensity.current
        val rise = with(density) { 8.dp.roundToPx() }
        val openMs = if (reduced) 0 else 360
        val closeMs = if (reduced) 0 else 300
        val selection = remember(c.blue) { TextSelectionColors(c.blue, c.blue.copy(alpha = .24f)) }

        Box(Modifier.fillMaxSize().graphicsLayer { alpha = lift.value }.background(scrim)
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null,
                onClickLabel = "收起浮起回答", onClick = { close() }))

        Layout(modifier = Modifier.fillMaxSize(), content = {
            Column(Modifier.width(cardWidth), horizontalAlignment = Alignment.CenterHorizontally) {
                // Keep taps on the padding of these surfaces out of the scrim hit path;
                // child gestures (including native text selection and scrolling) retain ownership.
                Column(Modifier.fillMaxWidth().heightIn(max = cardLimit)
                    .shadow(14.dp, shape).clip(shape).background(liftColor)
                    .border(1.dp, if (night) Color.White.copy(alpha = .15f) else Color(0x1C25557A), shape)
                    .pointerInput(Unit) { awaitCancellation() }.padding(horizontal = 15.dp, vertical = 14.dp)) {
                    AnimatedVisibility(thinkingOpen,
                        enter = expandVertically(tween(openMs, easing = overlayEase), expandFrom = Alignment.Top) +
                            slideInVertically(tween(openMs, easing = overlayEase)) { -rise } +
                            fadeIn(tween(if (reduced) 0 else 240)),
                        exit = shrinkVertically(tween(closeMs, easing = overlayEase), shrinkTowards = Alignment.Top) +
                            slideOutVertically(tween(closeMs, easing = overlayEase)) { -rise } +
                            fadeOut(tween(if (reduced) 0 else 180))) {
                        Column(Modifier.padding(bottom = 12.dp)) {
                            StudyProcessCard(message, immersiveBodyMaxHeight = bodyLimit)
                        }
                    }
                    ImmersiveScrollWindow(proseLimit, liftColor, "immersive_answer_prose") {
                        CompositionLocalProvider(LocalTextSelectionColors provides selection) {
                            SelectionContainer { StudyMarkdown(message, copy) }
                        }
                    }
                }
                Spacer(Modifier.height(10.dp))
                val dockColor = if (night) Color(0xF5182434) else Color.White.copy(alpha = .96f)
                val dockBorder = if (night) Color.White.copy(alpha = .15f) else c.blue.copy(alpha = .12f)
                Row(Modifier.testTag("immersive_answer_actions").shadow(10.dp, CircleShape).clip(CircleShape)
                    .background(dockColor).border(1.dp, dockBorder, CircleShape)
                    .pointerInput(Unit) { awaitCancellation() }.padding(horizontal = 16.dp, vertical = 7.dp)) {
                    ReplyActions(message, canRegenerate, { close(retry) }, copy, canBranch, { close(createBranch) },
                        thinkingOpen, if (hasProcess) ({ if (!closing) thinkingOpen = !thinkingOpen }) else null)
                }
            }
        }) { measurables, constraints ->
            val group = measurables.single().measure(constraints.copy(minWidth = 0, minHeight = 0))
            val safeTop = 12.dp.toPx()
            val safeBottom = constraints.maxHeight - 16.dp.toPx()
            // Measure card and dock together on every fold frame. A short answer stays at its
            // original Y until its actual content needs the space above or below it.
            val top = immersiveOverlayTopPx(originTopPx.toFloat(), group.height.toFloat(), safeTop, safeBottom)
            layout(constraints.maxWidth, constraints.maxHeight) {
                group.placeWithLayer((constraints.maxWidth - group.width) / 2, 0) {
                    val progress = lift.value
                    transformOrigin = TransformOrigin(.5f, 0f)
                    translationY = originTopPx + (top - originTopPx) * progress
                    scaleX = .985f + .015f * progress
                    scaleY = scaleX
                    alpha = progress
                }
            }
        }
    }
}

@Composable
internal fun ImmersiveScrollWindow(maxHeight: Dp, surface: Color, tag: String, content: @Composable () -> Unit) {
    val scroll = rememberScrollState()
    val fade = animateFloatAsState(if (scroll.canScrollForward) 1f else 0f, tween(180), label = "底部渐隐")
    Box(Modifier.fillMaxWidth().heightIn(max = maxHeight)) {
        Box(Modifier.fillMaxWidth().testTag(tag).verticalScroll(scroll)) { content() }
        Spacer(Modifier.matchParentSize().drawWithCache {
            val y = (size.height - 28.dp.toPx()).coerceAtLeast(0f)
            val brush = Brush.verticalGradient(0f to surface.copy(alpha = 0f), .92f to surface,
                1f to surface, startY = y, endY = size.height.coerceAtLeast(y + 1f))
            onDrawBehind { if (fade.value > 0f) drawRect(brush, alpha = fade.value) }
        })
    }
}
