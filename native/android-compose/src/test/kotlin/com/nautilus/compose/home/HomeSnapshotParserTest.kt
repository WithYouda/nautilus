package com.nautilus.compose.home

import com.google.gson.Gson
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Test

class HomeSnapshotParserTest {
    private val first = LocalDate.parse("2026-11-30")
    private fun json(source: String) = JsonParser.parseString(source).asJsonObject
    private fun payload(period: HomePeriod, totals: List<Double>, days: Int, start: LocalDate = first): JsonObject {
        val last = when(period) {
            HomePeriod.Day -> start.plusDays(1)
            HomePeriod.Week -> start.plusWeeks(1)
            HomePeriod.Month -> start.plusMonths(1)
            HomePeriod.Year -> start.plusYears(1)
        }
        return Gson().toJsonTree(mapOf("kind" to period.wire, "first" to start.toString(), "last" to last.toString(),
            "timezone" to "UTC", "seconds" to totals.sum(), "days" to days,
            "bins" to totals.map { mapOf("seconds" to it,"segments" to emptyList<Any>()) })).asJsonObject
    }
    @Test fun latestPositiveDailyPeakWinsWithinFloatingPointNoise() {
        val first = LocalDate.of(2026,11,30)
        val bins = MutableList(42) { 0.0 }.apply { this[0] = 1.00000000001; this[30] = 1.0 }
        val week = HomeStats(HomePeriod.Week,first,first.plusWeeks(1),bins.sum(),2,bins,emptyList(),null)
        assertEquals(first.plusDays(5),week.peakDay?.key)
        bins[0] += .000001
        assertEquals(first,week.copy(bins=bins).peakDay?.key)
    }

    @Test fun localJavaReadModelUsesNumericWeekBinsAndPreservesDisplayOnlyResume() {
        val week = payload(HomePeriod.Week,List(42) { if (it==6) 120.0 else 0.0 },1)
        week.add("bins",Gson().toJsonTree(List(42) { if (it==6) 120 else 0 }))
        val label = "2026-12-01 00:00 +00:00 至 2026-12-01 00:02 +00:00 · 00:02:00 · 主动计时"
        week.add("segments",Gson().toJsonTree(List(42) { if (it==6) listOf(label) else emptyList() }))
        val data = json("""{"teacher":"李老师","timezone":"UTC","todaySummary":"待学 1 项 · 完成 0 项","todayTitle":"读书","resumeSummary":"上次练习"}""")
        data.add("week",week)
        val snapshot = HomeSnapshotParser.snapshot(data.toString(),ZoneId.of("UTC")) { first }!!
        assertEquals("李老师",snapshot.teacher)
        assertEquals("上次练习",snapshot.overview.resumeTitle)
        assertFalse(snapshot.overview.resolved)
        assertEquals("读书",snapshot.overview.task)
        assertEquals(label,snapshot.stats.entries.single().label)
        assertEquals(first.plusDays(1),snapshot.stats.peakDay?.key)
    }
    @Test fun cachedGatewayBundleAndExpiredOrDifferentDeviceDate() {
        val data = json("""{"anchor":"2026-11-30","device_zone":"UTC","stats_zone":"UTC","overview":{"items":[],"overdue":[],"resume":null},"preferences":{"teacher_display_name":"林老师"},"coach":{"candidates":[{"title":"阅读计划"}]}}""")
        data.add("stats",payload(HomePeriod.Week,List(42) { 0.0 },0))
        val snapshot = HomeSnapshotParser.snapshot(data.toString(),ZoneId.of("UTC")) { first }!!
        assertEquals("待学 0 项 · 完成 0 项",snapshot.overview.summary)
        assertEquals("阅读计划",snapshot.suggestion)
        assertNull(snapshot.stats.peakDay)
        assertTrue(snapshot.overview.resolved)
        assertEquals(0,snapshot.stats.days)
        assertNull(HomeSnapshotParser.snapshot(data.toString(),ZoneId.of("Asia/Shanghai")) { first })
        assertNull(HomeSnapshotParser.snapshot(data.toString(),ZoneId.of("UTC")) { first.plusDays(1) })
    }
    @Test fun overviewPrefersPendingTaskAndPreservesRoomScope() {
        val data = json("""{"items":[{"title":"历史","status":"completed"},{"title":"练习","plan_id":"p","action_id":"a","status":"open"}],"overdue":[],"resume":{"conversation_id":"c","scope":"plan","target_id":"p","title":"阅读","preview":{"content":"下次继续"}}}""")
        val view = HomeSnapshotParser.overview(data)
        assertEquals("待学 1 项 · 完成 1 项",view.summary)
        assertEquals("练习",view.task)
        assertEquals("a",view.actionId)
        assertEquals(RoomLink("c","阅读","plan","p","下次继续"),view.room)
    }
    @Test fun everyHourMapsToItsFourHourWeekCellAndDayBar() {
        val hours = List(168) { hour -> if (hour/24 == 2) 0.0 else (hour+1).toDouble() }
        val totals = hours.chunked(4).map { it.sum() }
        val weekly = HomeSnapshotParser.statistics(payload(HomePeriod.Week,totals,6))
        assertEquals(42,weekly.bins.size)
        assertEquals(hours.slice(24..27).sum(),weekly.bins[6],0.0)
        assertEquals(hours.chunked(24).map { it.sum() },weekly.bars)
        assertEquals(6,weekly.days)
        assertEquals(first.plusDays(6),weekly.peakDay?.key)
        assertEquals(hours.takeLast(24).sum(),weekly.peakDay!!.value,0.0)
        val daily = HomeSnapshotParser.statistics(payload(HomePeriod.Day,hours.take(24),1))
        assertEquals(hours.take(24),daily.bars)
        assertEquals(hours.take(24),daily.bins)
    }
    @Test fun yearUsesLocalSegmentDatesForDailyPeakAndRetainsSubminuteTime() {
        val year = payload(HomePeriod.Year,List(12) { if(it==0) 51.5 else 0.0 },2,LocalDate.parse("2026-01-01"))
        val entries = year.getAsJsonArray("bins")[0].asJsonObject.getAsJsonArray("segments")
        for ((day,seconds) in listOf("01" to 15.0,"02" to 20.0,"02" to 16.5))
            entries.add(json("""{"start":"2026-01-${day}T01:10:00+08:00","end":"2026-01-${day}T01:11:00+08:00","seconds":$seconds}"""))
        val stats = HomeSnapshotParser.statistics(year)
        assertEquals(0,stats.seconds.toInt()/60)
        assertEquals(LocalDate.of(2026,1,2),stats.peakDay!!.key)
        assertEquals(36.5,stats.peakDay!!.value,0.0)
        assertEquals(2,stats.days)
    }
}
