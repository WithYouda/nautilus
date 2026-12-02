package com.nautilus.compose.hub

import androidx.compose.runtime.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

internal fun ordered(rows: List<HubRow>, sort: String): List<HubRow> {
    val rank = compareBy<HubRow> { it.rank ?: Int.MAX_VALUE }
    val order = when (sort) {
        "manual" -> rank.thenByDescending { it.lastAt }
        "first" -> compareBy { it.createdAt }
        "newest" -> compareByDescending { it.createdAt }
        "oldest" -> compareBy { it.lastAt }
        else -> compareByDescending { it.lastAt }
    }
    return rows.sortedWith(compareByDescending<HubRow> { it.pinned }.then(order).then(rank).thenBy { it.id })
}

internal fun HubList.visible(collection: String, query: String, today: LocalDate = LocalDate.now(),
                             zone: ZoneId = ZoneId.systemDefault()): List<HubRow> {
    val f = filters ?: HubFilters()
    val categories = f.categories.intersect(categories.map { it.id }.toSet())
    val since = today.minusDays((f.days - 1).coerceAtLeast(0).toLong()).atStartOfDay(zone).toInstant()
    return ordered(items.filter { row ->
        row.collection == collection && row.title.contains(query.trim(), ignoreCase = true) &&
            (collection != "inbox" || ((categories.isEmpty() || row.categoryId in categories) &&
                (f.types.isEmpty() || row.kind in f.types) && (f.days == 0 || Instant.parse(row.lastAt) >= since)))
    }, f.sort)
}

internal fun HubRow.afterMove(action: String) = when (action) {
    "archive" -> copy(collection = "archive", status = "archived")
    "unarchive" -> copy(collection = "inbox", status = "active")
    "trash" -> copy(collection = "trash")
    "restore" -> copy(collection = if (status == "archived") "archive" else "inbox")
    else -> error("Unknown collection action")
}

internal class ConversationHubViewModel(val api: ConversationHubApi, private val scope: CoroutineScope) {
    var data by mutableStateOf<HubList?>(null)
        private set
    var busy by mutableStateOf(false)
        private set
    var notice by mutableStateOf("")
    var undo by mutableStateOf<HubRow?>(null)
    var exiting by mutableStateOf<HubRow?>(null)
        private set
    private var afterExit: (() -> Unit)? = null

    fun run(action: suspend () -> Unit): Job? {
        if (busy || exiting != null) return null
        busy = true
        notice = ""
        return scope.launch {
            try { action() }
            catch (cancel: CancellationException) { throw cancel }
            catch (_: Exception) { notice = "操作未完成，请刷新列表后重试。" }
            finally { busy = false }
        }
    }
    suspend fun refresh() { data = api.list() }
    fun mutate(action: suspend () -> Unit) = run { action(); refresh() }

    fun move(row: HubRow, action: String) = run {
        api.move(row, action)
        val update = {
            data = data?.copy(items = data!!.items.map { if (it.key == row.key) row.afterMove(action) else it })
            undo = if (action == "trash") row else null
        }
        if (action == "trash") { afterExit = update; exiting = row } else update()
    }
    fun purge(row: HubRow) = run {
        val result = api.purge(row)
        afterExit = {
            data = data?.copy(items = data!!.items.filterNot { it.key == row.key })
            if (undo?.key == row.key) undo = null
            if (result == "pending") notice = "已在本机删除，其他设备将在连接后清除。"
        }
        exiting = row
    }
    fun finishExit() {
        afterExit?.invoke()
        afterExit = null
        exiting = null
    }
}
