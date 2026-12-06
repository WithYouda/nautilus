package com.nautilus.compose.room

import com.google.gson.JsonParser
import org.junit.Assert.*
import org.junit.Test

class ModelReasoningDockTest {
    private fun json(value: String) = JsonParser.parseString(value).asJsonObject

    @Test fun showsOnlyTheLevelsSupportedByThisProviderAndSelectsTheEffectiveValue() {
        val effective = json("""{"provider_model_id":"m","reasoning":{"mode":"effort","effort":"high"},
            "reasoning_capability":{"state":"available","efforts":["low","high","max"],"supports_off":true}}""")
        val stops = modelReasoningStops(effective)
        assertEquals(listOf("off", "default", "low", "high", "max"), stops.map { it.stringOrNull("effort") ?: it.stringOrNull("mode") })
        assertEquals(3, modelReasoningIndex(stops, effective.obj("reasoning")))
        assertEquals(-1, modelReasoningIndex(stops, fields("mode" to "effort", "effort" to "medium")))
        effective.obj("reasoning_capability")!!.addProperty("state", "unsupported")
        assertTrue(modelReasoningStops(effective).isEmpty())
    }

    @Test fun keepsToggleAndCustomBudgetChoicesWithoutInventingEffortLevels() {
        val effective = json("""{"reasoning":{"mode":"budget","budget_tokens":4096,"effort":"low"},
            "reasoning_capability":{"state":"available","efforts":[],"supports_on":true,"budget":{"min":1024,"max":null}}}""")
        val stops = modelReasoningStops(effective)
        assertEquals(listOf("default", "on", "budget"), stops.map { it.stringOrNull("mode") })
        assertEquals(effective.obj("reasoning"), stops.last())
        assertEquals(2, modelReasoningIndex(stops, effective.obj("reasoning")))
    }
}
