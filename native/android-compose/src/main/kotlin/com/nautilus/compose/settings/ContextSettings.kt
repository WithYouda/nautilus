package com.nautilus.compose.settings

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.nautilus.compose.room.*
import kotlin.math.roundToInt

internal data class ContextDefaults(
    val mode: String = "ratio", val ratio: Double = .8, val fixed: String = "", val keep: Int = 2,
    val summaryProvider: String? = null, val summaryModel: String? = null,
) {
    val valid get() = mode != "fixed" || parseContextLimit(fixed) != null
    fun json() = JsonObject().apply {
        addProperty("mode", mode)
        addProperty("ratio", ratio)
        addProperty("fixed_tokens", parseContextLimit(fixed))
        addProperty("keep_recent_turns", keep)
        add("summary_model", if (summaryModel == null) JsonNull.INSTANCE else fields(
            "provider_profile_id" to summaryProvider, "provider_model_id" to summaryModel))
    }
}
internal fun contextDefaults(preferences: JsonObject): ContextDefaults {
    val rule = preferences.obj("context_compaction") ?: return ContextDefaults()
    val summary = rule.obj("summary_model")
    return ContextDefaults(rule.pText("mode", "ratio"), rule.pText("ratio").toDoubleOrNull() ?: .8,
        rule.pText("fixed_tokens"), rule.pText("keep_recent_turns").toIntOrNull() ?: 2,
        summary?.stringOrNull("provider_profile_id"), summary?.stringOrNull("provider_model_id"))
}

@Composable private fun ContextSettingsBlock(label: String, number: String? = null, content: @Composable ColumnScope.() -> Unit) {
    val c = contextColors()
    val shape = RoundedCornerShape(14.dp)
    Column(Modifier.fillMaxWidth().clip(shape).background(lerp(c.sheet, c.blue, .045f))
        .border(1.dp, lerp(c.line, c.blue, .30f), shape).padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            if (number != null) ContextText(number, 11.0, c.red, Modifier.padding(end = 6.dp), FontWeight.Bold, mono = true)
            ContextText(label, 13.5, c.ink, Modifier.weight(1f), FontWeight.Bold)
        }
        content()
    }
}

@Composable internal fun ModelCompactSettings(choice: String, input: String, enabled: Boolean,
    choose: (String) -> Unit, edit: (String) -> Unit) {
    val c = contextColors()
    ContextSettingsBlock("自动压缩触发上限") {
        ContextChips(compactChoices("沿用全局默认", settings = true), choice, enabled, choose)
        if (choice !in listOf("off", "inherit"))
            ContextField(input, edit, "Token 数量，如 560000", Modifier.fillMaxWidth(), mono = true, enabled = enabled)
        ContextText("对话上下文达到该值时自动浓缩较早历史；若高于模型窗口的 85%，将自动预留余量用于生成摘要。",
            11.5, c.secondary)
    }
}

@Composable internal fun GlobalCompactSettings(rule: ContextDefaults, models: List<ToolModel>, enabled: Boolean, change: (ContextDefaults) -> Unit) {
    val c = contextColors()
    ContextSettingsBlock("上下文自动压缩（全局默认）") {
        ContextText("默认触发方式", 13.0, c.ink, weight = FontWeight.SemiBold)
        ContextChips(linkedMapOf("ratio" to "按窗口比例 ${(rule.ratio * 100).roundToInt()}%", "fixed" to "固定 Token 上限", "off" to "关闭"),
            rule.mode, enabled) { change(rule.copy(mode = it, fixed = if (it == "fixed" && rule.fixed.isBlank()) "560000" else rule.fixed)) }
        if (rule.mode == "fixed") {
            ContextText("全局固定触发上限（Token）", 13.0, c.ink, weight = FontWeight.SemiBold)
            ContextField(rule.fixed, { change(rule.copy(fixed = it)) }, "Token 数量，如 560000", Modifier.fillMaxWidth(), mono = true, enabled = enabled)
            if (!rule.valid) ContextText("请输入有效的 Token 上限（至少 10k）", 11.5, c.red)
        }
        ContextText("压缩时保留最近原文", 13.0, c.ink, weight = FontWeight.SemiBold)
        ContextChips(linkedMapOf("1" to "最近 1 轮", "2" to "最近 2 轮（推荐）", "3" to "最近 3 轮", "0" to "全部压缩"),
            rule.keep.toString(), enabled) { change(rule.copy(keep = it.toInt())) }
        ContextText("压缩摘要模型", 13.0, c.ink, weight = FontWeight.SemiBold)
        val options = modelOptions("summary", rule.summaryModel.orEmpty(), models.filter { it.chat }).map {
            if (it.id.isEmpty()) it.copy(label = "沿用当前对话模型（默认）") else it
        }
        ToolSelect("压缩摘要模型", rule.summaryModel.orEmpty(), options, enabled, searchable = true, labelAbove = false) { id ->
            val model = models.firstOrNull { it.id == id }
            change(rule.copy(summaryProvider = model?.provider, summaryModel = model?.id))
        }
        ContextText("单个模型在「编辑模型 → 能力」或学习室上下文弹层中设置的上限，会优先覆盖此处的全局规则。", 11.5, c.secondary)
    }
}
