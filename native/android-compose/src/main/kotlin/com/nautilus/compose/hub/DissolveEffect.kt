package com.nautilus.compose.hub

import android.provider.Settings
import androidx.compose.animation.core.*
import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.graphics.rememberGraphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.*
import kotlin.math.*

internal fun dissolveDuration(speed: Float, reduced: Boolean) =
    if (reduced) 0 else (2100f / (if (speed.isFinite()) speed.coerceIn(.5f, 3f) else 1f)).roundToInt()

@Composable
internal fun reducedMotion(): Boolean {
    val resolver = LocalContext.current.contentResolver
    return Settings.Global.getFloat(resolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f
}

/** The caller keeps the item in its original slot until onFinished. */
@Composable
fun DissolveExitBox(exiting: Boolean, deleteSpeed: Float, onFinished: () -> Unit,
                    modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val done by rememberUpdatedState(onFinished)
    // Keep content at one call site so entering the effect preserves its measured row and state.
    val drawing = if (exiting) dissolveDrawing(deleteSpeed) { done() } else Modifier
    Box(modifier.then(drawing)) { content() }
}

@Composable
private fun dissolveDrawing(deleteSpeed: Float, onFinished: () -> Unit): Modifier {
    val duration = dissolveDuration(deleteSpeed, reducedMotion())
    val progress = remember { Animatable(0f) }
    val done by rememberUpdatedState(onFinished)
    val layer = rememberGraphicsLayer()
    var pixels by remember { mutableStateOf<ImageBitmap?>(null) }
    LaunchedEffect(duration) {
        if (duration > 0) {
            withFrameNanos { }
            if (layer.size.width == 0) withFrameNanos { }
            if (layer.size.width > 0 && layer.size.height > 0) {
                try {
                    pixels = layer.toImageBitmap()
                    progress.animateTo(1f, tween(duration, easing = LinearEasing))
                } catch (cancel: kotlinx.coroutines.CancellationException) {
                    throw cancel
                } catch (_: IllegalStateException) {
                    // A surface can detach while PixelCopy is reading the confirmed deletion.
                }
            }
        }
        done()
    }
    return Modifier.drawWithContent {
        val image = pixels
        if (image == null) {
            layer.record { this@drawWithContent.drawContent() }
            drawLayer(layer)
        } else {
            val p = progress.value
            val cell = max(3, (5.dp.toPx()).roundToInt())
            val w = image.width
            val h = image.height
            val boundary = (ceil(p / .62f * w / cell) * cell).coerceAtMost(w.toFloat())
            if (boundary < w) clipRect(left = boundary) { drawImage(image) }
            for (x in 0 until boundary.toInt() step cell) for (y in 0 until h step cell) {
                val seed = ((x * 73 xor y * 131) and 255) / 255f
                val t = ((p - .62f * x / w - .07f * seed) / .31f).coerceIn(0f, 1f)
                if (t < 1f) {
                    val tile = IntSize(min(cell, w - x), min(cell, h - y))
                    val dx = ((22 + 50 * seed).dp.toPx() * t).roundToInt()
                    val dy = ((12 + 38 * (1 - seed)).dp.toPx() * t * t).roundToInt()
                    drawImage(image, IntOffset(x, y), tile, IntOffset(x + dx, y - dy), tile, alpha = 1 - t)
                }
            }
        }
    }
}
