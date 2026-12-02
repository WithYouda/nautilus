package com.nautilus.compose.hub

import java.time.LocalDate
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Test

class ConversationHubTest {
    private val row = HubRow("1", "conversation", "Learn Chinese", "independent", "inbox", "active",
        "2026-01-01T01:00:00Z", "2026-01-03T16:00:00Z", "a", false, null)

    @Test fun filterUsesLocalMidnightAndOnlyAppliesPreferencesInInbox() {
        val data = HubList(listOf(row, row.copy(id = "2", lastAt = "2026-01-03T15:59:59Z"),
            row.copy(id = "3", categoryId = "b"), row.copy(id = "4", kind = "task"),
            row.copy(id = "5", collection = "archive", categoryId = null),
            row.copy(id = "6", title = "Other")), listOf(HubCategory("a", "语言")),
            HubFilters(listOf("a"), listOf("independent"), 1))
        fun ids(collection: String) = data.visible(collection, " LEARN ", LocalDate.of(2026, 1, 4),
            ZoneId.of("Asia/Shanghai")).map { it.id }
        assertEquals(listOf("1"), ids("inbox"))
        assertEquals(listOf("5"), ids("archive"))
    }
    @Test fun archiveTrashRestoreRetainsPriorCollectionForBothStores() {
        for (source in listOf("conversation", "discussion")) {
            val inbox = row.copy(source = source)
            val archived = inbox.afterMove("archive")
            val trash = archived.afterMove("trash")
            assertEquals("trash", trash.collection)
            assertEquals("archive", trash.afterMove("restore").collection)
            assertEquals(inbox, trash.afterMove("restore").afterMove("unarchive"))
            assertEquals(inbox, inbox.afterMove("trash").afterMove("restore"))
        }
    }
    @Test fun manualOrderKeepsPinsFirstAndUnrankedLast() {
        val items = listOf(row, row.copy(id = "2", rank = 2), row.copy(id = "3", pinned = true))
        assertEquals(listOf("3", "2", "1"), ordered(items, "manual").map { it.id })
    }
    @Test fun dissolveSpeedScalesTheWholeExitAndReducedMotionSkipsIt() {
        assertEquals(2100, dissolveDuration(1f, false))
        assertEquals(1050, dissolveDuration(2f, false))
        assertEquals(4200, dissolveDuration(.5f, false))
        assertEquals(0, dissolveDuration(.5f, true))
    }
}
