package com.nautilus.compose.room

import org.junit.Assert.assertEquals
import org.junit.Test

class ComposerMaterialsBadgeTest {
    @Test fun countReflectsAvailableAndSelectedVersions() {
        assertEquals("0 份", materialsBadgeText(0, 0))
        assertEquals("共 2 份", materialsBadgeText(0, 2))
        assertEquals("已选 1/2 份", materialsBadgeText(1, 2))
        assertEquals("已选 2 份", materialsBadgeText(2, 2))
    }

    @Test fun selectionRemainsVisibleWhileVersionsLoad() {
        assertEquals("0 份", materialsBadgeText(0, null))
        assertEquals("已选 1 份", materialsBadgeText(1, null))
    }
}
