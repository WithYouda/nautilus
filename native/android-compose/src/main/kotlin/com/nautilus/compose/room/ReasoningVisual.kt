package com.nautilus.compose.room

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import kotlin.math.*

private val dialColors = listOf(0xFFAAB5BD,0xFF718392,0xFF2F7FB3,0xFFAE871E,0xFFD87620,0xFFE6532F,0xFFD52B2B).map(::Color)
private val routeColors = listOf(0xFF92A2AD,0xFF7391A3,0xFF52788F,0xFF3C5C6F,0xFFD33922).map(::Color)
internal fun reasoningLevel(choice: JsonObject?): Int = when (choice?.stringOrNull("mode")) {
    "off" -> 0
    "effort","budget" -> when(choice.stringOrNull("effort")) {
        "minimal","low" -> 2
        "medium" -> 3
        "high" -> 4
        "xhigh" -> 5
        "max" -> 6
        else -> 1
    }
    else -> 1
}
internal fun dialAngle(level: Int) = -80f + 40f * (level.coerceIn(2,6) - 2)
internal fun routeFraction(progress: Float) = .04f + .92f * progress.coerceIn(0f,1f)
internal fun routeColor(progress: Float): Color {
    val scaled = progress.coerceIn(0f,1f) * 4
    val i = scaled.toInt().coerceAtMost(3)
    return lerp(routeColors[i], routeColors[i+1], scaled-i)
}
private fun vectorPath(value: String) = PathParser().parsePathString(value).toPath()

@Composable internal fun ReasoningDial(choice: JsonObject?, modifier: Modifier = Modifier.size(24.dp)) {
    val level = reasoningLevel(choice)
    val angle by animateFloatAsState(dialAngle(level),tween(160),label = "指针")
    val star = remember { vectorPath("m12 8.7 .9 2.4 2.4 .9-2.4 .9-.9 2.4-.9-2.4-2.4-.9 2.4-.9Z") }
    Canvas(modifier) {
        val color = dialColors[level]
        withTransform({ scale(size.width/24f,size.height/24f,Offset.Zero); translate(0f,-1.9134f) }) {
            drawArc(color,157.5f,225f,false,Offset(2f,6f),Size(20f,20f),style = Stroke(1.8f,cap = StrokeCap.Round))
            when(level) {
                0 -> {
                    drawLine(Color.White,Offset(6.2f,16f),Offset(17.8f,7.6f),3.7f,StrokeCap.Round)
                    drawLine(color,Offset(6.2f,16f),Offset(17.8f,7.6f),1.6f,StrokeCap.Round)
                }
                1 -> drawPath(star,color,style = Stroke(1.5f,join = StrokeJoin.Round))
                else -> rotate(angle,Offset(12f,16f)) { drawLine(color,Offset(12f,16f),Offset(12f,7.5f),1.9f,StrokeCap.Round) }
            }
        }
    }
}

@Composable internal fun ReasoningRoute(progress: Float) {
    val current by animateFloatAsState(progress,tween(140),label = "航线")
    val path = remember { vectorPath("M15 76C15 39 40 10 64 22S74 67 49 57S67 11 86 18") }
    val measure = remember { PathMeasure().apply { setPath(path,false) } }
    val trail = remember { Path() }
    val plane = remember { vectorPath("M0 -8 7 5 0 2-7 5Z") }
    val wake = remember { vectorPath("M-7 8 0 5 7 8") }
    Canvas(Modifier.size(104.dp)) {
        val distance = routeFraction(current) * measure.length
        val pos = measure.getPosition(distance)
        val dir = measure.getTangent(distance)
        val color = routeColor(current)
        trail.reset()
        measure.getSegment(0f,distance,trail,true)
        scale(size.width/100f,size.height/100f,Offset.Zero) {
            drawPath(path,Color(0xFFE1E9EE),style = Stroke(1.7f))
            drawPath(trail,color,style = Stroke(2.6f))
            drawLine(Color(0xFF161B1F),Offset(10f,84f),Offset(90f,77f),2.4f)
            for ((point,active) in listOf(Offset(15f,76f) to false,Offset(64f,22f) to (current>.32f),Offset(49f,57f) to (current>.65f))) {
                drawCircle(Color.White,4f,point)
                drawCircle(if (active) color else Color(0xFFB7C8D3),2.5f,point)
            }
            translate(pos.x,pos.y) { rotate(atan2(dir.y,dir.x)*180f/PI.toFloat()+90f,Offset.Zero) {
                drawPath(plane,Color(0xFFD73520),alpha = .45f+.55f*current)
                drawPath(wake,Color(0xFF161B1F),style = Stroke(1.8f))
            } }
        }
    }
}
