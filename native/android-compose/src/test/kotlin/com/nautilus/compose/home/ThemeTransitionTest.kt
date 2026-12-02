package com.nautilus.compose.home

import org.junit.Assert.*
import org.junit.Test

class ThemeTransitionTest {
    @Test fun mapsPreferencesAndUsesExistingLiquidDefault() {
        assertEquals(listOf("t1","t2","t4","t5"), ThemeTransitionMode.entries.map { it.wire })
        ThemeTransitionMode.entries.forEach { assertEquals(it,ThemeTransitionMode.fromPreference(it.wire)) }
        assertEquals(ThemeTransitionMode.T5,ThemeTransitionMode.fromPreference(null))
        assertEquals(ThemeTransitionMode.T5,ThemeTransitionMode.fromPreference("t3"))
    }
    @Test fun prismStartsAtTapAndSweepsFarthestCorner() {
        val radii = (0..100).map { TransitionGeometry.radius(it/100f,300f,400f) }
        assertEquals(0f,radii.first(),0f)
        assertEquals(500f,radii.last(),0f)
        assertTrue(radii.zipWithNext().all { it.first <= it.second })
    }
    @Test fun bladesStaggerAcrossAllSixteenPositions() {
        val phases = (0 until TransitionGeometry.blades).map { TransitionGeometry.bladePhase(.5f,it) }
        assertEquals(16,phases.size)
        assertEquals(1f,phases.first(),0f)
        assertEquals(0f,phases.last(),0f)
        assertTrue(phases.zipWithNext().all { it.first >= it.second })
        assertEquals(1f,TransitionGeometry.bladePhase(1f,15),0f)
    }
    @Test fun gatesWaitAtSeamAndThenClearViewport() {
        assertEquals(0f,TransitionGeometry.gateShift(.18f,432f,14f),0f)
        assertEquals(14f,TransitionGeometry.gateShift(.32f,432f,14f),.01f)
        assertEquals(432f,TransitionGeometry.gateShift(1f,432f,14f),.01f)
    }
    @Test fun liquidPoolRisesOnlyAfterStreamHitsBottom() {
        val levels = (0..100).map { TransitionGeometry.poolBase(it/100f,915f,1f) }
        assertTrue(levels.take(26).all { it == 929f })
        assertTrue(levels.zipWithNext().all { it.first >= it.second })
        assertTrue(levels.last() < 0)
    }
}
