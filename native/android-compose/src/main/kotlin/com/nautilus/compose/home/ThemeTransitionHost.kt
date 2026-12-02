package com.nautilus.compose.home

import android.database.ContentObserver
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.*
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.first
import kotlin.math.*

enum class ThemeTransitionMode(val wire: String, val durationMs: Int) {
    T1("t1",560), T2("t2",580), T4("t4",580), T5("t5",1120);
    companion object { fun fromPreference(value: String?) = entries.firstOrNull { it.wire == value } ?: T5 }
}

internal val LocalThemeFrozen = compositionLocalOf { false }

@Composable
internal fun reducedMotion(): Boolean {
    val resolver = LocalContext.current.contentResolver
    fun disabled() = Settings.Global.getFloat(resolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f
    var reduced by remember(resolver) { mutableStateOf(disabled()) }
    DisposableEffect(resolver) {
        val observer = object : ContentObserver(Handler(Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean) { reduced = disabled() }
        }
        resolver.registerContentObserver(Settings.Global.getUriFor(Settings.Global.ANIMATOR_DURATION_SCALE), false, observer)
        onDispose { resolver.unregisterContentObserver(observer) }
    }
    return reduced
}

internal object TransitionGeometry {
    const val blades = 16
    fun ease(p: Float, exponent: Float) = if (p < .5f) 2*p*p else 1-(-2*p+2).pow(exponent)/2
    fun radius(p: Float, width: Float, height: Float) = hypot(width,height)*ease(p,2.2f)
    fun bladePhase(p: Float, i: Int) = ((p*580f - i*350f/(blades-1))/230f).coerceIn(0f,1f)
    fun gateShift(p: Float, extent: Float, nudge: Float): Float = when {
        p <= .18f -> 0f
        p < .32f -> nudge * ((p-.18f)/.14f)
        else -> nudge + (extent-nudge)*FastOutSlowInEasing.transform(((p-.32f)/.68f).coerceIn(0f,1f))
    }
    fun poolBase(p: Float, height: Float, density: Float) =
        height + 14*density - ease(((p-.25f)/.75f).coerceIn(0f,1f),2.15f)*(height+56*density)
}

/** Wrap the shell including its dock. onSetNight publishes the new isNight value.
 * Toggle anchors are in root pixels, as emitted by Dn1TopBar. */
@Composable
fun ThemeTransitionHost(isNight: Boolean, mode: ThemeTransitionMode, onSetNight: (Boolean) -> Unit,
    modifier: Modifier = Modifier, content: @Composable (onToggleTheme: (Offset) -> Unit) -> Unit) {
    val current by rememberUpdatedState(isNight)
    val publish by rememberUpdatedState(onSetNight)
    val selected by rememberUpdatedState(mode)
    val skip by rememberUpdatedState(reducedMotion())
    val channel = remember { Channel<Unit>(Channel.CONFLATED) }
    val capture = rememberGraphicsLayer()
    var request by remember { mutableStateOf<CompletableDeferred<Unit>?>(null) }
    var old by remember { mutableStateOf<ImageBitmap?>(null) }
    var desired by remember { mutableStateOf<Boolean?>(null) }
    var anchor by remember { mutableStateOf(Offset.Zero) }
    var origin by remember { mutableStateOf(Offset.Zero) }
    var effectAnchor by remember { mutableStateOf(Offset.Zero) }
    var effect by remember { mutableStateOf(mode) }
    var target by remember { mutableStateOf(isNight) }
    val progress = remember { Animatable(0f) }
    LaunchedEffect(channel) {
        for (signal in channel) {
            val next = desired ?: continue
            if (next != current) {
                effect = selected
                effectAnchor = anchor
                target = next
                if (!skip) {
                    progress.snapTo(0f)
                    val frame = CompletableDeferred<Unit>()
                    request = frame
                    frame.await()
                    // Flatten child render nodes before the theme state can invalidate any of them.
                    old = capture.toImageBitmap()
                    request = null
                    withFrameNanos { }
                }
                publish(next)
                snapshotFlow { current }.first { it == next }
                if (old != null && !skip) {
                    withFrameNanos { }
                    progress.animateTo(1f,tween(effect.durationMs,easing = LinearEasing))
                }
                old = null
            }
            if (desired == current) desired = null
        }
    }
    Box(modifier.fillMaxSize().clipToBounds().onGloballyPositioned { origin = it.positionInRoot() }) {
        val pending = request
        Box(Modifier.fillMaxSize().then(if (pending == null) Modifier else Modifier.drawWithContent {
            capture.record { this@drawWithContent.drawContent() }
            drawLayer(capture)
            pending.complete(Unit)
        }).background(if (isNight) Color(0xFF0F1722) else Color.White)) {
            CompositionLocalProvider(LocalThemeFrozen provides (old != null)) {
                content { point ->
                    anchor = point-origin
                    desired = !(desired ?: current)
                    channel.trySend(Unit)
                }
            }
        }
        old?.let { snapshot ->
            Canvas(Modifier.matchParentSize()) {
                val p = progress.value
                fun oldFrame() = drawImage(snapshot, dstSize = IntSize(size.width.roundToInt(),size.height.roundToInt()))
                if (p <= 0f) oldFrame() else if (p < 1f) {
                    val light = if (target) Color(0xFF66D6FF) else Color(0xFFD6F4FF)
                    when (effect) {
                        ThemeTransitionMode.T1 -> {
                            val r = TransitionGeometry.radius(p,size.width,size.height)
                            clipPath(Path().apply { addOval(Rect(effectAnchor,r)) }, ClipOp.Difference) { oldFrame() }
                            val alpha = ((1-p)/.2f).coerceIn(0f,1f)
                            drawCircle(coral,r+5.dp.toPx(),effectAnchor,alpha = alpha,style = Stroke(5.dp.toPx()))
                            drawCircle(light,r+2.dp.toPx(),effectAnchor,alpha = alpha,style = Stroke(3.5.dp.toPx()))
                            if (p < .5f) {
                                val flash = (7+188*p).dp.toPx()
                                drawCircle(Brush.radialGradient(listOf(light.copy(alpha = 1-2*p),Color.Transparent),effectAnchor,flash),flash,effectAnchor)
                            }
                        }
                        ThemeTransitionMode.T2 -> drawBlades(p,target,::oldFrame)
                        ThemeTransitionMode.T4 -> drawGates(p,if (target) light else coral,::oldFrame)
                        ThemeTransitionMode.T5 -> drawLiquid(p,effectAnchor,light,::oldFrame)
                    }
                }
            }
        }
    }
}

private fun DrawScope.drawBlades(p: Float, night: Boolean, old: () -> Unit) {
    val w = size.width
    val h = size.height
    val skew = h*.249328f
    val x = (w+skew)*(1-((p*580-40)/360).coerceIn(0f,1f))
    clipPath(polygon(0f,0f,x,0f,x-skew,h,-skew,h)) { old() }
    val step = 1.36f*w/TransitionGeometry.blades
    val razor = CubicBezierEasing(.04f,.98f,.14f,1f)
    repeat(TransitionGeometry.blades) { i ->
        val t = TransitionGeometry.bladePhase(p,i)
        if (t <= 0f || t >= 1f) return@repeat
        val alt = i%2==1
        val alpha: Float
        val scale: Float
        when {
            t < .18f -> { val f = razor.transform(t/.18f); alpha = .98f*f; scale = .08f+1.12f*f }
            t < .74f -> { val f = razor.transform((t-.18f)/.56f); alpha = .98f-.08f*f; scale = 1.2f-.16f*f }
            else -> { val f = razor.transform((t-.74f)/.26f); alpha = .90f*(1-f); scale = 1.04f-.69f*f }
        }
        val center = w*1.18f - (i+.38f)*step + skew/2
        val half = step*.62f*scale
        val left = center-half
        val stops = if (night) {
            if (alt) listOf(Color(0xFF2B5982),Color(0xFF1B3650)) else listOf(Color(0xFF1D314A),Color(0xFF101926))
        } else if (alt) listOf(Color(0xFFCFE3F4),Color(0xFFEEF4FA)) else listOf(Color.White,Color(0xFFE4EDF6))
        drawPath(polygon(left,0f,center+half,0f,center+half-skew,h,left-skew,h),Brush.verticalGradient(stops),alpha)
        drawLine(if (night != alt) Color(0xFF72DAFF) else coral,Offset(left,0f),Offset(left-skew,h),2.dp.toPx(), alpha = alpha)
    }
}

private fun DrawScope.drawGates(p: Float, light: Color, old: () -> Unit) {
    val w = size.width
    val h = size.height
    val a = Offset(.862f*w,0f)
    val b = Offset(.138f*w,h)
    val dx = TransitionGeometry.gateShift(p,w*1.08f,14.dp.toPx())
    val dy = TransitionGeometry.gateShift(p,h*.24f,5.dp.toPx())
    translate(-dx,-dy) { clipPath(polygon(0f,0f,a.x,0f,b.x,h,0f,h)) { old() } }
    translate(dx,dy) { clipPath(polygon(a.x,0f,w,0f,w,h,b.x,h)) { old() } }
    val t = (p*580/460).coerceIn(0f,1f)
    if (t < 1) {
        val end = androidx.compose.ui.geometry.lerp(a,b,(t/.42f).coerceAtMost(1f))
        val start = androidx.compose.ui.geometry.lerp(a,b,((t-.74f)/.26f).coerceIn(0f,1f))
        drawLine(light.copy(alpha = .30f),start,end,7.dp.toPx())
        drawLine(light,start,end,2.4.dp.toPx())
        drawLine(Color.White,start,end,1.dp.toPx())
    }
}

private fun DrawScope.drawLiquid(p: Float, spout: Offset, light: Color, old: () -> Unit) {
    val h = size.height
    val w = size.width
    val base = TransitionGeometry.poolBase(p,h,density)
    val fill = ((p-.25f)/.75f).coerceIn(0f,1f)
    val tip = if (p < .25f) spout.y+(p/.25f).pow(2)*(h-spout.y+8*density) else base+14*density
    val fade = ((.86f-p)/.14f).coerceIn(0f,1f)
    val stream = Path()
    if (fade > .03f && tip > spout.y) {
        for (j in 0..29) {
            val u = (if (j <= 14) j else 29-j)/14f
            val sway = sin(u*6.5f-p*16)*u*(3.2f+u*5)*fade
            val half = max(1.8f,(7.2f*(1-u*.54f)+sin(u*10-p*22)*1.35f)*fade)
            val x = spout.x+(sway + if (j<=14) -half else half)*density
            val y = spout.y+u*(tip-spout.y)
            if (j==0) stream.moveTo(x,y) else stream.lineTo(x,y)
        }
        stream.close()
    }
    val drops = Path()
    fun drop(x: Float,y: Float,r: Float) { if (r>.4f*density) drops.addOval(Rect(Offset(x,y),r)) }
    if (p < .42f) repeat(3) { i ->
        val lag = listOf(.03f,.08f,.14f)[i]
        val off = listOf(-5f,4f,-2f)[i]
        val t = max(0f,p-lag)
        val y = spout.y+min(1.1f,t/.25f).pow(1.85f)*(h-spout.y+12*density)
        if (y > spout.y+20*density && y < base-6*density)
            drop(spout.x+(off+sin(t*28+off)*4)*density,y,(4.2f-i*.7f)*density)
    }
    if (p in .25f.. .6f) repeat(6) { i ->
        val t = (p-.25f)/.34f-(i%3)*.02f
        if (t in 0f.. .82f) {
            val x = spout.x+(-92+i*40)*t*density
            val y = base+((-145-(i%2)*30)*t+320*t*t)*density
            if (y < base) drop(x,y,(4.5f-i*.26f)*(1-t*.85f)*density)
        }
    }
    val surface = Path()
    val pool = Path()
    if (p >= .25f) {
        val amp = (1-max(0f,(fill-.78f)/.22f).pow(1.6f))*(13+sin(p*12)*3.5f)
        for (i in 0..28) {
            val x = -8*density+i/28f*(w+16*density)
            val dist = abs(x-spout.x)/density
            val wave = sin(x/w*PI.toFloat()*2.4f-p*15)*amp+sin(x/w*PI.toFloat()*5.2f+p*19.5f)*amp*.42f
            val impact = max(0f,1-(p-.25f)/.38f)*14*cos(dist*.085f-(p-.25f)*34)*exp(-dist*.011f)
            val y = base+(wave+impact)*density
            if (i==0) surface.moveTo(x,y) else surface.lineTo(x,y)
        }
        pool.addPath(surface)
        pool.lineTo(w+8*density,h+24*density); pool.lineTo(-8*density,h+24*density); pool.close()
    }
    clipPath(pool,ClipOp.Difference) { clipPath(stream,ClipOp.Difference) { clipPath(drops,ClipOp.Difference) { old() } } }
    drawPath(surface,light.copy(alpha = .68f),style = Stroke(2.dp.toPx()))
}

