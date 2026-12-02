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

private val day = NautilusColors(
    Color.White, Color(0xFFF5F8FB), Color.White, Color.White,
    Color(0xFF182530), Color(0xFF3D5568), Color(0xFF607687), Color(0xFFDFE7EE),
    Color(0xFF25557A), Color(0xFFD73520), Color(243,236,225), Color(232,239,246),
)
private val night = NautilusColors(
    Color(0xFF0F1722), Color(0xFF152030), Color(0xFF172333), Color(0xFF1C2A3C),
    Color(0xFFEEF3F8), Color(0xFFC6D3DF), Color(0xFF93A7B9), Color.White.copy(alpha = .12f),
    Color(0xFF8FC6EB), Color(0xFFFF8A76), Color(0xFF1C2A3C), Color(0xFF172333),
)
val LocalNautilusColors = staticCompositionLocalOf { day }

@Composable
fun NautilusTheme(isNight: Boolean, content: @Composable () -> Unit) {
    val c = if (isNight) night else day
    val base = if (isNight) darkColorScheme() else lightColorScheme()
    CompositionLocalProvider(LocalNautilusColors provides c) {
        MaterialTheme(colorScheme = base.copy(primary = c.blue, background = c.bg, surface = c.surface,
            onBackground = c.ink, onSurface = c.ink, error = c.red, outline = c.line), content = content)
    }
}
