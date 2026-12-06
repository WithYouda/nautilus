package com.nautilus.compose.room

import com.nautilus.compose.hub.HubRow
import org.junit.Assert.*
import org.junit.Test

class RoomNavigationTest {
    private fun row(id: String, collection: String, last: String) =
        HubRow(id, "conversation", id, "ordinary", collection, "active", last, last, null, false, null)

    @Test fun recentConversationsIncludeCurrentArchiveAndRespectCollection() {
        val rows = listOf(row("old", "inbox", "01"), row("archived", "archive", "02"),
            row("otherArchive", "archive", "03"), row("new", "inbox", "04"), row("removed", "trash", "05"))
        assertEquals(listOf("archived","new","old"), sidebarRows(rows, "archived").map { it.id })
        assertEquals(listOf("old","new"), sidebarRows(rows, "old").map { it.id })
        assertEquals(listOf("new","old"), sidebarRows(rows, null).map { it.id })
    }

    @Test fun activeTimerFollowsHeaderAcrossBothScrollDirections() {
        val header = StudyHeaderScrollTracker(18f)
        assertFalse(showRoomTimer(null, header.hidden))
        assertTrue(showRoomTimer("running", header.hidden))
        header.scroll(-20f, true, false)
        assertFalse(showRoomTimer("running", header.hidden))
        assertFalse(showRoomTimer("paused", header.hidden))
        header.scroll(20f, true, false)
        assertTrue(showRoomTimer("paused", header.hidden))
        assertFalse(showRoomTimer("finished", header.hidden))
    }
}
