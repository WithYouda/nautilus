package com.nautilus.compose.theme

import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Matrix
import android.graphics.RadialGradient
import android.graphics.Shader
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.ShaderBrush
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.unit.dp
import com.nautilus.compose.ports.HostSessionSnapshot
import kotlin.math.roundToInt

private fun rgb(color: Int, alpha: Float = 1f) = Color(color or 0xFF000000.toInt()).copy(alpha = alpha)

@Immutable
internal data class StudyRoomMaterial(
    val id: String, val label: String, val night: Boolean, val colors: NautilusColors,
    val sendBg: Color, val bubbleBg: Color, val bubbleBorder: Color, val auraWarm: Color,
    val auraMiddle: Color, val auraCool: Color, val glassFill: Color, val glassStroke: Color,
    val glassOuterStroke: Color, val grainOpacity: Float = 0f,
)

private val whiteCanvas = StudyRoomMaterial(
    "B1", "素白画布", false, nautilusDayColors.copy(line = rgb(0x182530, .11f)),
    rgb(0x203445), Color.White, rgb(0x25557A, .11f),
    rgb(0xD73520, .22f), rgb(0x9186C6, .24f), rgb(0x25557A, .28f),
    Color.White.copy(alpha = .24f), Color.White.copy(alpha = .85f), rgb(0x182530, .10f),
)
private val deepSea = StudyRoomMaterial(
    "B6", "深海夜墨", true, nautilusNightColors.copy(bg = rgb(0x0E1621)),
    rgb(0x66A3D2), rgb(0x1B2A3D), rgb(0x8FC6EB, .16f),
    rgb(0xFF8A76, .26f), rgb(0x9B92D6, .24f), rgb(0x8FC6EB, .28f),
    rgb(0x182638, .28f), Color.White.copy(alpha = .28f), Color.White.copy(alpha = .13f),
)

internal val studyRoomMaterials = listOf(
    whiteCanvas,
    whiteCanvas.copy(
        id = "B2", label = "古籍温纸",
        colors = nautilusDayColors.copy(bg = rgb(0xF6EFE2), surface = rgb(0xEFE6D6), card = rgb(0xFAF5EB),
            cardElevated = rgb(0xFAF5EB), ink = rgb(0x272019), inkSecondary = rgb(0x54473A), muted = rgb(0x7C6D5D),
            line = rgb(0x5A442C, .14f), blue = rgb(0x2D5573), red = rgb(0xC43A24)),
        sendBg = rgb(0x2F261E), bubbleBg = rgb(0xFCF8F0), bubbleBorder = rgb(0x84623E, .14f),
        auraWarm = rgb(0xC43A24, .18f), auraMiddle = rgb(0xBC9262, .24f), auraCool = rgb(0x2D5573, .20f),
        glassFill = rgb(0xFCF7EE, .28f), glassOuterStroke = rgb(0x705436, .13f), grainOpacity = .42f,
    ),
    whiteCanvas.copy(
        id = "B3", label = "宣纸微格",
        colors = nautilusDayColors.copy(bg = rgb(0xF8F5EF), surface = rgb(0xF0ECE4), card = rgb(0xFCFBF8),
            cardElevated = rgb(0xFCFBF8), ink = rgb(0x1E2730), inkSecondary = rgb(0x495764),
            muted = rgb(0x6F7C87), line = rgb(0x25557A, .12f)),
        glassFill = rgb(0xFFFDF9, .24f), grainOpacity = .22f,
    ),
    whiteCanvas.copy(
        id = "B4", label = "青瓷天光",
        colors = nautilusDayColors.copy(bg = rgb(0xEEF4F3), surface = rgb(0xE4EEEC), card = rgb(0xF6FAF9),
            cardElevated = rgb(0xF6FAF9), ink = rgb(0x172728), inkSecondary = rgb(0x3B5557), muted = rgb(0x60797B),
            line = rgb(0x1C4E52, .12f), blue = rgb(0x1F5C6E)),
        sendBg = rgb(0x1E3D45), bubbleBg = rgb(0xF9FCFB), bubbleBorder = rgb(0x1F5C6E, .12f),
        glassFill = rgb(0xF6FCFB, .26f), grainOpacity = .24f,
    ),
    whiteCanvas.copy(
        id = "B5", label = "晨曦水彩纸",
        colors = nautilusDayColors.copy(bg = rgb(0xFBF8F4), surface = rgb(0xF4EFE9), card = rgb(0xFFFDFB),
            cardElevated = rgb(0xFFFDFB), ink = rgb(0x1C242E), inkSecondary = rgb(0x485360),
            muted = rgb(0x6F7A87), line = rgb(0x25557A, .10f)), grainOpacity = .32f,
    ),
    deepSea,
    deepSea.copy(
        id = "B7", label = "古墨黑纸",
        colors = nautilusNightColors.copy(bg = rgb(0x171310), surface = rgb(0x211C17), card = rgb(0x241E19),
            cardElevated = rgb(0x241E19), ink = rgb(0xEFE6D8), inkSecondary = rgb(0xCBBDA9), muted = rgb(0x9A8C79),
            line = rgb(0xF4DEC0, .13f), blue = rgb(0xD6B282), red = rgb(0xE87A61)),
        sendBg = rgb(0xCFA977), bubbleBg = rgb(0x26201A), bubbleBorder = rgb(0xEBCEA6, .16f),
        auraWarm = rgb(0xE87A61, .24f), auraMiddle = rgb(0xD6B282, .24f), auraCool = rgb(0x84A4C0, .18f),
        glassFill = rgb(0x261F19, .34f), glassOuterStroke = rgb(0xF5DCBA, .16f), grainOpacity = .14f,
    ),
    deepSea.copy(id = "B8", label = "星轨夜格", colors = deepSea.colors.copy(bg = rgb(0x0C141F))),
)

internal fun studyRoomMaterial(session: HostSessionSnapshot, night: Boolean = session.isNight): StudyRoomMaterial {
    val id = if (night) session.roomBgNight else session.roomBgDay
    return studyRoomMaterials.firstOrNull { it.id == id && it.night == night } ?: if (night) deepSea else whiteCanvas
}

internal val LocalStudyRoomMaterial = staticCompositionLocalOf { whiteCanvas }

@Composable
internal fun StudyRoomMaterialTheme(material: StudyRoomMaterial, content: @Composable () -> Unit) {
    NautilusTheme(material.night, material.colors) {
        CompositionLocalProvider(LocalStudyRoomMaterial provides material, content = content)
    }
}

// The prototype tiles the same seeded 128px cotton texture at 160dp in both themes.
private val paperGrain: Bitmap by lazy {
    val side = 128
    var seed = 1337L
    val pixels = IntArray(side * side) {
        seed = seed * 16807 % 2147483647
        val value = (234 + ((seed - 1) / 2147483646.0 - .5) * 32).roundToInt()
        android.graphics.Color.rgb(value, value - 2, value - 5)
    }
    Bitmap.createBitmap(pixels, side, side, Bitmap.Config.ARGB_8888)
}

internal fun Modifier.roomMaterialBackground(material: StudyRoomMaterial): Modifier = drawWithCache {
    val washes = mutableListOf<ShaderBrush>()
    fun wash(x: Float, y: Float, width: Float, height: Float, fade: Float, color: Color) {
        if (size.width <= 0f || size.height <= 0f) return
        val gradient = RadialGradient(0f, 0f, 1f, color.toArgb(), color.copy(alpha = 0f).toArgb(), Shader.TileMode.CLAMP)
        gradient.setLocalMatrix(Matrix().apply {
            setScale(size.width * width * fade, size.height * height * fade)
            postTranslate(size.width * x, size.height * y)
        })
        washes += ShaderBrush(gradient)
    }
    // CSS paints its first listed gradient on top.
    when (material.id) {
        "B2" -> {
            wash(.5f, 1f, 1.1f, .70f, .64f, rgb(0xE2D3BA, .45f))
            wash(.5f, .24f, 1.2f, .8f, .66f, rgb(0xFFFBF2, .72f))
        }
        "B4" -> {
            wash(.5f, 1f, .90f, .55f, .70f, rgb(0xC4DEDC, .35f))
            wash(.5f, 0f, 1f, .6f, .70f, Color.White.copy(alpha = .65f))
        }
        "B5" -> {
            wash(.88f, .14f, .70f, .42f, .60f, rgb(0xF4D4A8, .14f))
            wash(.92f, .86f, .80f, .45f, .64f, rgb(0xEB7E6C, .12f))
            wash(.10f, .08f, .88f, .48f, .64f, rgb(0x72B2E8, .13f))
        }
        "B7" -> wash(.5f, .25f, 1.10f, .70f, .68f, rgb(0x3E3022, .32f))
        "B8" -> wash(.5f, 0f, .95f, .50f, .72f, rgb(0x345C92, .22f))
    }
    val grain = if (material.grainOpacity > 0f) {
        val scale = 160.dp.toPx() / paperGrain.width
        ShaderBrush(BitmapShader(paperGrain, Shader.TileMode.REPEAT, Shader.TileMode.REPEAT).apply {
            setLocalMatrix(Matrix().apply { setScale(scale, scale) })
        })
    } else null
    val dots = if (material.id == "B3" || material.id == "B8") {
        val pitch = (if (material.night) 22.dp else 20.dp).toPx()
        val radius = (if (material.night) 1.dp else 1.05.dp).toPx()
        Path().apply {
            var y = 10.dp.toPx() - pitch / 2
            while (y < size.height + radius) {
                var x = 8.dp.toPx() - pitch / 2
                while (x < size.width + radius) {
                    addOval(Rect(x - radius, y - radius, x + radius, y + radius))
                    x += pitch
                }
                y += pitch
            }
        }
    } else null
    val dotColor = if (material.night) rgb(0x8FC6EB, .15f) else rgb(0x25557A, .145f)
    onDrawBehind {
        drawRect(material.colors.bg)
        washes.forEach { drawRect(it) }
        if (dots != null) drawPath(dots, dotColor)
        if (grain != null) drawRect(grain, alpha = material.grainOpacity,
            blendMode = if (material.night) BlendMode.Screen else BlendMode.Multiply)
    }
}
