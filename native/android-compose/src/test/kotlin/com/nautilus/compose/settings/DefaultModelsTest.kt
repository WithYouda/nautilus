package com.nautilus.compose.settings

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import org.junit.Assert.*
import org.junit.Test

class DefaultModelsTest {
    private fun obj(text: String) = JsonParser.parseString(text).asJsonObject

    @Test fun routingOptionsAndImageInputsUseProviderModelRecordIds() {
        val provider = obj("""{"id":"p","display_name":"我的模型","api_protocol":"anthropic","enabled":true,"has_api_key":true,
            "models":[{"id":"record-1","model_id":"pic","enabled":true,"capabilities":{"supports_image_input":true}},
            {"id":"record-2","model_id":"old","enabled":true,"discovery_status":"unavailable","capabilities":{"supports_image_input":true}}]}""")
        val options = obj("""{"pic":{"route":{"protocol":"openai_compatible"},"outputs":["image"]}}""")
        val models = parseToolModels(provider, options)
        assertTrue(models[0].image)
        assertTrue(modelOptions("image", "", models).single { it.id == "record-1" }.enabled)
        assertFalse(modelOptions("image", "", models).single { it.id == "record-2" }.enabled)
        assertEquals(listOf("", "record-1", "missing"), modelOptions("ocr", "missing", models).map { it.id })
        assertEquals(obj("""{"provider_profile_id":"p","provider_model_id":"record-1"}"""), mediaSelection(models, "record-1"))
        assertEquals(obj("""{"provider_profile_id":null,"provider_model_id":null}"""), mediaSelection(models, ""))
        val choices = defaultChoices(obj("""{"suggestion_model":{"provider_model_id":"record-1"}}"""), mediaSelection(models, "record-1"), JsonObject())
        assertEquals("record-1", choices.models["suggestion_model"])
        assertEquals("record-1", choices.models["image"])
        assertEquals("", choices.models["ocr"])
    }

    @Test fun resettingOnePromptPreservesConcurrentChangesAndUnrelatedSettings() {
        val baseline = obj("""{"default_prompts":{"chat":"默认回复","ocr":"识别"},"prompts":{"chat":"自定义","title":null},
            "title_model":{"provider_profile_id":"p","provider_model_id":"t"},"search":{"mode":"off"},"conflict_policy":"ask"}""")
        val before = defaultChoices(baseline, JsonObject(), JsonObject())
        assertEquals("自定义", before.prompt("chat"))
        assertEquals("识别", before.prompt("ocr"))
        val after = before.editPrompt("chat", "默认回复").editPrompt("ocr", "  ").copy(models = before.models + ("title_model" to ""))
        assertNull(after.prompts["chat"])
        assertNull(after.prompts["ocr"])
        val latest = baseline.deepCopy().apply {
            getAsJsonObject("prompts").addProperty("title", "并发修改")
            addProperty("show_answer_metrics", true)
        }
        val body = mergeDefaultPreferences(latest, before, after, emptyList())
        assertEquals("并发修改", body.getAsJsonObject("prompts")["title"].asString)
        assertTrue(body.getAsJsonObject("prompts")["chat"].isJsonNull)
        assertTrue(body["title_model"].isJsonNull)
        assertTrue(body["show_answer_metrics"].asBoolean)
        assertFalse(body.has("default_prompts"))
        assertTrue(latest.has("default_prompts"))
    }
}
