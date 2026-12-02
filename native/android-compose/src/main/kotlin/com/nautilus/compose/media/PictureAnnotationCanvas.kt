package com.nautilus.compose.media

import android.graphics.Canvas as BitmapCanvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.input.pointer.pointerInput
import kotlin.math.*

/** The image, ink preview and PNG all use the same upright, original-pixel grid. */
data class AnnotationMath(
    val imageWidth: Int, val imageHeight: Int, val stageWidth: Float, val stageHeight: Float,
    val zoom: Float = 1f, val pan: Offset = Offset.Zero,
) {
    init { require(imageWidth > 0 && imageHeight > 0 && stageWidth > 0 && stageHeight > 0 && zoom > 0) }
    val scale = min(stageWidth / imageWidth, stageHeight / imageHeight) * zoom
    private val origin = Offset((stageWidth - imageWidth * scale) / 2, (stageHeight - imageHeight * scale) / 2) + pan
    fun toScreen(pixel: Offset) = origin + pixel * scale
    fun toOriginal(screen: Offset, clamp: Boolean = true): Offset {
        val p = (screen - origin) / scale
        return if (clamp) Offset(p.x.coerceIn(0f, imageWidth.toFloat()), p.y.coerceIn(0f, imageHeight.toFloat())) else p
    }
}

internal enum class InkTool(val label: String) {
    Brush("画笔"), Highlight("荧光笔"), Arrow("箭头"), Rectangle("矩形"), Text("文字")
}

internal class PictureMark(
    val tool: InkTool, private val color: Int, private val width: Float, private val start: Offset,
    private val text: String = "",
) {
    private var end = start
    private var moved = false
    private val path = Path().apply { moveTo(start.x, start.y) }
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).also {
        it.color = color
        it.alpha = if (tool == InkTool.Highlight) 98 else 255
        it.style = if (tool == InkTool.Text) Paint.Style.FILL else Paint.Style.STROKE
        it.textSize = width * 5f
        it.strokeWidth = width
        it.strokeJoin = Paint.Join.ROUND
        it.strokeCap = Paint.Cap.ROUND
    }

    fun extend(point: Offset) {
        moved = moved || point != start
        end = point
        if (tool == InkTool.Brush || tool == InkTool.Highlight) path.lineTo(point.x, point.y)
    }

    fun draw(canvas: BitmapCanvas) {
        when (tool) {
            InkTool.Brush, InkTool.Highlight -> if (moved) canvas.drawPath(path, paint) else canvas.drawPoint(start.x, start.y, paint)
            InkTool.Rectangle -> canvas.drawRect(min(start.x, end.x), min(start.y, end.y), max(start.x, end.x), max(start.y, end.y), paint)
            InkTool.Arrow -> {
                val angle = atan2(end.y - start.y, end.x - start.x)
                val head = min(width * 5f, (end - start).getDistance() * .5f)
                canvas.drawLine(start.x, start.y, end.x, end.y, paint)
                for (side in listOf(-.55f, .55f)) {
                    canvas.drawLine(end.x, end.y, end.x - head * cos(angle + side), end.y - head * sin(angle + side), paint)
                }
            }
            InkTool.Text -> canvas.drawText(text, start.x, start.y, paint)
        }
    }
}

internal class PicturePose {
    var zoom by mutableFloatStateOf(1f)
    var pan by mutableStateOf(Offset.Zero)
    fun reset() { zoom = 1f; pan = Offset.Zero }
    fun transform(factor: Float, anchor: Offset = Offset.Zero, delta: Offset = Offset.Zero) {
        val next = (zoom * factor).coerceIn(.5f, 8f)
        pan = if (next <= 1f) Offset.Zero else anchor + (pan - anchor) * (next / zoom) + delta
        zoom = next
    }
}

@Composable
internal fun PictureAnnotationCanvas(
    picture: OriginalPicture, pose: PicturePose, editing: Boolean, tool: InkTool,
    color: Int, thick: Boolean, marks: MutableList<PictureMark>, modifier: Modifier,
    onText: (Offset, Float) -> Unit, onLongPress: () -> Unit,
) {
    var active by remember { mutableStateOf<PictureMark?>(null) }
    var revision by remember { mutableIntStateOf(0) }
    val bitmapPaint = remember { Paint(Paint.FILTER_BITMAP_FLAG) }
    val requestText by rememberUpdatedState(onText)
    val imageGestures = if (!editing) Modifier.pointerInput(pose) {
        detectTapGestures(onDoubleTap = { pose.reset() }, onLongPress = { onLongPress() })
    }.pointerInput(pose) {
        detectTransformGestures { centroid, pan, zoom, _ ->
            pose.transform(zoom, centroid - Offset(size.width / 2f, size.height / 2f), pan)
        }
    } else Modifier.pointerInput(picture, tool, color, thick) {
        try {
            awaitEachGesture {
                val down = awaitFirstDown()
                val math = AnnotationMath(picture.width, picture.height, size.width.toFloat(), size.height.toFloat(), pose.zoom, pose.pan)
                val start = math.toOriginal(down.position, false)
                val inside = start.x in 0f..picture.width.toFloat() && start.y in 0f..picture.height.toFloat()
                val width = ((if (tool == InkTool.Highlight) 12 else 3) * density * (if (thick) 2 else 1)) / math.scale
                var multi = false
                var cancelled = false
                if (inside && tool != InkTool.Text) active = PictureMark(tool, color, width, start)
                down.consume()
                do {
                    val event = awaitPointerEvent()
                    if (event.changes.any { it.isConsumed }) cancelled = true
                    if (event.changes.size > 1) { multi = true; active = null }
                    if (multi && !cancelled) {
                        val center = event.calculateCentroid(useCurrent = false)
                        if (center != Offset.Unspecified) pose.transform(event.calculateZoom(),
                            center - Offset(size.width / 2f, size.height / 2f), event.calculatePan())
                    } else if (!cancelled) {
                        active?.extend(math.toOriginal(event.changes.first().position))
                        revision++
                    }
                    event.changes.forEach { it.consume() }
                } while (event.changes.any { it.pressed })
                if (!multi && !cancelled && inside) {
                    if (tool == InkTool.Text) requestText(start, width) else active?.let { marks.add(it) }
                }
                active = null
            }
        } finally { active = null }
    }
    Box(modifier.clipToBounds().then(imageGestures)) {
        Canvas(Modifier.fillMaxSize().graphicsLayer {
            scaleX = pose.zoom
            scaleY = pose.zoom
            translationX = pose.pan.x
            translationY = pose.pan.y
            // Clip to the stationary parent only; ink and image share this layer.
        }) {
            if (size.width <= 0 || size.height <= 0) return@Canvas
            val fit = AnnotationMath(picture.width, picture.height, size.width, size.height)
            val top = fit.toScreen(Offset.Zero)
            val canvas = drawContext.canvas.nativeCanvas
            canvas.save()
            canvas.translate(top.x, top.y)
            canvas.scale(fit.scale, fit.scale)
            val bounds = RectF(0f, 0f, picture.width.toFloat(), picture.height.toFloat())
            canvas.clipRect(bounds)
            canvas.drawBitmap(picture.preview, null, bounds, bitmapPaint)
            marks.forEach { it.draw(canvas) }
            revision // observe changes to the active path only in draw
            active?.draw(canvas)
            canvas.restore()
        }
    }
}
