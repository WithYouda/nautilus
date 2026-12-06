package com.nautilus.compose.home

import androidx.compose.runtime.*
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.HostHomePort
import java.time.LocalDate
import java.time.ZoneId
import kotlinx.coroutines.*

/** Scoped by the shell to a single authenticated owner/profile. All state publication is on Main. */
internal class HomeViewModel(
    private var gateway: GatewayRuntimeClient,
    private val homePort: HostHomePort,
    private val scope: CoroutineScope,
) {
    private val cache = mutableMapOf<Triple<HomePeriod, LocalDate, ZoneId>, HomeStats>()
    private var zone = ZoneId.systemDefault()
    private var statisticsJob: Job? = null
    private var refreshJob: Job? = null
    private var resumeJob: Job? = null
    private var snapshotRead = false
    var mode by mutableStateOf(ChartMode.Heatmap)
    var period by mutableStateOf(HomePeriod.Week)
        private set
    var overview by mutableStateOf<Overview?>(null)
        private set
    var stats by mutableStateOf<HomeStats?>(null)
        private set
    var teacher by mutableStateOf("老师")
        private set
    var suggestion by mutableStateOf("聊聊你的学习")
        private set
    var overviewError by mutableStateOf(false)
        private set
    var recordError by mutableStateOf(false)
        private set
    var resumeError by mutableStateOf(false)
        private set

    private var connected = false

    init {
        val deviceZone = ZoneId.systemDefault()
        val initial = try {
            homePort.peekHomeSnapshotJson()?.let { HomeSnapshotParser.snapshot(it, deviceZone) }
        } catch (_: Exception) { null }
        if (initial != null) {
            snapshotRead = true
            zone = initial.zone
            overview = initial.overview
            cache[Triple(HomePeriod.Week, LocalDate.now(zone), zone)] = initial.stats
            if (period == HomePeriod.Week) stats = initial.stats
            initial.teacher?.let { teacher = it }
            initial.suggestion?.let { suggestion = it }
        }
    }

    fun connect(client: GatewayRuntimeClient, ready: Boolean) {
        gateway = client
        connected = ready
        if (!ready) statisticsJob?.cancel()
        refresh()
    }

    fun refresh() {
        refreshJob?.cancel()
        refreshJob = scope.launch {
            val deviceZone = ZoneId.systemDefault()
            if (!snapshotRead) {
                val snapshot = readSafely {
                    withContext(Dispatchers.IO) { homePort.readHomeSnapshotJson()?.let { HomeSnapshotParser.snapshot(it, deviceZone) } }
                }
                snapshotRead = true
                if (snapshot != null) {
                    zone = snapshot.zone
                    overview = snapshot.overview
                    cache[Triple(HomePeriod.Week, LocalDate.now(zone), zone)] = snapshot.stats
                    if (period == HomePeriod.Week) stats = snapshot.stats
                    snapshot.teacher?.let { teacher = it }
                    snapshot.suggestion?.let { suggestion = it }
                }
            }
            if (!connected) return@launch
            launch {
                val live = readSafely { HomeSnapshotParser.overview(gateway.exchange("learning/home", "overview",
                    query = mapOf("timezone" to deviceZone.id)).asJsonObject) }
                overviewError = live == null
                if (live != null) overview = live
            }
            launch {
                val prefs = readSafely { gateway.exchange("preferences").asJsonObject }
                prefs?.string("teacher_display_name")?.let { teacher = it }
                val preferred = prefs?.string("statistics_timezone")?.let { readSafely { ZoneId.of(it) } } ?: if (prefs == null) zone else deviceZone
                zone = preferred
                loadStatistics()
            }
            launch {
                val coach = readSafely { gateway.exchange("learning", "coach", query = mapOf("scope" to "global")).asJsonObject }
                if (coach != null) suggestion = coach.getAsJsonArray("candidates")?.firstOrNull()?.asJsonObject?.string("title") ?: "聊聊你的学习"
            }
        }
    }

    fun select(next: HomePeriod) {
        if (next == period) return
        period = next
        loadStatistics()
    }

    private fun loadStatistics() {
        statisticsJob?.cancel()
        val key = Triple(period, LocalDate.now(zone), zone)
        stats = cache[key] ?: stats?.takeIf { it.period == period }
        recordError = false
        if (!connected) return
        statisticsJob = scope.launch {
            val live = readSafely {
                withContext(Dispatchers.Default) {
                    HomeSnapshotParser.statistics(gateway.exchange("learning/home", "statistics", query = mapOf(
                        "kind" to key.first.wire, "anchor" to key.second.toString(), "timezone" to key.third.id)).asJsonObject)
                }
            }
            if (live == null || live.period != key.first) recordError = true
            else {
                cache.keys.removeAll { it.first == key.first && it != key }
                cache[key] = live
                stats = live
            }
        }
    }

    fun resume(open: (RoomLink?) -> Unit) {
        val current = overview ?: return
        if (!current.resolved || resumeJob?.isActive == true) return
        resumeError = false
        val id = current.room?.id ?: return open(null)
        resumeJob = scope.launch {
            val room = readSafely { HomeSnapshotParser.room(gateway.exchange("learning/home", "resume", id).asJsonObject) }
            if (room != null) open(room) else resumeError = true
        }
    }
}

private suspend inline fun <T> readSafely(read: () -> T): T? =
    try { read() } catch (cancelled: CancellationException) { throw cancelled } catch (_: Exception) { null }

