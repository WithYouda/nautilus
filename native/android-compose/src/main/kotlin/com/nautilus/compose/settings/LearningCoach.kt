package com.nautilus.compose.settings

import android.net.Uri
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.ports.HostAppControlPort
import java.time.ZoneId
import java.util.UUID

interface SettingsReminderNavigation {
    fun openReminderTarget(kind: String, href: String)
}

@Composable
internal fun LearningCoach(page: String, api: SettingsApi, control: HostAppControlPort) {
    val reminder = page == "reminders"
    val path = "/api/learning/coach/" + if (reminder) "reminders/settings" else "settings"
    val load = learningLoad(api) { api.get(path).asJsonObject }
    LearningStatus(load)
    val saved = load.data ?: return
    var draft by remember(saved, load.readEpoch) { mutableStateOf(saved.deepCopy()) }
    val dirty = saved != draft
    SettingsDirtyGuard(dirty)
    val key = remember(draft) { UUID.randomUUID().toString() }
    fun edit(block: JsonObject.() -> Unit) { draft = draft.deepCopy().apply(block) }
    fun updateTime(id: String, block: JsonObject.() -> Unit) = edit {
        lObjects("study_times").first { it.lString("id") == id }.block()
    }
    val deviceZone = remember { ZoneId.systemDefault().id }
    val title = if (reminder) "学习提醒" else "自动复盘"
    LearningSection("01", title) {
        LearningToggle("开启$title", draft.lBool("enabled"), !load.busy) { next -> edit {
            addProperty("enabled", next)
            if (next && saved.lString("revision") == "0" && (reminder || lString("timezone") == "UTC")) addProperty("timezone", deviceZone)
        } }
        if (reminder) {
            LearningToggle("系统通知", draft.lBool("browser_enabled"), !load.busy) { edit { addProperty("browser_enabled", it) } }
            TextButton({ control.openSystemSettings("notifications") }) { Text("系统通知设置") }
        } else Text("学习间隙自动复盘", style = MaterialTheme.typography.bodySmall)
    }
    @Composable fun number(label: String, field: String, enabled: Boolean = true) {
        LearningInput(label, draft.lString(field), !load.busy && enabled) { raw ->
            if (raw.length <= 6 && raw.all(Char::isDigit)) edit {
                val n = raw.toIntOrNull()
                if (n == null) addProperty(field, "") else addProperty(field, n)
            }
        }
    }
    @Composable fun timezone(label: String) {
        LearningInput(label, draft.lString("timezone"), !load.busy) { edit { addProperty("timezone", it) } }
        TextButton({ edit { addProperty("timezone", deviceZone) } }, enabled = !load.busy) { Text("使用本机时区") }
    }
    if (!reminder) LearningSection("02", "限额与时区") {
        number("最短间隔（分）", "cooldown_minutes")
        number("单会话上限", "max_calls_per_session")
        number("每日上限", "max_calls_per_day")
        timezone("计数时区")
    } else {
        LearningSection("02", "学习时间") {
            val times = draft.lObjects("study_times")
            TextButton({ edit { getAsJsonArray("study_times").add(lPayload("id" to UUID.randomUUID().toString(), "time" to "").apply {
                add("weekdays", JsonArray().apply { (1..7).forEach { add(it) } })
            }) } }, enabled = !load.busy && times.size < 14) { Text("＋ 添加时间") }
            if (times.isEmpty()) Text("未设固定时间，跟随当前计划安排。")
            times.forEachIndexed { index, slot ->
                val id = slot.lString("id")
                LearningInput("学习时间 ${index + 1}（HH:mm）", slot.lString("time"), !load.busy) { updateTime(id) { addProperty("time", it.take(5)) } }
                val days = slot.lList("weekdays").map { it.asInt }.toSet()
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    listOf("一", "二", "三", "四", "五", "六", "日").forEachIndexed { day, name ->
                        val value = day + 1
                        TextButton({
                            val next = if (value in days) days - value else days + value
                            updateTime(id) { add("weekdays", JsonArray().apply { next.sorted().forEach { add(it) } }) }
                        }, modifier = Modifier.weight(1f), enabled = !load.busy,
                            contentPadding = PaddingValues(0.dp)) { Text(if (value in days) "✓$name" else name) }
                    }
                }
                TextButton({ edit { getAsJsonArray("study_times").remove(index) } }, enabled = !load.busy) { Text("移除学习时间") }
            }
        }
        LearningFold("频率与免打扰") {
            LearningToggle("未开始时追加一次", draft.lBool("followup_enabled"), !load.busy) { edit { addProperty("followup_enabled", it) } }
            number("追加间隔（分钟）", "followup_delay_minutes", draft.lBool("followup_enabled"))
            number("每天最多（次）", "max_per_day")
            timezone("提醒时区")
            LearningToggle("免打扰", draft.lBool("quiet_enabled"), !load.busy) { edit { addProperty("quiet_enabled", it) } }
            LearningInput("免打扰开始（HH:mm）", draft.lString("quiet_start"), !load.busy && draft.lBool("quiet_enabled")) { edit { addProperty("quiet_start", it.take(5)) } }
            LearningInput("免打扰结束（HH:mm）", draft.lString("quiet_end"), !load.busy && draft.lBool("quiet_enabled")) { edit { addProperty("quiet_end", it.take(5)) } }
        }
    }
    Button({
        load.run {
            if (reminder) {
                val clock = Regex("(?:[01]\\d|2[0-3]):[0-5]\\d")
                require(draft.lObjects("study_times").all { it.lList("weekdays").isNotEmpty() && clock.matches(it.lString("time")) }) { "请为每个学习时间选择时刻和星期，或移除空白时间。" }
                require(!draft.lBool("quiet_enabled") || draft.lString("quiet_start") != draft.lString("quiet_end")) { "免打扰的开始和结束时间需要不同。" }
            }
            val body = draft.deepCopy().apply { add("expected_revision", remove("revision")); addProperty("request_key", key) }
            val result = api.put(path, body).asJsonObject
            val updated = if (reminder) result.lObject("settings") else result
            load.data = updated
            draft = updated.deepCopy()
            load.notice = "${title}设置已保存。"
        }
    }, enabled = dirty && !load.busy) { Text(if (reminder) "保存提醒设置" else "保存教练设置") }
    if (reminder) LearningFold("提醒记录") { ReminderHistory(api, control) }
}

@Composable
private fun ReminderHistory(api: SettingsApi, control: HostAppControlPort) {
    val path = "/api/learning/coach/reminders"
    val load = learningLoad(api) { api.get("$path/history").asJsonObject }
    LearningStatus(load)
    val page = load.data ?: return
    val items = page.lObjects("items")
    val status = mapOf("dispatched" to "已提醒", "pending" to "等待提醒", "suppressed" to "已停止提醒", "unavailable" to "安排已变化")
    if (items.isEmpty()) Text("还没有提醒记录。")
    items.forEach { item ->
        Text(item.lString("title"), style = MaterialTheme.typography.titleSmall)
        Text(syncDate(item.lString("dispatched_at", item.lString("scheduled_at"))) + " · " + status[item.lString("status")].orEmpty())
        val navigator = control as? SettingsReminderNavigation
        if (navigator != null && item.lString("status") == "dispatched")
            TextButton({
                load.run {
                    val target = api.post("$path/${Uri.encode(item.lString("id"))}/resolve",
                        lPayload("source_revision" to item.lString("source_revision"))).asJsonObject.lObject("target")
                    navigator.openReminderTarget(target.lString("kind"), target.lString("href"))
                }
            }, enabled = !load.busy) { Text(item.lObject("target").lString("label")) }
    }
    val before = page.lString("next_before")
    if (before.isNotEmpty()) TextButton({ load.run {
        val next = api.get("$path/history", mapOf("before" to before)).asJsonObject
        next.add("items", JsonArray().apply { items.forEach { add(it) }; next.lObjects("items").forEach { add(it) } })
        load.data = next
    } }, enabled = !load.busy) { Text("查看更早提醒") }
}
