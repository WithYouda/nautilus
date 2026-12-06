package com.nautilus.compose.room

import com.google.gson.JsonObject
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.ports.HostSessionSnapshot
import com.nautilus.compose.ports.withAppearancePreferences
import org.json.JSONObject
import com.nautilus.compose.ports.withReadingPreferences
import org.junit.Assert.*
import org.junit.Test

class StudyRoomReadingAndScrollTest {
    @Test fun openTargetsEndBoundaryUnlessUserOrNavigationOwnsScroll() {
        assertEquals(4,roomOpeningIndex(4,0,-1,false))
        assertEquals(2,roomOpeningIndex(4,0,2,false))
        assertNull(roomOpeningIndex(4,1,-1,false))
        assertNull(roomOpeningIndex(4,0,-1,true))
        assertNull(roomOpeningIndex(0,0,-1,false))
    }

    @Test fun userDockSharesTheBubbleEndEdgeAtDifferentWidths() {
        for (width in listOf(280,390)) {
            val inset = userBubbleEndInset.value.toInt()
            for (dock in listOf(124,186)) {
                val x = userDockEdge.align(dock + inset,width,androidx.compose.ui.unit.LayoutDirection.Ltr)
                assertEquals(width - 5, x + dock)
            }
        }
    }

    @Test fun onlyDeliberateUserScrollTogglesTheHeader() {
        val header = StudyHeaderScrollTracker(18f)
        header.scroll(-30f, false, false)
        header.scroll(-17f, true, false)
        header.scroll(-.4f, true, false)
        assertFalse(header.hidden)
        header.scroll(-1f, true, false)
        assertTrue(header.hidden)
        header.scroll(16f, true, false)
        header.scroll(-2f, true, false)
        header.scroll(16f, true, false)
        assertTrue(header.hidden)
        header.scroll(2f, true, false)
        assertFalse(header.hidden)
        header.scroll(-18f, true, false)
        header.scroll(0f, true, true)
        assertFalse(header.hidden)
    }

    @Test fun lastUserStartsTheGroupOnlyAfterPinning() {
        fun message(id: String, role: String) = RoomMessage(id, role, "", "", "complete", JsonObject())
        val history = listOf(message("1", "user"), message("2", "assistant"), message("3", "user"))
        assertEquals(-1, pinnedUserIndex(history, 0))
        assertEquals(2, pinnedUserIndex(history, 1))
        assertEquals(2, pinnedUserIndex(history + message("4", "assistant"), 1))
        assertEquals(-1, pinnedUserIndex(emptyList(), 1))
    }

    @Test fun immersivePreferenceFollowsTheCurrentOwnerAndDefaultsToOff() {
        val original = HostSessionSnapshot("", null, null, 0, false, 0f, 0f)
        assertFalse(original.immersiveMode)
        val enabled = original.withAppearancePreferences(JSONObject("""{"immersiveMode":true,"size":18}"""))
        assertTrue(enabled.immersiveMode)
        assertEquals(18f, enabled.readingFontSizeSp, 0f)
        for (stored in listOf(null, "{}", """{"immersiveMode":false}""", """{"immersiveMode":"invalid"}""")) {
            assertFalse(enabled.withAppearancePreferences(stored?.let(::JSONObject)).immersiveMode)
        }
    }

    @Test fun readingPreferencesResetPerOwnerAndConstrainStoredValues() {
        val defaults = HostSessionSnapshot("", null, null, 0, false, 0f, 0f)
        val values = mapOf("fontId" to "lxgw-wenkai", "size" to "18.5", "track" to ".3", "leading" to "2.1")
        val chosen = defaults.withReadingPreferences(values::get)
        assertEquals(defaults.copy(readingFontId = "lxgw-wenkai", readingFontSizeSp = 18.5f,
            readingTrackSp = .3f, readingLineHeight = 2.1f), chosen)
        assertEquals(defaults, chosen.withReadingPreferences { null })
        assertEquals(defaults, chosen.withReadingPreferences { "NaN" })
        assertEquals(22f, chosen.withReadingPreferences { "50" }.readingFontSizeSp, 0f)
    }

    @Test fun roomMaterialsAndLightResetBetweenOwnersAndConstrainStoredValues() {
        val defaults = HostSessionSnapshot("", null, null, 0, false, .22f, 9f, 1.5f)
        val saved = JSONObject("""{"roomBgDay":"B2","roomBgNight":"B7","staticLight":"S3","glowSpeed":1.4,"g3Fluid":"tide","glow":"G1"}""")
        val chosen = defaults.withAppearancePreferences(saved)
        assertEquals(defaults.copy(roomBgDay = "B2", roomBgNight = "B7", staticLight = "S3", glowSpeed = 1.4f,
            g3Fluid = "tide", composerGlow = "G1"), chosen)
        assertEquals(defaults, chosen.withAppearancePreferences(null))
        assertEquals(defaults, chosen.withAppearancePreferences(JSONObject("""{"roomBgDay":"B8","roomBgNight":"B3","staticLight":"unknown","glowSpeed":"NaN","g3Fluid":"unknown"}""")))
        assertEquals(.3f, chosen.withAppearancePreferences(JSONObject("""{"glowSpeed":0}""")).glowSpeed, 0f)
        assertEquals(2.5f, chosen.withAppearancePreferences(JSONObject("""{"glowSpeed":7}""")).glowSpeed, 0f)
    }
}
