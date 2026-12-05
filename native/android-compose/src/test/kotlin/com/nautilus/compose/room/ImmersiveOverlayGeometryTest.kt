package com.nautilus.compose.room

import org.junit.Assert.assertEquals
import org.junit.Test
import androidx.compose.ui.graphics.GraphicsLayerScope
import java.time.ZonedDateTime

class ImmersiveOverlayGeometryTest {
    @Test fun inViewAnswerKeepsItsOrigin() {
        assertEquals(170f, immersiveOverlayTopPx(170f, 120f, 12f, 640f), 0f)
    }

    @Test fun partiallyVisibleAnswerClampsAtTopMargin() {
        assertEquals(12f, immersiveOverlayTopPx(-180f, 160f, 12f, 640f), 0f)
    }

    @Test fun openingThinkingShiftsCardAndDockAboveBottomMargin() {
        assertEquals(430f, immersiveOverlayTopPx(430f, 180f, 12f, 640f), 0f)
        assertEquals(240f, immersiveOverlayTopPx(430f, 400f, 12f, 640f), 0f)
    }

    @Test fun fractionalPixelMarginsArePreserved() {
        assertEquals(206.25f, immersiveOverlayTopPx(340.75f, 394.125f, 12.5f, 600.375f), 0f)
    }

    @Test fun fullBandAndOversizeUseTopMargin() {
        assertEquals(12f, immersiveOverlayTopPx(350f, 628f, 12f, 640f), 0f)
        assertEquals(12f, immersiveOverlayTopPx(350f, 650f, 12f, 640f), 0f)
    }

    @Test fun settleKeepsTextOpaqueThroughEveryProgressValueAndReturnsToOrigin() {
        val layer = GraphicsLayerScope()
        for (frame in 100 downTo 0) {
            layer.placeLiftedMessage(480f, 270f, frame / 100f)
            assertEquals(1f, layer.alpha, 0f)
            assertEquals(1f, layer.scaleX, 0f)
            assertEquals(1f, layer.scaleY, 0f)
        }
        assertEquals(480f, layer.translationY, 0f)
        assertEquals(1f, layer.scaleX, 0f)
        assertEquals(1f, layer.scaleY, 0f)
    }

    @Test fun editingRowClearsImeAndOnlyScrollsWhenObstructed() {
        assertEquals(0f, editScrollOverflow(600f, 1000f, 200, 32f), 0f)
        assertEquals(32f, editScrollOverflow(800f, 1000f, 200, 32f), 0f)
        assertEquals(382f, editScrollOverflow(950f, 1000f, 400, 32f), 0f)
    }

    @Test fun immersiveBrandFollowsWholeRunIncludingTerminalFailures() {
        for (mode in listOf(true, false)) {
            assertEquals(mode, showImmersiveBrand(mode, "streaming"))
            for (terminal in listOf("complete", "failed", "canceled", "interrupted"))
                assertEquals(false, showImmersiveBrand(mode, terminal))
        }
    }

    @Test fun timestampsUseLocalDateAnd24HourSeconds() {
        val now = ZonedDateTime.parse("2026-12-05T22:00:00+08:00")
        assertEquals("今天 19:04:05", formatUserMessageTimestamp("2026-12-05T11:04:05Z", now))
        assertEquals("2026年12月4日 23:59:59", formatUserMessageTimestamp("2026-12-04T15:59:59Z", now))
    }
}
