package com.nautilus.compose.settings

import com.google.gson.JsonObject

internal data class SettingGroup(val title: String, val sections: Map<String, String>)

internal val settingGroups = listOf(
    SettingGroup("外观与学习", linkedMapOf(
        "appearance" to "显示外观", "roomTheme" to "主题", "general" to "学习方式",
        "persona" to "老师人格", "adaptive" to "自适应偏好", "display" to "回答显示",
        "materials" to "资料与回答", "statistics" to "学习统计")),
    SettingGroup("模型与工具", linkedMapOf(
        "provider" to "AI 提供方", "models" to "默认模型和提示词", "tools" to "学习室工具",
        "search" to "联网搜索", "images" to "图片与 OCR", "generative" to "交互演示",
        "python" to "Python 运行", "obsidian" to "Obsidian 知识库")),
    SettingGroup("提醒与数据", linkedMapOf(
        "reminders" to "学习提醒", "coach" to "自动复盘", "sync" to "设备与同步", "diagnostics" to "诊断"))
)

internal data class ProfileRecord(val id: String, val name: String, val facts: List<Pair<String,String>>)
internal data class ProfileDirectory(val active: String, val records: List<ProfileRecord>) {
    val current get() = records.find { it.id == active }
}

internal fun parseProfileDirectory(data: JsonObject): ProfileDirectory {
    val profiles = data.getAsJsonArray("profiles").map {
        val profile = it.asJsonObject
        val dossier = profile.getAsJsonObject("dossier")
        fun value(key: String) = dossier[key]?.takeUnless { field -> field.isJsonNull }?.asString
        val minutes = dossier["total_minutes"].asInt
        val duration = if (minutes >= 60) "${minutes/60} 小时 ${minutes%60} 分" else "$minutes 分钟"
        ProfileRecord(profile["id"].asString, profile["name"].asString, listOf(
            "启航日期" to (value("started_date")?.let { date -> "$date · 已相伴 ${value("days_since_start")} 天" } ?: "尚未记录"),
            "累计学习" to "$duration · 共 ${value("active_days")} 天",
            "专注次数" to "${value("session_count")} 次计时 · 日均 ${value("daily_avg_minutes")} 分钟",
            "最常学习" to (value("top_topic") ?: "尚未记录")))
    }
    return ProfileDirectory(data["active_profile_id"].asString, profiles)
}
