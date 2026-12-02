package com.nautilus.compose.home

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.theme.LocalNautilusColors
import java.time.LocalDate
import kotlin.math.*

@Composable
internal fun StudyRecordCharts(model: HomeViewModel, isNight: Boolean, expanded: Boolean, onToggle: () -> Unit, modifier: Modifier = Modifier) {
    val c = LocalNautilusColors.current
    val data = model.stats
    val ramp = remember(isNight) {
        if (isNight) listOf(0xFF27303D,0xFF254A6B,0xFF3D7DA8,0xFF62B1E2,0xFFF34E36).map(::Color)
        else listOf(0xFFEDF2F7,0xFFC1D9EC,0xFF679DC2,0xFF25557A,0xFFD73520).map(::Color)
    }
    Column(modifier.fillMaxWidth().background(if (isNight) Color(0xFF162130) else Color.White)
        .drawBehind {
            drawLine(restTab(isNight),Offset.Zero,Offset(0f,size.height),1.dp.toPx())
            drawLine(restTab(isNight),Offset(0f,size.height),Offset(size.width,size.height),1.dp.toPx())
            drawPath(polygon(0f,0f,10.dp.toPx(),0f,10.dp.toPx(),42.dp.toPx(),0f,53.dp.toPx()),restTab(isNight))
        }.clickable(role = Role.Button, onClick = onToggle).padding(start = 19.dp, end = 12.dp, top = 10.dp, bottom = 12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("学习记录", fontWeight = FontWeight.ExtraBold, fontSize = 19.sp, color = c.ink)
                Text("STUDY RECORD", fontWeight = FontWeight.Bold, fontSize = 8.sp, letterSpacing = 1.sp, color = c.muted)
            }
            ChartMode.entries.forEach { mode ->
                Box(Modifier.size(27.dp,32.dp).selectable(model.mode == mode, role = Role.RadioButton) { model.mode = mode },
                    contentAlignment = Alignment.Center) {
                    Icon(when(mode) { ChartMode.Radar -> Icons.Outlined.Speed; ChartMode.Bar -> Icons.Outlined.BarChart; ChartMode.Heatmap -> Icons.Outlined.GridView },
                        when(mode) { ChartMode.Radar -> "半圆雷达盘"; ChartMode.Bar -> "柱状图"; ChartMode.Heatmap -> "热力图" },
                        Modifier.size(17.dp), tint = if (model.mode == mode) c.red else c.muted)
                }
            }
            Spacer(Modifier.width(5.dp))
            HomePeriod.entries.forEach { period ->
                val selected = model.period == period
                Box(Modifier.size(24.dp,30.dp).background(if (selected) c.ink else Color.Transparent)
                    .selectable(selected, role = Role.Tab) { model.select(period) }, contentAlignment = Alignment.Center) {
                    Text(period.label, fontSize = 12.sp, color = if (selected) c.bg else c.inkSecondary)
                }
            }
        }
        if (data != null) {
            Row(Modifier.fillMaxWidth().padding(vertical = 8.dp),verticalAlignment = Alignment.CenterVertically) {
                Text("${data.days}", color = c.red, fontWeight = FontWeight.Black, fontSize = 26.sp)
                Text(" 天  /  累计 ${data.seconds.toLong()/60} 分钟", color = c.ink, fontSize = 12.sp)
                Spacer(Modifier.weight(1f))
                Text("少 ",fontSize = 10.sp,color = c.muted)
                ramp.forEach { Spacer(Modifier.padding(horizontal = 1.dp).size(7.dp).background(it)) }
                Text(" 多",fontSize = 10.sp,color = c.muted)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                StudyPlot(data,model.mode,ramp,Modifier.weight(1.4f).height(121.dp))
                Column(Modifier.weight(1f).padding(start = 12.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(when(data.period) {
                        HomePeriod.Day -> "今日聚焦"; HomePeriod.Week -> "本周聚焦"; HomePeriod.Month -> "本月聚焦"; HomePeriod.Year -> "年度聚焦"
                    }, fontSize = 12.sp, fontWeight = FontWeight.Bold, color = c.blue)
                    Text(data.peakDay?.key?.toString() ?: "这段时间暂无计时", fontSize = 12.sp, color = c.ink)
                    Text("活跃天数  ${data.days} 天", fontSize = 11.sp,color = c.inkSecondary)
                    Text("单日峰值  ${(data.peakDay?.value ?: 0.0).toLong()/60} 分钟",fontSize = 11.sp,color = c.red)
                    data.topic?.let { Text(it, fontSize = 11.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, color = c.inkSecondary) }
                }
            }
        } else if (!model.recordError) {
            Box(Modifier.height(145.dp),contentAlignment = Alignment.CenterStart) { Text("正在读取学习记录…", color = c.muted, fontSize = 13.sp) }
        }
        if (model.recordError) TextButton(onClick = model::refresh) { Text("学习记录暂不可读 · 重试") }
        val detailVisible = remember { androidx.compose.animation.core.MutableTransitionState(false) }
        detailVisible.targetState = expanded && data != null
        AnimatedVisibility(detailVisible, enter = expandVertically(), exit = shrinkVertically()) {
            Column(Modifier.fillMaxWidth().padding(top = 10.dp)) {
                HorizontalDivider(color = c.line)
                Text("计时明细", Modifier.padding(vertical = 6.dp),color = c.ink,fontWeight = FontWeight.Bold,fontSize = 13.sp)
                if (data?.entries.isNullOrEmpty()) Text("这段时间暂无计时明细",color = c.muted,fontSize = 12.sp)
                else {
                    val entries = remember(data) { data!!.entries.sortedByDescending { it.label } }
                    androidx.compose.foundation.lazy.LazyColumn(Modifier.fillMaxWidth().heightIn(max = 126.dp)) {
                        items(entries.size) { i ->
                            val entry = entries[i]
                            Text(entry.label + if (entry.seconds > 0) " · ${entry.seconds.toLong()} 秒" else "",
                                color = c.inkSecondary, fontSize = 12.sp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun StudyPlot(data: HomeStats, mode: ChartMode, colors: List<Color>, modifier: Modifier) {
    val c = LocalNautilusColors.current
    var secondHalf by remember(data.first) { mutableStateOf(LocalDate.now().monthValue > 6) }
    val yearHeat = mode == ChartMode.Heatmap && data.period == HomePeriod.Year
    val values = remember(data, mode, secondHalf) {
        when {
            yearHeat -> {
                val start = if (secondHalf) data.first.plusMonths(6) else data.first
                List(java.time.temporal.ChronoUnit.DAYS.between(start, start.plusMonths(6)).toInt()) {
                    data.dailyTotals[start.plusDays(it.toLong())] ?: 0.0
                }
            }
            mode == ChartMode.Bar -> data.bars
            else -> data.bins
        }
    }
    val max = values.maxOrNull()?.coerceAtLeast(1.0) ?: 1.0
    val paint = remember(c) { android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        color = c.muted.toArgb(); textAlign = android.graphics.Paint.Align.CENTER
    } }
    Column(modifier) {
        if (yearHeat) Row {
            listOf(false,true).forEach { half ->
                Text(if (half) "下半年" else "上半年",Modifier.selectable(secondHalf == half, role = Role.Tab) { secondHalf = half }.padding(4.dp),
                    fontSize = 10.sp,color = if (half == secondHalf) c.red else c.muted)
            }
        }
        Canvas(Modifier.fillMaxSize()) {
            paint.textSize = 9.sp.toPx()
            val foot = 14.dp.toPx()
            val h = size.height-foot
            val w = size.width
            fun ink(i: Int): Color {
                val strength = values[i]/max
                return colors[when { strength <= 0 -> 0; strength >= 1 -> 4; strength >= .72 -> 3; strength >= .4 -> 2; else -> 1 }]
            }
            fun label(s: String,x: Float,y: Float) = drawContext.canvas.nativeCanvas.drawText(s,x,y,paint)
            when (mode) {
                ChartMode.Heatmap -> {
                    val week = data.period == HomePeriod.Week
                    val day = data.period == HomePeriod.Day
                    val pad = if (data.period == HomePeriod.Month) data.first.dayOfWeek.value - 1 else 0
                    val cols = when { yearHeat -> (values.size+6)/7; day -> 6; else -> 7 }
                    val rows = when { yearHeat -> 7; week -> 6; else -> (values.size + pad + cols - 1)/cols }
                    val left = if (week || day) 14.dp.toPx() else 0f
                    val cell = min((w-left)/cols,h/rows)
                    val gap = min(2.dp.toPx(),cell*.13f)
                    values.indices.forEach { i ->
                        val col = if (week || yearHeat) i/rows else (i+pad)%cols
                        val row = if (week || yearHeat) i%rows else (i+pad)/cols
                        drawRoundRect(ink(i),Offset(left+col*cell,row*cell),Size(cell-gap,cell-gap),CornerRadius(gap))
                    }
                    if (!yearHeat) repeat(cols) { col -> label(if (day) "+$col" else "一二三四五六日"[col].toString(),left+(col+.5f)*cell,rows*cell+foot*.8f) }
                    if (week || day) repeat(rows) { row ->
                        if (day || row%2 == 0) label((row*(if (day) 6 else 4)).toString().padStart(2,'0'),left*.4f,(row+.7f)*cell)
                    }
                }
                ChartMode.Bar -> {
                    val step = w/values.size
                    values.forEachIndexed { i, value ->
                        val bar = (value/max*h).toFloat()
                        drawRect(colors[0],Offset(i*step,h-1.dp.toPx()),Size(step*.72f,1.dp.toPx()))
                        drawRect(ink(i),Offset(i*step,h-bar),Size(step*.72f,bar))
                        if (values.size <= 7 || i % ((values.size+5)/6) == 0)
                            label(if (data.period == HomePeriod.Week) "一二三四五六日"[i].toString() else (if (data.period == HomePeriod.Day) i else i+1).toString(),(i+.45f)*step,h+foot*.8f)
                    }
                }
                ChartMode.Radar -> {
                    val radius = min(w*.49f,h*.94f)
                    val center = Offset(w/2,h)
                    val scale = max(max, when(data.period) { HomePeriod.Day -> 3600.0; HomePeriod.Week -> 14400.0; else -> 1.0 })
                    fun point(angle: Double, r: Float) = center+Offset(cos(angle).toFloat()*r,sin(angle).toFloat()*r)
                    val inner = radius*.63f
                    values.forEachIndexed { i,value ->
                        val angle = -PI + (i+.5)*PI/values.size
                        val half = min(PI/values.size*.32,.09)
                        fun wedge(r: Float) = Path().apply {
                            listOf(point(angle-half,inner),point(angle-half,r),point(angle+half,r),point(angle+half,inner)).forEachIndexed { n,p ->
                                if (n==0) moveTo(p.x,p.y) else lineTo(p.x,p.y)
                            }; close()
                        }
                        drawPath(wedge(radius),colors[0])
                        if (value>0) drawPath(wedge(inner+(radius-inner)*(value/scale).toFloat()),ink(i))
                    }
                    label("${data.seconds.toLong()/60} 分钟",center.x,h)
                }
            }
        }
    }
}
