package com.nautilus.compose.room

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.settings.contextDefaults
import com.nautilus.compose.settings.defaultChoices
import com.nautilus.compose.settings.mergeDefaultPreferences
import org.junit.Assert.*
import org.junit.Test

class ContextCompactionTest {
    @Test fun pillAndSheetFormatTheSameCountAtDifferentPrecisions() {
        assertEquals("568k", contextTokens(568400))
        assertEquals("568.4k", contextTokens(568400, precise = true))
        assertEquals("1M", contextTokens(1000000))
        assertEquals("1.0k", contextTokens(1000))
        assertEquals("999", contextTokens(999))
    }

    @Test fun limitsAcceptNumbersAndSuffixesWithoutSilentlyTruncatingInvalidInput() {
        for (s in listOf("560000", "560,000", " 560K ", "0.56M")) assertEquals(560000, parseContextLimit(s))
        for (s in listOf("9000", "560kfoo", "6,02k", "-4m", "3e6", "2147483648", "")) assertNull(parseContextLimit(s))
        assertEquals(10000, parseContextLimit("10k"))
        assertEquals(Int.MAX_VALUE, parseContextLimit(Int.MAX_VALUE.toString()))
        val fixed = contextLimitBody("custom", "560k")
        assertEquals("fixed", fixed["mode"].asString)
        assertTrue(fixed["tokens"].asJsonPrimitive.isNumber)
        assertEquals(560000, fixed["tokens"].asInt)
        for (choice in listOf("inherit", "off")) {
            assertEquals(choice, contextLimitBody(choice)["mode"].asString)
            assertFalse(contextLimitBody(choice).has("tokens"))
        }
    }

    @Test fun ringToneUsesBothWindowsAndDividerIsScopedToItsAnchor() {
        assertEquals("calm", contextTone(null, null))
        assertEquals("calm", contextTone(.64, .71))
        assertEquals("warn", contextTone(.65, null))
        assertEquals("warn", contextTone(null, .72))
        assertEquals("high", contextTone(.85, .74))
        assertEquals("high", contextTone(.5, .95))
        assertTrue(showContextDivider(false, "anchor", "anchor"))
        assertFalse(showContextDivider(true, "anchor", "anchor"))
        assertFalse(showContextDivider(false, "other", "anchor"))
        assertFalse(showContextDivider(false, "anchor", null))
    }

    @Test fun contextResponseKeepsTheConfiguredLimitSeparateFromItsGuardAndGlobalDefault() {
        val payload = JsonParser.parseString("""
            {"model":{"model_id":"large","display_name":"Large"},"context_window":200000,"can_compact":true,
             "policy":{"source":"model","mode":"fixed","ratio":0.8,"configured_limit_tokens":560000,
              "effective_limit_tokens":170000,"global_limit_tokens":160000,"clamped":true,"keep_recent_turns":2},
             "usage":{"total_tokens":124000,"system_and_materials_tokens":10000,"summary_tokens":0,"history_tokens":114000,
              "calibrated":true,"ratio_window":0.62,"ratio_trigger":0.73,"tone":"warn"},
             "active_checkpoint":{"id":"checkpoint","anchor_message_id":"m2","summary":"existing summary","covered_message_count":2}}
        """).asJsonObject
        val data = parseContext(payload)
        assertEquals("560000", data.limitChoice)
        assertEquals(170000, data.effectiveLimit)
        assertEquals(160000, data.globalLimit)
        assertEquals("m2", data.checkpoint?.anchor)
        assertTrue(data.canCompact && data.calibrated && data.clamped)
        payload["policy"].asJsonObject.addProperty("source", "global")
        assertEquals("inherit", parseContext(payload).limitChoice)
    }

    @Test fun globalSummaryModelAndTailRoundTripWithoutOverwritingUnrelatedPreferences() {
        val prefs = JsonParser.parseString("""
            {"teaching_mode":"direct","context_compaction":{"mode":"ratio","ratio":0.8,"fixed_tokens":null,
             "keep_recent_turns":2,"summary_model":null}}
        """).asJsonObject
        val before = defaultChoices(prefs, JsonObject(), JsonObject())
        val draft = before.copy(context = before.context.copy(mode = "fixed", fixed = "0.56M", keep = 1,
            summaryProvider = "p", summaryModel = "m"))
        val merged = mergeDefaultPreferences(prefs, before, draft, emptyList())
        val rule = merged["context_compaction"].asJsonObject
        assertEquals("direct", merged["teaching_mode"].asString)
        assertEquals("fixed", rule["mode"].asString)
        assertEquals(560000, rule["fixed_tokens"].asInt)
        assertEquals(1, rule["keep_recent_turns"].asInt)
        assertEquals("p", rule["summary_model"].asJsonObject["provider_profile_id"].asString)
        assertEquals("m", contextDefaults(merged).summaryModel)
        val inherited = contextDefaults(merged).copy(summaryProvider = null, summaryModel = null)
        assertTrue(inherited.json()["summary_model"].isJsonNull)
    }
}
