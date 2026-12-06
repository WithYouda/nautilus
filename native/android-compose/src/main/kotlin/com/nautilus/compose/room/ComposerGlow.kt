package com.nautilus.compose.room

import android.graphics.RuntimeShader
import android.os.Build
import androidx.annotation.RequiresApi
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.*
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.unit.*
import com.nautilus.compose.home.LocalThemeFrozen
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.ports.HostSessionSnapshot
import com.nautilus.compose.theme.LocalStudyRoomMaterial
import dev.chrisbanes.haze.*
import kotlin.math.*

private data class StaticLight(val rim: Color, val inner: Color, val scatter: Color)
private val coolDay = StaticLight(Color.White.copy(.96f), Color.White.copy(.34f), Color.White.copy(.65f))
private val coolNight = StaticLight(Color.White.copy(.56f), Color.White.copy(.11f), Color.White.copy(.24f))
private val warmDay = StaticLight(Color(0xFFFFE8C4).copy(.96f), Color(0xFFFAD6A4).copy(.26f), Color(0xFFF0C288).copy(.34f))
private val warmNight = StaticLight(Color(0xFFFCD4A2).copy(.62f), Color(0xFFF6C284).copy(.16f), Color(0xFFF2B876).copy(.26f))
private val breathEase = CubicBezierEasing(.42f, 0f, .58f, 1f)

// Expand the render surface for the few dp of scatter; its layout slot and all hit boxes stay fixed.
private fun Modifier.outset(padding: Dp) = layout { measurable, constraints ->
    val inset = padding.roundToPx()
    val child = measurable.measure(constraints.offset(inset * 2, inset * 2))
    layout(child.width - inset * 2, child.height - inset * 2) { child.place(-inset, -inset) }
}

private fun Modifier.onlyOuterScatter(radius: Dp) = drawWithCache {
    val shell = Rect(Offset.Zero, size)
    val outer = 6.dp.toPx()
    val mask = Path().apply {
        fillType = PathFillType.EvenOdd
        addRoundRect(RoundRect(shell.inflate(outer), CornerRadius(radius.toPx() + outer)))
        addRoundRect(RoundRect(shell, CornerRadius(radius.toPx())))
    }
    onDrawWithContent { clipPath(mask) { this@onDrawWithContent.drawContent() } }
}

@Composable internal fun BoxScope.ComposerGlass(
    session: HostSessionSnapshot, haze: HazeState, radius: Dp, thinking: Boolean, scrollGlint: Float = 0f,
) {
    val material = LocalStudyRoomMaterial.current
    val night = material.night
    val shape = RoundedCornerShape(radius)
    val glow = session.composerGlow.takeIf { thinking }
    val light = when {
        session.staticLight == "S3" -> if (night) warmNight else warmDay
        night -> coolNight
        else -> coolDay
    }
    val flow by animateFloatAsState(if (glow == "G3") 1f else 0f, tween(420), label = "流体光")
    val comets by animateFloatAsState(if (glow == "G1") 1f else 0f, tween(280), label = "边缘流光")
    val breathe = session.staticLight == "S5" && glow != "G1" && glow != "G3"
    val speed by rememberUpdatedState(session.glowSpeed.coerceIn(.3f, 2.5f))
    val phase = remember { mutableFloatStateOf(0f) }
    val dynamic = !reducedMotion() && !LocalThemeFrozen.current && (flow > 0f || comets > 0f || breathe)
    LaunchedEffect(dynamic) {
        if (dynamic) {
            var previous = withFrameNanos { it }
            while (true) withFrameNanos { now ->
                phase.floatValue += ((now - previous) / 1_000_000_000f).coerceIn(0f, .05f) * speed
                previous = now
            }
        }
    }
    fun breath(): Float {
        if (!breathe) return 1f
        val fraction = (phase.floatValue % 5.2f) / 2.6f
        return breathEase.transform(if (fraction <= 1) fraction else 2 - fraction)
    }
    val still = (1f - maxOf(flow, comets)).coerceIn(0f, 1f)
    if (still > 0f) {
        val outline = RoundedCornerShape(radius + 3.dp)
        Spacer(Modifier.matchParentSize().onlyOuterScatter(radius).outset(3.dp).blur(5.5.dp, BlurredEdgeTreatment.Unbounded)
            .graphicsLayer { alpha = still * if (breathe) .35f + .53f * breath() else .65f }
            .border(2.dp, light.scatter, outline))
    }
    if (flow > 0f) FluidSurface(Modifier.matchParentSize().onlyOuterScatter(radius).outset(4.dp).blur(8.dp, BlurredEdgeTreatment.Unbounded)
        .clip(RoundedCornerShape(radius + 4.dp)), session.g3Fluid, night, phase, flow * if (night) .30f else .24f, scatter = true)
    if (comets > 0f) CometRim(Modifier.matchParentSize().onlyOuterScatter(radius).blur(5.dp, BlurredEdgeTreatment.Unbounded),
        radius, 2.6.dp, phase, comets * if (night) .34f else .28f)

    val fill = material.glassFill.copy(alpha = (material.glassFill.alpha * session.composerGlassAlpha / .22f).coerceIn(0f, 1f))
    val accelerated = LocalView.current.isHardwareAccelerated
    val backdrop = if (Build.VERSION.SDK_INT >= 31 && accelerated) {
        val lens = if (Build.VERSION.SDK_INT >= 33) Modifier.refractComposerBackdrop(radius, night) else Modifier
        val blur = session.composerGlassBlurDp / 9f * if (night) 4.5f else 3.5f
        lens.hazeEffect(haze, HazeStyle(backgroundColor = material.colors.bg, tint = HazeTint(Color.Transparent),
            blurRadius = blur.dp, noiseFactor = 0f))
    } else Modifier.background(material.colors.bg.copy(alpha = .62f))
    Spacer(Modifier.matchParentSize().clip(shape).then(backdrop))
    Spacer(Modifier.matchParentSize().clip(shape).background(fill).drawWithCache {
        val glintX = if (scrollGlint == 0f) .34f else .42f + .28f * sin(scrollGlint.coerceIn(0f,1f) * 3f * PI.toFloat())
        val location = Offset(size.width * glintX, 0f)
        val reach = (size.width * 1.10f).coerceAtLeast(1f)
        val glint = Brush.radialGradient(0f to if (night && session.staticLight != "S3") Color.White.copy(.26f) else light.rim,
            .36f to light.inner, .68f to Color.Transparent, center = location, radius = reach)
        val film = Brush.verticalGradient(0f to Color.White.copy(if (night) .14f else .36f),
            .4f to Color.White.copy(if (night) .02f else .04f), .7f to Color.White.copy(.02f),
            1f to Color.White.copy(if (night) .09f else .22f))
        val insetRim = Brush.verticalGradient(0f to light.rim, .16f to material.glassStroke.copy(if (night) .20f else .48f),
            .86f to material.glassStroke.copy(if (night) .16f else .40f), 1f to Color.White.copy(if (night) .16f else .42f))
        onDrawBehind {
            val opacity = if (breathe) .72f + .28f * breath() else 1f
            drawRect(film, alpha = opacity)
            scale(1f, (.62f * size.height / reach).coerceAtLeast(.001f), location) {
                drawCircle(glint, reach, location, alpha = opacity)
            }
            val inset = 1.4.dp.toPx()
            drawRoundRect(insetRim, Offset(inset, inset), Size(size.width-2*inset, size.height-2*inset),
                CornerRadius(radius.toPx()-inset), alpha = opacity, style = Stroke(1.4.dp.toPx()))
        }
    }.border(1.dp, material.glassOuterStroke, shape))
    if (flow > 0f) {
        FluidSurface(Modifier.matchParentSize().clip(shape).blur(1.5.dp),
            session.g3Fluid, night, phase, flow * if (night) .68f else .62f, scatter = false)
        Spacer(Modifier.matchParentSize().clip(shape).drawWithCache {
            val rim = Brush.verticalGradient(0f to Color(0xFF6CBAFF).copy(.26f), .35f to Color.Transparent,
                .65f to Color.Transparent, 1f to Color(0xFFFA8C7E).copy(.24f))
            onDrawBehind { drawRoundRect(rim, cornerRadius = CornerRadius(radius.toPx()), alpha = flow, style = Stroke(3.dp.toPx())) }
        })
    }
    if (comets > 0f) CometRim(Modifier.matchParentSize(), radius, 2.6.dp, phase, comets)
}

@Composable private fun CometRim(modifier: Modifier, radius: Dp, stroke: Dp, phase: FloatState, opacity: Float) {
    Canvas(modifier.drawWithCache {
        val blue = Color(0xFF58AFFF)
        val coral = Color(0xFFFA887A)
        val comet = Brush.sweepGradient(0f to blue.copy(0f), .30f to blue.copy(.96f), .35f to Color.White.copy(.92f),
            176f/360f to blue.copy(0f), 195f/360f to coral.copy(0f), .80f to coral.copy(.96f),
            .85f to Color.White.copy(.88f), 1f to coral.copy(0f), center = size.center)
        val inset = stroke.toPx()
        val shell = Path().apply {
            fillType = PathFillType.EvenOdd
            addRoundRect(RoundRect(Rect(Offset.Zero, size), CornerRadius(radius.toPx())))
            addRoundRect(RoundRect(Rect(inset, inset, size.width-inset, size.height-inset), CornerRadius(radius.toPx()-inset)))
        }
        onDrawBehind {
            clipPath(shell) {
                rotate((phase.floatValue % 3.2f) * (360f / 3.2f) - 90f) {
                    drawCircle(comet, radius = size.maxDimension, alpha = opacity)
                }
            }
        }
    }) {}
}

@Composable private fun FluidSurface(
    modifier: Modifier, style: String, night: Boolean, phase: FloatState, opacity: Float, scatter: Boolean,
) {
    if (Build.VERSION.SDK_INT >= 33 && LocalView.current.isHardwareAccelerated) {
        val shader = remember { runCatching { RuntimeShader(composerFluidShader) }.getOrNull() }
        if (shader != null) {
            FluidShaderSurface(modifier, shader, style, night, phase, opacity, scatter)
            return
        }
    }
    Canvas(modifier.drawWithCache {
        val radii = listOf(115f, 110f, 105f)
        val colors = listOf(Color(0xFF48A8FF).copy(.45f), Color(0xFFFA7E6E).copy(.42f), Color(0xFFA290F6).copy(.36f))
        val brushes = colors.mapIndexed { i, color -> Brush.radialGradient(4f/radii[i] to color,
            1f to color.copy(0f), center = Offset.Zero, radius = radii[i]) }
        onDrawBehind {
            val t = phase.floatValue
            // The prototype's 360x108 fallback canvas is stretched to the actual capsule.
            scale(size.width / 360f, size.height / 108f, Offset.Zero) {
                fun orb(i: Int, x: Float, y: Float) = translate(x * 360f, y * 108f) {
                    drawCircle(brushes[i], radii[i], Offset.Zero, alpha = opacity)
                }
                orb(0, .5f + .36f*cos(t*.6f), .5f + .34f*sin(t*.78f))
                orb(1, .5f + .38f*cos(t*.52f+2.3f), .5f + .32f*sin(t*.66f+1.2f))
                orb(2, .5f + .32f*sin(t*.46f+4.1f), .5f + .35f*cos(t*.58f+2.7f))
            }
        }
    }) {}
}

@RequiresApi(33)
@Composable private fun FluidShaderSurface(
    modifier: Modifier, shader: RuntimeShader, style: String, night: Boolean, phase: FloatState, opacity: Float, scatter: Boolean,
) {
    Canvas(modifier.drawWithCache {
        val brush = ShaderBrush(shader)
        shader.setFloatUniform("bounds", size.width.coerceAtLeast(1f), size.height.coerceAtLeast(1f))
        shader.setFloatUniform("uMode", when (style) { "tide" -> 1f; "aurora" -> 2f; else -> 0f })
        shader.setFloatUniform("uDark", if (night) 1f else 0f)
        shader.setFloatUniform("saturation", if (scatter) 1f else 1.18f)
        onDrawBehind {
            shader.setFloatUniform("uTime", phase.floatValue)
            drawRect(brush, alpha = opacity)
        }
    }) {}
}
