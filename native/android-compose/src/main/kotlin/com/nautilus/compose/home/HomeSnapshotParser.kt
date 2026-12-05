package com.nautilus.compose.home

import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.time.LocalDate
import java.time.ZoneId

enum class HomePeriod(val wire: String, val label: String) {
    Day("day", "日"), Week("week", "周"), Month("month", "月"), Year("year", "年")
}
enum class ChartMode { Radar, Bar, Heatmap }

internal data class RoomLink(val id: String, val title: String, val scope: String, val targetId: String?, val preview: String?)
internal data class Overview(
    val summary: String, val task: String?, val planId: String?, val actionId: String?,
    val room: RoomLink?, val resumeTitle: String?, val resolved: Boolean
)
internal data class TimeEntry(val date: LocalDate, val label: String, val seconds: Double)
internal data class HomeStats(
    val period: HomePeriod, val first: LocalDate, val last: LocalDate, val seconds: Double, val days: Int,
    val bins: List<Double>, val entries: List<TimeEntry>, val topic: String?
) {
    val bars = if (period == HomePeriod.Week) bins.chunked(6).map { it.sum() } else bins
    val dailyTotals: Map<LocalDate, Double> = when (period) {
        HomePeriod.Day -> mapOf(first to seconds)
        HomePeriod.Month, HomePeriod.Week -> bars.mapIndexed { i, value -> first.plusDays(i.toLong()) to value }.toMap()
        HomePeriod.Year -> entries.groupingBy { it.date }.fold(0.0) { sum, entry -> sum + entry.seconds }
    }
    val peakDay = dailyTotals.values.maxOrNull()?.let { peak ->
        dailyTotals.entries.filter { it.value > 0 && peak - it.value <= 1e-9 }.maxByOrNull { it.key }
    }
}

internal data class HomeSnapshot(val overview: Overview, val stats: HomeStats, val zone: ZoneId, val teacher: String?, val suggestion: String?)
internal fun JsonObject.string(key: String) = get(key)?.takeIf { it.isJsonPrimitive }?.asString?.takeIf(String::isNotBlank)
internal fun JsonObject.obj(key: String) = get(key)?.takeIf { it.isJsonObject }?.asJsonObject
private fun JsonObject.array(key: String) = getAsJsonArray(key)?.asList().orEmpty()
private fun JsonElement.amount() = asDouble.also { require(it.isFinite() && it >= 0) }

internal object HomeSnapshotParser {
    fun room(data: JsonObject) = RoomLink(requireNotNull(data.string("conversation_id")), data.string("title") ?: "上次学习",
        data.string("scope") ?: "independent", data.string("target_id"), data.obj("preview")?.string("content"))

    fun overview(data: JsonObject): Overview {
        val items = data.getAsJsonArray("items").map { it.asJsonObject }
        val (finished, pending) = items.partition { it.string("status") == "completed" }
        val task = pending.firstOrNull() ?: finished.firstOrNull() ?: data.array("overdue").firstOrNull()?.asJsonObject
        val resume = data.obj("resume")?.let(::room)
        return Overview("待学 ${pending.size} 项 · 完成 ${finished.size} 项", task?.string("title"),
            task?.string("plan_id"), task?.string("action_id"), resume, resume?.title, true)
    }

    fun statistics(data: JsonObject, period: HomePeriod = HomePeriod.entries.first { it.wire == data.string("kind") }): HomeStats {
        val first = LocalDate.parse(data.get("first").asString)
        val last = LocalDate.parse(data.get("last").asString)
        val count = when (period) {
            HomePeriod.Day -> 24
            HomePeriod.Week -> 42
            HomePeriod.Month -> first.lengthOfMonth()
            HomePeriod.Year -> 12
        }
        val bins = data.getAsJsonArray("bins")
        require(bins.size() == count && last > first)
        val entries = mutableListOf<TimeEntry>()
        val totals = bins.mapIndexed { index, bin ->
            if (bin.isJsonObject) {
                val group = bin.asJsonObject
                for (s in group.array("segments")) {
                    val segment = s.asJsonObject
                    val start = segment.get("start").asString
                    val end = segment.get("end").asString
                    entries += TimeEntry(LocalDate.parse(start.take(10)), "${start.take(16).replace('T', ' ')} 至 ${end.substring(11,16)}", segment.get("seconds").amount())
                }
                group.get("seconds").amount()
            } else {
                data.getAsJsonArray("segments")?.get(index)?.asJsonArray?.forEach { s ->
                    val label = s.asString
                    entries += TimeEntry(LocalDate.parse(label.take(10)), label, 0.0)
                }
                bin.amount()
            }
        }
        return HomeStats(period, first, last, data.get("seconds").amount(), data.get("days").asInt,
            totals, entries, data.string("top_topic"))
    }

    fun snapshot(json: String, deviceZone: ZoneId, today: (ZoneId) -> LocalDate = { LocalDate.now(it) }): HomeSnapshot? {
        val data = JsonParser.parseString(json).asJsonObject
        val zone = (data.string("stats_zone") ?: data.string("timezone") ?: data.obj("stats")?.string("timezone"))?.let(ZoneId::of) ?: deviceZone
        if (data.string("device_zone")?.let { it != deviceZone.id } == true) return null
        if (data.string("anchor")?.let { LocalDate.parse(it) != today(zone) } == true) return null
        val stats = statistics(data.obj("stats") ?: data.getAsJsonObject("week"), HomePeriod.Week)
        if (today(zone) < stats.first || today(zone) >= stats.last) return null
        val overview = data.obj("overview")?.let {
            if (it.string("today")?.let(LocalDate::parse)?.let { d -> d != today(deviceZone) } == true) return null
            overview(it)
        } ?: Overview(requireNotNull(data.string("todaySummary")), data.string("todayTitle"), null, null, null, data.string("resumeSummary"), false)
        return HomeSnapshot(overview, stats, zone, data.obj("preferences")?.string("teacher_display_name") ?: data.string("teacher"),
            data.obj("coach")?.array("candidates")?.firstOrNull()?.asJsonObject?.string("title") ?: data.string("teacherSummary"))
    }
}
