package com.nautilus.compose.room

import android.content.Context
import android.graphics.*
import android.provider.Settings
import androidx.compose.material3.Icon
import androidx.compose.ui.res.painterResource
import com.nautilus.compose.R
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.*
import androidx.core.graphics.PathParser
import com.google.gson.JsonParser
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext

private data class Shape(val path: android.graphics.Path,val paint: android.graphics.Paint,val tinted: Boolean)
private data class Motion(val duration: Int,val still: Int,val frames: List<List<Shape>>)
private val motions = mutableMapOf<String,Motion>()

internal fun motionFrameIndex(elapsedMs: Long, durationMs: Int, frameCount: Int): Int {
    if (durationMs <= 0 || frameCount <= 1) return 0
    val withinCycle = elapsedMs.coerceAtLeast(0L) % durationMs
    return (withinCycle * frameCount / durationMs).toInt().coerceIn(0, frameCount - 1)
}

// Paths are sampled from frontend/src/study-thinking-motion.js in its original viewboxes.
// Transform geometry once while decoding. The draw loop allocates no paths or matrices.
@Synchronized private fun loadMotion(ctx: Context,brand: String): Motion = motions.getOrPut(brand) {
    val doc = ctx.assets.open("study-motion/$brand.json").bufferedReader().use { JsonParser.parseReader(it).asJsonObject }
    Motion(doc["duration"].asInt,doc["still"].asInt,doc["frames"].asJsonArray.map { frame ->
        frame.asJsonArray.map { item ->
            val s = item.asJsonObject
            val path = PathParser.createPathFromPathData(s["d"].asString)
            val values = s["m"].asJsonArray.map { it.asFloat }.toFloatArray()
            path.transform(android.graphics.Matrix().apply { setValues(values) })
            if (s["even"].asBoolean) path.fillType = android.graphics.Path.FillType.EVEN_ODD
            val rgb = s["color"].asInt
            val paint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
                color = (0xff shl 24) or rgb
                alpha = (255*s["alpha"].asFloat).toInt().coerceIn(0,255)
                if (s["stroke"].asFloat > 0f) {
                    style = android.graphics.Paint.Style.STROKE
                    strokeWidth = s["stroke"].asFloat*kotlin.math.hypot(values[0],values[3])
                }
            }
            Shape(path,paint,rgb == 0)
        }
    })
}

@Composable internal fun StudyBrand(model: String?, playing: Boolean, modifier: Modifier = Modifier.size(30.dp)) {
    val id = model.orEmpty().lowercase()
    val brand = when {
        "deepseek" in id -> "deepseek"
        "claude" in id || "anthropic" in id -> "claude"
        "gemini" in id || "gemma" in id -> "gemini"
        "kimi" in id || "moonshot" in id -> "kimi"
        "gpt" in id || "openai" in id || Regex("^o[134]").containsMatchIn(id) -> "openai"
        else -> "nautilus"
    }
    val ctx = LocalContext.current.applicationContext
    val motion by key(brand) {
        produceState<Motion?>(null) {
            if (brand != "kimi") value = withContext(Dispatchers.Default) { loadMotion(ctx,brand) }
        }
    }
    val reduce = Settings.Global.getFloat(ctx.contentResolver,Settings.Global.ANIMATOR_DURATION_SCALE,1f) == 0f
    val still = if (brand == "kimi") 4 else motion?.still ?: 0
    var frame by remember(brand, motion) { mutableIntStateOf(still) }
    LaunchedEffect(playing, reduce, brand, motion) {
        if (!playing || reduce || (brand != "kimi" && motion == null)) {
            frame = still
            return@LaunchedEffect
        }
        val duration = motion?.duration ?: 960
        val count = motion?.frames?.size ?: moons.size
        val startNanos = withFrameNanos { now ->
            frame = 0
            now
        }
        while (isActive) {
            withFrameNanos { now ->
                frame = motionFrameIndex((now - startNanos) / 1_000_000L, duration, count)
            }
        }
    }
    val ink = LocalNautilusColors.current.ink.toArgb()
    val moonPaint = remember { android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        textSize = 48f; textAlign = android.graphics.Paint.Align.CENTER
    } }
    Canvas(modifier) {
        drawIntoCanvas { target ->
            val canvas = target.nativeCanvas
            canvas.save()
            canvas.scale(size.width/64f,size.height/64f)
            if (brand == "kimi") {
                canvas.drawText(moons[frame],32f,50f,moonPaint)
            } else motion?.let { m ->
                for (s in m.frames[frame]) {
                    if (s.tinted) s.paint.color = ink
                    canvas.drawPath(s.path,s.paint)
                }
            }
            canvas.restore()
        }
    }
}
private val moons = listOf("🌑","🌒","🌓","🌔","🌕","🌖","🌗","🌘")

@Composable internal fun StaticBrandIcon(model: String?, modifier: Modifier) {
    val id = model.orEmpty().lowercase()
    val mark = when {
        "gemini" in id || "gemma" in id || "google" in id -> R.drawable.ic_brand_gemini
        "claude" in id || "anthropic" in id -> R.drawable.ic_brand_claude
        "openai" in id || "gpt" in id || Regex("^o[134](?:-|$)").containsMatchIn(id) -> R.drawable.ic_brand_openai
        "qwen" in id || "通义" in id || "千问" in id -> R.drawable.ic_brand_qwen
        "kimi" in id || "moonshot" in id || "月之暗面" in id -> if (LocalNautilusColors.current.card == androidx.compose.ui.graphics.Color.White) R.drawable.ic_brand_kimi else R.drawable.ic_brand_kimi_dark
        "minimax" in id -> R.drawable.ic_brand_minimax
        "doubao" in id || "豆包" in id -> R.drawable.ic_brand_doubao
        "deepseek" in id || "深度求索" in id -> R.drawable.ic_brand_deepseek
        "grok" in id || "xai" in id || "x.ai" in id -> R.drawable.ic_brand_grok
        "zhipu" in id || "glm" in id || "智谱" in id -> R.drawable.ic_brand_zhipu
        else -> null
    }
    val ink = LocalNautilusColors.current.ink
    if (mark == null) Icon(StudyIcons.Cpu, null, modifier, tint = ink)
    else Icon(painterResource(mark), null, modifier, tint =
        if (mark == R.drawable.ic_brand_openai || mark == R.drawable.ic_brand_grok) ink else androidx.compose.ui.graphics.Color.Unspecified)
}
