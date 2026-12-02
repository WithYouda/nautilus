package com.nautilus.compose.home

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.DarkMode
import androidx.compose.material.icons.outlined.LightMode
import androidx.compose.material.icons.outlined.Tune
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.*
import androidx.compose.foundation.shape.GenericShape
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.nautilus.compose.theme.LocalNautilusColors

internal fun polygon(vararg points: Float) = Path().apply {
    moveTo(points[0], points[1])
    for (i in 2 until points.size step 2) lineTo(points[i], points[i + 1])
    close()
}

internal val coral = Color(0xFFEF442D)
internal fun restTab(night: Boolean) = if (night) Color(0xFF66A3D2) else Color(0xFF5C7D96)

@Composable
fun Dn1TopBar(isNight: Boolean, onToggleTheme: (Offset) -> Unit, onOpenSettings: () -> Unit, modifier: Modifier = Modifier) {
    val c = LocalNautilusColors.current
    var anchor by remember { mutableStateOf(Offset.Zero) }
    Row(modifier.fillMaxWidth().height(56.dp).padding(start = 16.dp), verticalAlignment = Alignment.CenterVertically) {
        Canvas(Modifier.size(22.dp, 28.dp)) {
            val h = size.height
            drawPath(polygon(8.dp.toPx(),0f,14.5.dp.toPx(),0f,6.5.dp.toPx(),h,0f,h), restTab(isNight))
            drawPath(polygon(18.dp.toPx(),0f,21.5.dp.toPx(),0f,13.5.dp.toPx(),h,10.dp.toPx(),h), coral)
        }
        Column(Modifier.weight(1f).padding(start = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("学海无涯", fontStyle = FontStyle.Italic, fontWeight = FontWeight.ExtraBold, fontSize = 21.sp, color = c.ink, letterSpacing = 1.sp)
                Canvas(Modifier.padding(start = 8.dp).size(36.dp, 18.dp)) {
                    drawLine(c.muted, Offset(6.dp.toPx(),0f), Offset(0f,size.height), 1.5.dp.toPx())
                    repeat(6) { i ->
                        val x = (12 + i * 4).dp.toPx()
                        drawLine(c.muted.copy(alpha = .65f), Offset(x+4.dp.toPx(),4.dp.toPx()), Offset(x,14.dp.toPx()), 1.dp.toPx())
                    }
                }
            }
            Text("NAUTILUS", fontSize = 9.sp, lineHeight = 10.sp, letterSpacing = 3.sp, fontWeight = FontWeight.Bold, color = c.muted)
        }
        Row(Modifier.clip(GenericShape { size, _ ->
            moveTo(size.height * .32f,0f); lineTo(size.width,0f); lineTo(size.width,size.height); lineTo(0f,size.height); close()
        }).background(if (isNight) Color(0xFF1D2C40) else Color(0xFF1D2228)).padding(start = 9.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Box(Modifier.size(44.dp, 34.dp).onGloballyPositioned {
                anchor = it.positionInRoot() + Offset(it.size.width / 2f, it.size.height / 2f)
            }.clickable(role = Role.Button) { onToggleTheme(anchor) }, contentAlignment = Alignment.Center) {
                Icon(if (isNight) Icons.Outlined.LightMode else Icons.Outlined.DarkMode,
                    if (isNight) "切换白天模式" else "切换黑夜模式", Modifier.size(16.dp), tint = if (isNight) Color(0xFF8FD4FA) else Color.White)
            }
            Spacer(Modifier.size(1.dp, 14.dp).background(Color.White.copy(alpha = .22f)))
            Box(Modifier.size(44.dp, 34.dp).clickable(role = Role.Button, onClick = onOpenSettings), contentAlignment = Alignment.Center) {
                Icon(Icons.Outlined.Tune, "打开设置", Modifier.size(20.dp), tint = Color.White)
            }
        }
    }
}
