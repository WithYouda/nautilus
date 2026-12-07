package com.nautilus.compose.room

import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import kotlinx.coroutines.launch
import java.util.Locale
import kotlin.math.roundToInt

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun ContextSheet(context: RoomContext, editing: Boolean, setEditing: (Boolean) -> Unit,
    roomBusy: Boolean, retry: () -> Unit, creationError: Boolean, close: () -> Unit) {
    val c = contextColors()
    val scope = rememberCoroutineScope()
    val android = LocalContext.current
    val state = context.status
    val checkpoint = state?.checkpoint
    val writable = !context.loading && !context.working && !roomBusy && context.error == null
    var manual by remember(context) { mutableStateOf(false) }
    fun finish(text: String) {
        Toast.makeText(android, text, Toast.LENGTH_SHORT).show()
        close()
    }
    fun undo() {
        if (checkpoint == null || !writable) return
        scope.launch {
            if (context.change("DELETE", "checkpoint", checkpoint.id))
                finish(if (context.status?.checkpoint == null) "已撤销压缩，恢复完整上下文" else "已撤销本次压缩")
        }
    }
    val canLeave = !context.working
    ModalBottomSheet(onDismissRequest = { if (canLeave) close() }, dragHandle = null, containerColor = c.sheet,
        scrimColor = if (c.night) Color.Black.copy(alpha = .56f) else Color(0xFF0F1722).copy(alpha = .34f),
        shape = RoundedCornerShape(topStart = 26.dp, topEnd = 26.dp),
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true,
            confirmValueChange = { it != SheetValue.Hidden || canLeave })) {
        BackHandler(enabled = editing && canLeave) { setEditing(false) }
        Column(Modifier.fillMaxWidth().heightIn(max = LocalConfiguration.current.screenHeightDp.dp * .78f)) {
            Spacer(Modifier.align(Alignment.CenterHorizontally).padding(top = 10.dp, bottom = 6.dp)
                .size(36.dp, 4.dp).background(c.strong, CircleShape))
            key(editing) {
                Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState())
                    .padding(start = 18.dp, end = 18.dp, top = 6.dp, bottom = 22.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    if (creationError || context.error != null) Row(verticalAlignment = Alignment.CenterVertically) {
                        ContextText(context.error ?: "暂时无法读取上下文", 13.0, c.red, Modifier.weight(1f))
                        ContextLink("重新读取", c.blue, !context.working, retry)
                    }
                    if (state == null) {
                        if (context.error == null && !creationError) ContextText("正在读取上下文…", 13.0, c.secondary)
                    } else if (editing && checkpoint != null) {
                        var summary by remember(checkpoint) { mutableStateOf(checkpoint.summary) }
                        Row(verticalAlignment = Alignment.Top) {
                            Column(Modifier.weight(1f)) {
                                ContextText("压缩接续摘要", 15.5, c.ink, weight = FontWeight.Bold)
                                ContextText("仅影响发给模型的精简背景，原聊天记录保持不变", 12.0, c.secondary)
                            }
                            ContextLink("返回", c.blue, canLeave) { setEditing(false) }
                        }
                        ContextField(summary, { if (it.length <= 32000) summary = it }, "压缩接续摘要", Modifier.fillMaxWidth(),
                            single = false, enabled = writable)
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            CompactButton("保存摘要", writable && summary.isNotBlank(), Modifier.weight(1f)) {
                                scope.launch {
                                    if (context.change("PUT", "checkpoint", checkpoint.id, body = fields("summary" to summary.trim())))
                                        finish("已更新压缩摘要")
                                }
                            }
                            Box(Modifier.height(42.dp).clip(RoundedCornerShape(13.dp))
                                .border(1.dp, lerp(c.line, c.red, .35f), RoundedCornerShape(13.dp))
                                .clickable(writable, role = Role.Button, onClick = ::undo).padding(horizontal = 16.dp),
                                contentAlignment = Alignment.Center) { ContextText("撤销压缩", 13.0, c.red) }
                        }
                    } else {
                        ContextHeader(state)
                        ContextMeter(state)
                        HorizontalDivider(color = c.line)
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            ContextLabel("自动压缩触发上限", "仅作用于当前模型")
                            var showCustom by remember(context, state.limitChoice, state.configuredLimit) { mutableStateOf(state.limitChoice == "custom") }
                            var input by remember(context, state.configuredLimit) { mutableStateOf(state.configuredLimit?.toString().orEmpty()) }
                            var invalid by remember { mutableStateOf(false) }
                            fun apply(choice: String) {
                                if (choice == "custom" && parseContextLimit(input) == null) { invalid = true; return }
                                invalid = false
                                scope.launch {
                                    if (context.change("PUT", "limit", body = contextLimitBody(choice, input)))
                                        showCustom = context.status?.limitChoice == "custom"
                                }
                            }
                            val inherit = state.globalLimit?.let { "默认 (${contextTokens(it)})" } ?: "默认"
                            ContextChips(compactChoices(inherit), if (showCustom) "custom" else state.limitChoice, writable && state.model != null) {
                                if (it == "custom") showCustom = true else apply(it)
                            }
                            if (showCustom) Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                                ContextField(input, { input = it; invalid = false }, "输入 Token，如 560000 或 560k",
                                    Modifier.weight(1f), mono = true, enabled = writable)
                                Box(Modifier.height(38.dp).clip(RoundedCornerShape(11.dp)).background(c.blue)
                                    .clickable(writable, role = Role.Button) { apply("custom") }.padding(horizontal = 13.dp),
                                    contentAlignment = Alignment.Center) { ContextText("应用", 12.0, Color.White) }
                            }
                            if (invalid) ContextText("请输入有效的 Token 上限（至少 10k）", 11.5, c.red)
                            if (state.clamped && state.configuredLimit != null && state.effectiveLimit != null && state.configuredLimit > state.effectiveLimit)
                                ContextText("设定值 ${contextTokens(state.configuredLimit)} 过近窗口上限，已自动按安全护栏生效为 ${contextTokens(state.effectiveLimit)}（预留 15% 供摘要生成）。", 11.5, c.amber)
                        }
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            ContextLabel("手动压缩上下文", if (state.keep == 0) "全部压缩" else "保留最近 ${state.keep} 轮完整问答")
                            var focus by remember(context) { mutableStateOf("") }
                            ContextField(focus, { if (it.length <= 2000) focus = it }, "可选：补充本次压缩希望重点保留的内容…",
                                Modifier.fillMaxWidth(), enabled = writable)
                            CompactButton(if (manual) "正在压缩上下文…" else "立即压缩上下文",
                                writable && state.canCompact, Modifier.fillMaxWidth(), icon = true) {
                                scope.launch {
                                    manual = true
                                    try {
                                        val body = JsonObject().apply { if (focus.isNotBlank()) addProperty("focus_hint", focus.trim()) }
                                        if (context.change("POST", "compact", body = body)) {
                                            val after = context.status?.total
                                            finish(if (after != null) "已压缩较早上下文（${contextTokens(state.total)} → ${contextTokens(after)}）" else "已压缩较早上下文")
                                        }
                                    } finally { manual = false }
                                }
                            }
                        }
                        if (checkpoint != null) Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(13.dp)).background(c.surface)
                            .border(1.dp, c.line, RoundedCornerShape(13.dp)).padding(horizontal = 12.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            ContextText("已浓缩 ${checkpoint.count} 条较早消息（原消息完整保留）", 12.0, c.secondary, Modifier.weight(1f))
                            ContextLink("查看摘要", c.blue, !context.working) { setEditing(true) }
                            ContextLink("撤销", c.red, writable, ::undo)
                        }
                    }
                }
            }
        }
    }
}

@Composable private fun ContextHeader(state: ContextStatus) {
    val c = contextColors()
    val limit = state.effectiveLimit
    val rem = limit?.minus(state.total)
    val condition = when {
        rem != null && rem > 0 -> "距自动压缩还剩 ${contextTokens(rem, true)}"
        limit != null -> "已达自动压缩线（${contextTokens(limit)}）"
        state.window == null && state.mode != "off" -> "窗口长度未知"
        else -> "自动压缩已关闭"
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Column(Modifier.weight(1f)) {
            ContextText(state.model ?: "未选择模型", 15.5, c.ink, weight = FontWeight.Bold)
            ContextText("${contextTokens(state.total, true)} / ${state.window?.let { contextTokens(it) } ?: "—"} · $condition", 12.0, c.secondary)
        }
        Column(horizontalAlignment = Alignment.End) {
            ContextText(state.windowRatio?.let { String.format(Locale.ROOT, "%.1f%%", it * 100) } ?: "—",
                20.0, c.tone(state.tone), weight = FontWeight.Bold, mono = true)
            ContextText("窗口占比", 11.0, c.muted)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable private fun ContextMeter(state: ContextStatus) {
    val c = contextColors()
    val window = state.window?.takeIf { it > 0 }
    val tick = if (window != null && state.effectiveLimit != null) (state.effectiveLimit.toFloat() / window).coerceIn(.08f, .92f) else null
    val segments = listOf(Triple("系统与资料", state.system, c.blue.copy(alpha = .42f)),
        Triple("压缩摘要", state.summary, Color(0xFF6C5B8C)), Triple("对话历史", state.history, c.tone(state.tone)))
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        Box(Modifier.fillMaxWidth().height(18.dp)) {
            ContextText("0", 10.5, c.muted, Modifier.align(Alignment.TopStart), mono = true)
            ContextText(window?.let { contextTokens(it) } ?: "—", 10.5, c.muted, Modifier.align(Alignment.TopEnd), mono = true)
            if (tick != null) Layout(content = {
                ContextText("压缩线 ${contextTokens(requireNotNull(state.effectiveLimit))}", 10.5, c.red,
                    Modifier.background(lerp(c.sheet, c.red, .09f), CircleShape).padding(horizontal = 6.dp, vertical = 1.dp),
                    weight = FontWeight.SemiBold, mono = true)
            }, modifier = Modifier.fillMaxSize()) { children, bounds ->
                val label = children.single().measure(bounds.copy(minWidth = 0, minHeight = 0))
                layout(bounds.maxWidth, bounds.maxHeight) {
                    label.place((bounds.maxWidth * tick - label.width / 2f).roundToInt().coerceIn(0, bounds.maxWidth - label.width), 0)
                }
            }
        }
        Box(Modifier.fillMaxWidth().height(10.dp)) {
            Canvas(Modifier.fillMaxSize().clip(CircleShape).background(c.surface).border(1.dp, c.line, CircleShape)) {
                if (window != null) {
                    var x = 0f
                    for ((_, amount, color) in segments) {
                        val width = size.width * amount.toFloat() / window
                        drawRect(color, Offset(x, 0f), Size(width, size.height))
                        x += width
                    }
                }
            }
            if (tick != null) Canvas(Modifier.fillMaxSize()) {
                val x = size.width * tick
                drawLine(c.red, Offset(x, -3.dp.toPx()), Offset(x, size.height + 3.dp.toPx()), 2.dp.toPx(), StrokeCap.Round)
            }
        }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            segments.forEach { (name, amount, color) ->
                if (name != "压缩摘要" || amount > 0) Row(verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    Spacer(Modifier.size(7.dp).background(color, RoundedCornerShape(2.dp)))
                    ContextText("$name ${contextTokens(amount)}", 11.4, c.secondary)
                }
            }
        }
    }
}

@Composable private fun ContextLabel(label: String, hint: String) {
    val c = contextColors()
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
        ContextText(label, 13.0, c.ink, weight = FontWeight.SemiBold)
        ContextText(hint, 11.3, c.muted)
    }
}
@Composable private fun ContextLink(text: String, color: Color, enabled: Boolean, click: () -> Unit) {
    ContextText(text, 12.2, color, Modifier.clickable(enabled, role = Role.Button, onClick = click)
        .padding(horizontal = 6.dp, vertical = 4.dp), weight = FontWeight.SemiBold)
}
@Composable private fun CompactButton(text: String, enabled: Boolean, modifier: Modifier, icon: Boolean = false, click: () -> Unit) {
    val c = contextColors()
    Row(modifier.height(42.dp).alpha(if (enabled) 1f else .55f).clip(RoundedCornerShape(13.dp)).background(c.blue)
        .clickable(enabled, role = Role.Button, onClick = click), horizontalArrangement = Arrangement.spacedBy(7.dp, Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically) {
        if (icon) Icon(StudyIcons.Minimize2, null, Modifier.size(16.dp), tint = Color.White)
        ContextText(text, 13.8, Color.White, weight = FontWeight.SemiBold)
    }
}
