package com.nautilus.compose.theme

import androidx.compose.runtime.*
import androidx.compose.ui.graphics.Color
import androidx.compose.material3.*

@Immutable
data class NautilusColors(
    val bg: Color, val surface: Color, val card: Color, val cardElevated: Color,
    val ink: Color, val inkSecondary: Color, val muted: Color, val line: Color,
    val blue: Color, val red: Color, val composerGlassTop: Color, val composerGlassBot: Color,
)

internal val nautilusDayColors = NautilusColors(
    Color.White, Color(0xFFF5F8FB), Color.White, Color.White,
    Color(0xFF182530), Color(0xFF3D5568), Color(0xFF607687), Color(0xFFDFE7EE),
    Color(0xFF25557A), Color(0xFFD73520), Color(243,236,225), Color(232,239,246),
)
internal val nautilusNightColors = NautilusColors(
    Color(0xFF0F1722), Color(0xFF152030), Color(0xFF172333), Color(0xFF1C2A3C),
    Color(0xFFEEF3F8), Color(0xFFC6D3DF), Color(0xFF93A7B9), Color.White.copy(alpha = .12f),
    Color(0xFF8FC6EB), Color(0xFFFF8A76), Color(0xFF1C2A3C), Color(0xFF172333),
)
val LocalNautilusColors = staticCompositionLocalOf { nautilusDayColors }

@Composable
fun NautilusTheme(isNight: Boolean, content: @Composable () -> Unit) {
    NautilusTheme(isNight, if (isNight) nautilusNightColors else nautilusDayColors, content)
}

@Composable
internal fun NautilusTheme(isNight: Boolean, c: NautilusColors, content: @Composable () -> Unit) {
    val base = if (isNight) darkColorScheme() else lightColorScheme()
    MaterialTheme(
        colorScheme = base.copy(
            primary = c.blue,
            onPrimary = if (isNight) c.bg else Color.White,
            background = c.bg,
            onBackground = c.ink,
            surface = c.surface,
            onSurface = c.ink,
            surfaceVariant = c.surface,
            onSurfaceVariant = c.inkSecondary,
            surfaceContainer = c.card,
            surfaceContainerLow = c.card,
            surfaceContainerLowest = c.bg,
            surfaceContainerHigh = c.cardElevated,
            surfaceContainerHighest = c.cardElevated,
            error = c.red,
            outline = c.line,
        ),
    ) {
        CompositionLocalProvider(
            LocalNautilusColors provides c,
            LocalContentColor provides c.ink,
            content = content,
        )
    }
}
