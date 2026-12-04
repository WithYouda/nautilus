package com.nautilus.compose.room

import org.junit.Assert.assertEquals
import org.junit.Test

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
}
