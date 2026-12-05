package com.nautilus.compose.branch

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.addPathNodes
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.room.StudyIcons
import com.nautilus.compose.theme.LocalNautilusColors
import com.nautilus.compose.theme.LocalStudyReadingStyle
import com.nautilus.compose.theme.NautilusColors

internal val NautilusColors.night get() = bg != Color.White
internal val NautilusColors.board get() = if (night) bg else Color(0xFFF5F8F9)
internal val NautilusColors.soft get() = if (night) Color(0xFF1C2A3C) else Color(0xFFF2F5F7)
internal val NautilusColors.blueSoft get() = blue.copy(alpha = if (night) .13f else .09f)
internal val NautilusColors.deep get() = if (night) Color(0xFF88C5EE) else Color(0xFF203E53)
internal val NautilusColors.onDeep get() = if (night) bg else Color.White
internal val NautilusColors.nodeLine get() = if (night) Color(0xFF658097) else Color(0xFFB5C6CF)
internal val NautilusColors.selectedBg get() = if (night) Color(0xFF28445A) else Color(0xFFE4EFF5)

internal val branchMergeIcon = branchIcon("GitMerge", "M18 15a3 3 0 1 0 0 6a3 3 0 1 0 0 -6z",
    "M6 3a3 3 0 1 0 0 6a3 3 0 1 0 0 -6z", "M6 21V9a9 9 0 0 0 9 9")
internal val branchFitIcon = branchIcon("Scan", "M3 7V5a2 2 0 0 1 2 -2h2", "M17 3h2a2 2 0 0 1 2 2v2",
    "M21 17v2a2 2 0 0 1 -2 2h-2", "M7 21H5a2 2 0 0 1 -2 -2v-2")
internal val branchMinusIcon = branchIcon("Minus", "M5 12h14")

private fun branchIcon(name: String, vararg paths: String) = ImageVector.Builder(name, 24.dp, 24.dp, 24f, 24f).apply {
    paths.forEach {
        addPath(pathData = addPathNodes(it), stroke = SolidColor(Color.Black), strokeLineWidth = 2f,
            strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round)
    }
}.build()

@Composable
internal fun BranchText(value: String, size: Float, modifier: Modifier = Modifier, color: Color = LocalNautilusColors.current.ink,
                        weight: FontWeight = FontWeight.Normal, reading: Boolean = false, line: Float = size * 1.3f,
                        maxLines: Int = Int.MAX_VALUE) {
    Text(value, modifier, color = color, style = TextStyle(fontSize = size.sp, lineHeight = line.sp,
        fontWeight = weight, fontFamily = if (reading) LocalStudyReadingStyle.current.fontFamily else null),
        maxLines = maxLines, overflow = TextOverflow.Ellipsis)
}

@Composable
internal fun BranchHeader(title: String, back: () -> Unit, backEnabled: Boolean = true, actions: @Composable RowScope.() -> Unit) {
    val c = LocalNautilusColors.current
    Column(Modifier.fillMaxWidth().background(c.card)) {
        Row(Modifier.fillMaxWidth().heightIn(min = 51.dp).padding(start = 6.dp, end = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            BranchIconButton(StudyIcons.ArrowLeft, "返回", back, 34.dp, 20.dp, c.ink, backEnabled)
            Canvas(Modifier.size(8.dp, 16.dp)) {
                drawPath(Path().apply {
                    moveTo(size.width * .56f, 0f); lineTo(size.width, 0f)
                    lineTo(size.width * .44f, size.height); lineTo(0f, size.height); close()
                }, c.red)
            }
            BranchText(title, 18f, Modifier.weight(1f), weight = FontWeight.Bold, maxLines = 1)
            actions()
        }
        HorizontalDivider(color = c.line)
    }
}

@Composable
internal fun BranchIconButton(icon: ImageVector, label: String, onClick: () -> Unit, box: Dp = 32.dp,
                             size: Dp = 16.dp, tint: Color = LocalNautilusColors.current.blue, enabled: Boolean = true,
                             modifier: Modifier = Modifier) {
    Box(modifier.size(box).alpha(if (enabled) 1f else .42f)
        .clickable(enabled = enabled, role = Role.Button, onClick = onClick), contentAlignment = Alignment.Center) {
        Icon(icon, contentDescription = label, Modifier.size(size), tint = tint)
    }
}

@Composable
internal fun BranchButton(label: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true,
                          background: Color = Color.Transparent, tint: Color = LocalNautilusColors.current.blue,
                          outline: Color? = null, height: Dp = 34.dp, icon: ImageVector? = null, jump: Boolean = false) {
    val shape = RoundedCornerShape(5.dp)
    val border = if (outline != null) Modifier.border(1.dp, outline, shape) else Modifier
    Row(modifier.heightIn(min = height).alpha(if (enabled) 1f else .42f).clip(shape).background(background)
        .then(border).clickable(enabled = enabled, role = Role.Button, onClick = onClick).padding(horizontal = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp, Alignment.CenterHorizontally)) {
        if (icon != null) Icon(icon, null, Modifier.size(15.dp), tint = tint)
        BranchText(label, 12.5f, color = tint, weight = FontWeight.SemiBold, maxLines = 1)
        if (jump) BranchJump()
    }
}

@Composable
internal fun SourceBadge(text: String, modifier: Modifier = Modifier, size: Dp = 19.dp, textSize: Float = 10.5f,
                         fill: Color = if (LocalNautilusColors.current.night) LocalNautilusColors.current.soft else Color(0xFFE8F0F5),
                         ink: Color = LocalNautilusColors.current.blue) {
    Box(modifier.size(size).background(fill, CircleShape), contentAlignment = Alignment.Center) {
        BranchText(text, textSize, color = ink, weight = FontWeight.Bold, maxLines = 1)
    }
}

@Composable
internal fun BranchJump() {
    val color = if (LocalNautilusColors.current.night) Color(0xFFD6E6F1) else Color(0xFF161B22)
    Canvas(Modifier.size(11.dp)) {
        drawPath(Path().apply {
            moveTo(size.width * .25f, size.height * .12f)
            lineTo(size.width * .82f, size.height * .5f)
            lineTo(size.width * .25f, size.height * .88f); close()
        }, color, style = androidx.compose.ui.graphics.drawscope.Stroke(1.4.dp.toPx(), join = StrokeJoin.Round))
    }
}
