package com.nautilus.compose.theme

import android.content.Context
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.font.FontStyle
import android.util.Log
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import com.nautilus.compose.ports.HostSessionSnapshot
import java.util.concurrent.ConcurrentHashMap

@Immutable
data class StudyReadingStyle(val fontId: String, val fontFamily: FontFamily, val sizeSp: Float,
                             val trackSp: Float, val leading: Float)

internal val LocalStudyReadingStyle = staticCompositionLocalOf {
    StudyReadingStyle("editorial-serif", FontFamily.Serif, 16f, 0f, 1.78f)
}

private val fonts = ConcurrentHashMap<String, FontFamily>()

internal fun resolveStudyReadingFont(context: Context, fontId: String): FontFamily {
    if (fontId == "modern-sans") return FontFamily.SansSerif
    return fonts.computeIfAbsent(fontId) {
        val path = when (it) {
            "lxgw-wenkai" -> "reading-fonts/wenkai.ttf"
            "classic-editorial" -> "reading-fonts/fangsong.ttf"
            else -> "reading-fonts/serif.otf"
        }
        try {
            FontFamily(Font(path, context.assets, weight = FontWeight.Normal, style = FontStyle.Normal)).also { Log.i("StudyReadingFont", "Loaded $path") }
        } catch (e: RuntimeException) {
            Log.w("StudyReadingFont", "Unable to load $path", e)
            if (fontId == "lxgw-wenkai") FontFamily.Cursive else FontFamily.Serif
        }
    }
}

@Composable
internal fun HostSessionSnapshot.readingStyle() = StudyReadingStyle(readingFontId,
    resolveStudyReadingFont(LocalContext.current, readingFontId), readingFontSizeSp, readingTrackSp, readingLineHeight)
