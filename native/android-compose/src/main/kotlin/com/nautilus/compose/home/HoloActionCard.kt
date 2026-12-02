package com.nautilus.compose.home

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.theme.LocalNautilusColors

internal data class ActionCardContent(val title: String, val subtitle: String, val action: String,
    val summary: String, val detail: String, val sub: String? = null, val enabled: Boolean = true)

@Composable
internal fun HoloActionCard(content: ActionCardContent, isNight: Boolean, expanded: Boolean, expansion: Float,
    onToggle: () -> Unit, onAction: () -> Unit, modifier: Modifier = Modifier) {
    val c = LocalNautilusColors.current
    val motion = expanded && !reducedMotion() && !LocalThemeFrozen.current
    var target by remember(motion) { mutableStateOf(Offset.Zero) }
    val tilt by animateOffset(target)
    val sweep = if (motion) rememberInfiniteTransition(label = "投影").animateFloat(0f, 1f,
        infiniteRepeatable(tween(2100, easing = LinearEasing)), label = "光束") else remember { mutableFloatStateOf(.5f) }
    val sensor = if (!motion) Modifier else Modifier.pointerInput(Unit) {
        fun point(p: Offset) = Offset((p.x / size.width * 2 - 1).coerceIn(-1f,1f), (p.y / size.height * 2 - 1).coerceIn(-1f,1f))
        detectDragGestures(onDragStart = { target = point(it) }, onDragEnd = { target = Offset.Zero },
            onDragCancel = { target = Offset.Zero }) { change, _ -> change.consume(); target = point(change.position) }
    }
    Box(modifier.then(sensor)) {
        var plane by remember { mutableStateOf<LayoutCoordinates?>(null) }
        var bay by remember { mutableStateOf(androidx.compose.ui.geometry.Rect.Zero) }
        Box(Modifier.fillMaxSize().graphicsLayer {
            rotationY = if (motion) tilt.x * 6f else 0f
            rotationX = if (motion) -tilt.y * 5f else 0f
            cameraDistance = 18f * density
        }.onGloballyPositioned { plane = it }
            .drawWithCache {
                val w = size.width / 380f
                val h = size.height / (110f + 76f * expansion)
                val plate = polygon(264f,25f,352f,25f,358f,31f,374f,31f,374f,108.6f,242f,108.6f)
                val under = polygon(276f,17f,380f,17f,380f,100f,254f,100f)
                val tab = polygon(0f,3f,10.5f,3f,10.5f,47f,0f,58f)
                val wing = polygon(0f,0f,198f,0f,212f,15f*expansion,380f-8f*expansion,15f*expansion,
                    380f-41f*expansion,109.2f+75.8f*expansion,0f,109.2f+75.8f*expansion)
                val edge = if (isNight) Color(0xFF405166) else Color(0xFF9AA6B2)
                onDrawBehind {
                    scale(w,h,Offset.Zero) {
                        drawPath(wing, lerp(if (isNight) Color(0xFF162130) else Color.White,
                            if (isNight) Color(0xFF212E40) else Color(0xFFEDF2F7), expansion))
                        if (expansion > 0f) {
                            drawPath(wing, edge.copy(alpha = expansion), style = Stroke(1f))
                            clipPath(wing) {
                                drawPath(polygon(274f,52f,292f,52f,266f,185f,248f,185f), restTab(isNight).copy(alpha = .12f*expansion))
                                drawPath(polygon(304f,52f,365f,52f,339f,185f,278f,185f), restTab(isNight).copy(alpha = .08f*expansion))
                                repeat(9) { i -> drawLine(edge.copy(alpha = expansion), Offset(296+i*7f,38f),Offset(303+i*7f,22f),1.2f) }
                            }
                        }
                        drawPath(tab, restTab(isNight))
                        drawLine(edge,Offset(.6f,58f),Offset(.6f,109.2f+75.8f*expansion),1.1f)
                        drawLine(edge,Offset(.6f,109.2f+75.8f*expansion),Offset(379.4f-41*expansion,109.2f+75.8f*expansion),1.1f)
                        if (expansion < 1f) {
                            val a = 1f-expansion
                            drawPath(under, if (isNight) Color(0xFF0B111A) else Color(0xFFE5ECF3), alpha = a)
                            drawPath(plate, if (isNight) Color(0xFF1C2A3C) else Color.White, alpha = a)
                            drawPath(plate, edge, alpha = a, style = Stroke(1f))
                            drawRect(coral,Offset(364f,22f),Size(10f,3.5f),alpha = a)
                            drawLine(edge.copy(alpha = .38f*a),Offset(252f,101f),Offset(366f,101f))
                        }
                    }
                }
            }.clickable(role = Role.Button, onClick = onToggle)) {
            Column(Modifier.align(Alignment.CenterStart).fillMaxWidth(.61f).padding(start = 22.dp, end = 4.dp)) {
                Text(content.title, fontSize = 21.sp, fontWeight = FontWeight.ExtraBold, color = c.ink, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(content.subtitle, fontSize = 9.sp, lineHeight = 12.sp, letterSpacing = 2.sp, fontWeight = FontWeight.Bold, color = c.muted)
                Spacer(Modifier.height(6.dp))
                Text(if (expanded) content.detail else content.summary, fontSize = 13.sp, color = c.inkSecondary,
                    maxLines = if (expanded) 2 else 1, overflow = TextOverflow.Ellipsis)
                if (expanded && !content.sub.isNullOrBlank()) Text(content.sub, fontSize = 11.sp, color = c.muted, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            if (expanded) Canvas(Modifier.matchParentSize()) {
                if (bay.width <= 0f) return@Canvas
                val lens = Offset(bay.center.x, size.height * .91f)
                val color = if (isNight) Color(0xFF6EDFFF) else Color(0xFFE8563D)
                val t = sweep.value
                val beam = polygon(lens.x-4.dp.toPx(),lens.y,bay.left,bay.bottom,bay.right,bay.bottom,lens.x+4.dp.toPx(),lens.y)
                drawPath(beam, Brush.verticalGradient(listOf(color.copy(alpha = .08f),color.copy(alpha = .42f)),bay.bottom,lens.y))
                drawLine(coral.copy(alpha = .72f), lens, bay.bottomLeft, 1.dp.toPx())
                drawLine(if (isNight) color else restTab(false), lens, bay.bottomRight, 1.dp.toPx())
                val a = androidx.compose.ui.geometry.lerp(lens,bay.bottomLeft,t)
                val b = androidx.compose.ui.geometry.lerp(lens,bay.bottomRight,t)
                drawLine(color.copy(alpha = .64f),a,b,1.dp.toPx())
                drawCircle(color,2.5.dp.toPx(),lens)
            }
            Box(Modifier.align(Alignment.CenterEnd).fillMaxWidth(if (expanded) .27f else .34f)
                .offset(x = if (expanded) (-18).dp else (-5).dp, y = if (expanded) 12.dp else 7.dp)
                .height(if (expanded) 36.dp else 50.dp)
                .onGloballyPositioned { node -> plane?.takeIf { it.isAttached }?.let { bay = it.localBoundingBoxOf(node, clipBounds = false) } }
                .then(if (expanded) Modifier.drawWithCache {
                    val face = polygon(8.dp.toPx(),0f,size.width,0f,size.width-8.dp.toPx(),size.height,0f,size.height)
                    onDrawWithContent {
                        clipPath(face) {
                            drawRect(if (isNight) Color(0xFF313E50) else Color(0xFFF8FAFD))
                            this@onDrawWithContent.drawContent()
                            val y = sweep.value * (size.height + 8.dp.toPx()) - 8.dp.toPx()
                            drawRect(Color.White.copy(alpha = .32f),Offset(0f,y),Size(size.width,4.dp.toPx()))
                        }
                        drawPath(face, if (isNight) Color(0xFF95EFFF) else coral, style = Stroke(1.dp.toPx()))
                    }
                } else Modifier).clickable(enabled = content.enabled, role = Role.Button, onClick = onAction),
                contentAlignment = Alignment.Center) {
                Text(content.action + " →", fontSize = 15.sp, fontWeight = FontWeight.Bold,
                    color = if (content.enabled) c.ink else c.muted, maxLines = 1)
            }
        }
    }
}

@Composable
private fun animateOffset(target: Offset) = androidx.compose.animation.core.animateOffsetAsState(target,
    spring(dampingRatio = .84f, stiffness = 480f), label = "卡片倾角")

