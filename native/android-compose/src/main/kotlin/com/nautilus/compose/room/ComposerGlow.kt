package com.nautilus.compose.room

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.unit.dp
import kotlin.math.*

@Composable internal fun ComposerGlow(mode: String, modifier: Modifier) {
    val animation = rememberInfiniteTransition(label = "输入栏光效")
    if (mode == "G1") {
        val turn = animation.animateFloat(0f,360f,infiniteRepeatable(tween(3200,easing = LinearEasing)),label = "流光")
        Canvas(modifier.graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }.drawWithCache {
            val top = CornerRadius(5.dp.toPx())
            val bottom = CornerRadius(28.dp.toPx())
            val border = Path().apply { addRoundRect(RoundRect(Rect(Offset.Zero,size),top,top,bottom,bottom)) }
            val comet = Brush.sweepGradient(0f to Color.Transparent,.3f to Color(0xFF58AFFF),.49f to Color.Transparent,
                .8f to Color(0xFFFA887A),1f to Color.Transparent)
            onDrawBehind {
                // Rotate the lighting while keeping the asymmetric shell anchored.
                clipPath(border) {
                    drawPath(border,Color.Black,style = Stroke(3.6.dp.toPx()))
                    rotate(turn.value) { drawCircle(comet,radius = size.maxDimension,blendMode = BlendMode.SrcIn) }
                }
            }
        }) {}
    } else {
        val periods = listOf(8400,9400,10600,7200)
        val phases = periods.mapIndexed { i,d -> animation.animateFloat(0f,2f*PI.toFloat(),
            infiniteRepeatable(tween(d,easing = LinearEasing)), label = "光晕$i") }
        Canvas(modifier.graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }.drawWithCache {
            val centers = listOf(.16f,.86f,.46f,.54f)
            val colors = listOf(Color(0x4A66B8FF),Color(0x40FA887A),Color(0x33A89CF2),Color(0x70FFFFFF))
            val radii = listOf(124,121,107,90).map { it.dp.toPx() }
            val orbs = colors.mapIndexed { i,color -> Brush.radialGradient(listOf(color,color.copy(alpha = color.alpha*.48f),Color.Transparent),Offset.Zero,radii[i]) }
            val mask = Brush.verticalGradient(.5f to Color.Transparent,.75f to Color.Black.copy(alpha = .68f),1f to Color.Black)
            val edge = Brush.horizontalGradient(listOf(Color.Transparent,Color(0x906EBAFF),Color(0xB8FFFFFF),Color(0x85FA9286),Color.Transparent))
            onDrawBehind {
                orbs.forEachIndexed { i,orb ->
                    val phase = phases[i].value
                    translate(size.width*(centers[i]+.07f*sin(phase)),size.height - (4f+5f*cos(phase)).dp.toPx()) {
                        scale(1f+.08f*cos(phase),.48f,Offset.Zero) { drawCircle(orb,radii[i],Offset.Zero) }
                    }
                }
                drawRect(mask,blendMode = BlendMode.DstIn)
                val inset = 18.dp.toPx()
                drawLine(edge,Offset(inset,size.height-1.dp.toPx()),Offset(size.width-inset,size.height-1.dp.toPx()),1.8.dp.toPx())
            }
        }) {}
    }
}
