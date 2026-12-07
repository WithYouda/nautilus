package com.nautilus.compose.room

import org.junit.Assert.*
import org.junit.Test

class StudyBrandTest {
    @Test fun recognizesOpenAiAliasesAndUsesManufacturerHintsForUnnamedModels() {
        for (id in listOf("chat-latest", "chatgpt-4o-latest", "codex-mini", "openai/o3", "proxy:o4-mini")) {
            assertEquals(id, "openai", resolveModelBrand(id))
            assertEquals(id, "openai", resolveModelBrand(id, providerName = "Gemini"))
        }
        assertEquals("openai", resolveModelBrand("alias", displayName = "Chat-Latest"))
        assertEquals("openai", resolveModelBrand("alias", providerName = "OpenAI"))
        assertEquals("openai", resolveModelBrand("alias", baseUrl = "https://api.openai.com/v1"))
        assertEquals("openai", resolveModelBrand("alias", apiProtocol = "openai_responses"))
    }

    @Test fun relayCannotOverrideAnExplicitBrandOrImplyOneFromCompatibility() {
        for ((id, brand) in mapOf("claude-sonnet-4-6" to "claude", "deepseek-reasoner" to "deepseek",
            "gemini-2.5-pro" to "gemini", "月之暗面" to "kimi", "千问" to "qwen", "智谱" to "zhipu",
            "豆包" to "doubao", "minimax" to "minimax", "grok" to "grok")) {
            assertEquals(id, brand, resolveModelBrand(id, providerName = "OpenAI", apiProtocol = "openai_compatible"))
            assertEquals(id, brand, resolveModelBrand("alias", displayName = id, apiProtocol = "openai_responses"))
        }
        assertNull(resolveModelBrand("alias", providerName = "中转站", apiProtocol = "openai_compatible"))
        assertNull(resolveModelBrand("alias", baseUrl = "https://api.openai.com.example.test/api.openai.com"))
    }
}
