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
import androidx.compose.ui.layout.layout
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.awaitCancellation

internal val overlayEase = CubicBezierEasing(.22f, 1f, .36f, 1f)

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
    var thinkingOpen by remember(message.id) { mutableStateOf(false) }
    val liftColor = if (night) Color(0xFF162232) else Color.White
    val hasProcess = remember(message) { processRows(message).isNotEmpty() }
    val shape = RoundedCornerShape(14.dp)
    var settling by remember(message.id) { mutableStateOf(false) }
    MessageLiftOverlay(message, originTopPx, 12.dp, onClosing = { settling = true; thinkingOpen = false; onClosing() },
        onDismiss = onDismiss) { lift, dockModifier, close ->
        // The room host has already removed system insets. These are the additional breathing spaces.
        val safeBand = (maxHeight - 12.dp - 16.dp).coerceAtLeast(0.dp)
        val bodyLimit = minOf(205.dp, safeBand * .28f)
        val proseLimit by animateDpAsState(if (thinkingOpen) 335.dp else 495.dp,
            tween(if (reduced) 0 else 340, easing = overlayEase), label = "正文视窗")
        // Nominal width is maxWidth - 8.dp. Round the list and prose insets individually
        // so the resting and lifted line boxes also match at fractional screen densities.
        val cardWidth = with(LocalDensity.current) {
            (constraints.maxWidth - 2 * (14.dp.roundToPx() - 10.dp.roundToPx())).coerceAtLeast(0).toDp()
        }
        val cardLimit = (safeBand - 60.dp).coerceAtLeast(0.dp)
        val density = LocalDensity.current
        val rise = with(density) { 8.dp.roundToPx() }
        val openMs = if (reduced) 0 else 360
        val closeMs = if (reduced) 0 else 300
        val selection = remember(c.blue) { TextSelectionColors(c.blue, c.blue.copy(alpha = .24f)) }

        Column(Modifier.width(cardWidth), horizontalAlignment = Alignment.CenterHorizontally) {
            // Keep taps on the padding of these surfaces out of the scrim hit path;
            // child gestures (including native text selection and scrolling) retain ownership.
            val chrome = animateFloatAsState(if (settling) 0f else if (lift.value > 0f) 1f else 0f,
                tween(if (reduced) 0 else if (settling) 135 else 260,
                    easing = if (settling) FastOutLinearInEasing else overlayEase), label = "回答卡片背景")
            Box(Modifier.fillMaxWidth().heightIn(max = cardLimit).pointerInput(Unit) { awaitCancellation() }) {
                // Allocate shadow gutters inside the offscreen texture. The foreground keeps its original bounds.
                Spacer(Modifier.matchParentSize().layout { measurable, limits ->
                    val gutter = 24.dp.roundToPx()
                    val layer = measurable.measure(Constraints.fixed(limits.maxWidth + 2 * gutter, limits.maxHeight + 2 * gutter))
                    layout(limits.maxWidth, limits.maxHeight) { layer.place(-gutter, -gutter) }
                }.graphicsLayer { alpha = chrome.value; compositingStrategy = CompositingStrategy.Offscreen }
                    .padding(24.dp).shadow(14.dp, shape).background(liftColor, shape)
                    .border(1.dp, if (night) Color.White.copy(alpha = .15f) else Color(0x1C25557A), shape))
                Column(Modifier.fillMaxWidth().clip(shape).padding(horizontal = 10.dp, vertical = 12.dp)) {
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
                            SelectionContainer { StudyMarkdown(message, immersiveMode = true, immediate = true, copy = copy) }
                        }
                    }
                }
            }
            Spacer(Modifier.height(10.dp))
            val dockColor = if (night) Color(0xF5182434) else Color.White.copy(alpha = .96f)
            val dockBorder = if (night) Color.White.copy(alpha = .15f) else c.blue.copy(alpha = .12f)
            Row(dockModifier.testTag("immersive_answer_actions").shadow(10.dp, CircleShape).clip(CircleShape)
                .background(dockColor).border(1.dp, dockBorder, CircleShape)
                .pointerInput(Unit) { awaitCancellation() }.padding(horizontal = 16.dp, vertical = 7.dp)) {
                ReplyActions(message, canRegenerate, { close(retry) }, copy, canBranch, { close(createBranch) },
                    thinkingOpen, if (hasProcess) ({ thinkingOpen = !thinkingOpen }) else null)
            }
        }
    }
}

@Composable
internal fun MessageLiftOverlay(
    message: RoomMessage, originTopPx: Int, contentInset: Dp,
    onClosing: () -> Unit, onDismiss: () -> Unit,
    content: @Composable BoxWithConstraintsScope.(State<Float>, Modifier, ((() -> Unit)?) -> Unit) -> Unit,
) {
    val reduced = reducedMotion()
    val lift = remember(message.id) { Animatable(if (reduced) 1f else 0f) }
    var closing by remember(message.id) { mutableStateOf(false) }
    var afterClose by remember(message.id) { mutableStateOf<(() -> Unit)?>(null) }
    val dismiss by rememberUpdatedState(onDismiss)
    fun close(action: (() -> Unit)? = null) {
        if (closing) return
        afterClose = action
        closing = true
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

    val night = LocalNautilusColors.current.card != Color.White
    val scrim = if (night) Color(0x8F04080E) else Color(0x2E0F1B28)
    val dock = animateFloatAsState(if (closing) 0f else lift.targetValue,
        tween(if (reduced) 0 else if (closing) 140 else 240, easing = overlayEase), label = "浮动操作")
    BoxWithConstraints(Modifier.fillMaxSize()) {
        Box(Modifier.fillMaxSize().graphicsLayer { alpha = lift.value }.background(scrim)
            .clickable(interactionSource = remember { MutableInteractionSource() }, indication = null,
                onClickLabel = "收起", onClick = { close() }))
        val dockModifier = Modifier.graphicsLayer {
            alpha = dock.value
            translationY = -8.dp.toPx() * (1f - dock.value)
            scaleX = .95f + .05f * dock.value
            scaleY = scaleX
        }
        Layout(modifier = Modifier.fillMaxSize(), content = {
            content(lift.asState(), dockModifier, ::close)
        }) { measurables, constraints ->
            val group = measurables.single().measure(constraints.copy(minWidth = 0, minHeight = 0))
            val safeTop = 12.dp.toPx()
            val safeBottom = constraints.maxHeight - 16.dp.toPx()
            // Measure card and dock together on every fold frame. A short answer stays at its
            // original Y until its actual content needs the space above or below it.
            val exactStartTop = originTopPx - contentInset.roundToPx().toFloat()
            val top = immersiveOverlayTopPx(exactStartTop, group.height.toFloat(), safeTop, safeBottom)
            layout(constraints.maxWidth, constraints.maxHeight) {
                group.placeWithLayer((constraints.maxWidth - group.width) / 2, 0) {
                    placeLiftedMessage(exactStartTop, top, lift.value)
                }
            }
        }
    }
}

internal fun GraphicsLayerScope.placeLiftedMessage(origin: Float, target: Float, progress: Float) {
    transformOrigin = TransformOrigin(.5f, 0f)
    translationY = origin + (target - origin) * progress
    scaleX = 1f
    scaleY = 1f
    alpha = 1f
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
