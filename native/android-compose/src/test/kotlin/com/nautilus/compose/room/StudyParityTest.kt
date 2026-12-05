package com.nautilus.compose.room

import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.VectorPath
import com.google.gson.JsonParser
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.media.ArtifactWebViewPool
import com.nautilus.compose.ports.HostSessionSnapshot
import org.junit.Assert.*
import org.junit.Test

class StudyParityTest {
    @org.junit.Test fun cachedBalanceUsesProviderCurrencyAndOmitsMissingValues() {
        fun value(amount: String, currency: String) = balanceText(com.google.gson.JsonObject().apply {
            addProperty("amount", amount); addProperty("currency", currency)
        })
        org.junit.Assert.assertNull(balanceText(com.google.gson.JsonNull.INSTANCE))
        org.junit.Assert.assertNull(value("", "USD"))
        org.junit.Assert.assertEquals("¥0.00", value("0.00", "CNY"))
        org.junit.Assert.assertEquals("$2.30", value("2.30", "USD"))
        org.junit.Assert.assertEquals("8 EUR", value("8", "EUR"))
        org.junit.Assert.assertEquals("8", value("8", ""))
    }

    @Test fun pickerSearchRetainsProviderGroupsAndMatchesConfiguredNames() {
        fun row(provider: String, name: String, upstream: String) = ModelRow(
            fields("id" to provider, "display_name" to provider),
            fields("id" to upstream, "model_id" to upstream), fields("name" to name), null)
        val a = row("常用", "日常学习", "deepseek-chat")
        val b = row("备用", "图像", "vision")
        val rows = listOf(a, b)
        assertEquals(listOf("常用", "备用"), modelPickerGroups(rows, "").keys.toList())
        for (query in listOf("常用", "学习", "DEEPSEEK"))
            assertEquals(mapOf("常用" to listOf(a)), modelPickerGroups(rows, query))
    }

    @Test fun externalSearchParametersPreserveSchemaTypesAndClearToDefault() {
        val age = JsonParser.parseString("""{"type":"integer","minimum":-1,"maximum":720}""").asJsonObject
        assertTrue(parseSearchParameter(age, "720")!!.asJsonPrimitive.isNumber)
        assertNull(parseSearchParameter(age, "721"))
        assertNull(parseSearchParameter(age, "1.5"))
        assertTrue(parseSearchParameter(age, "")!!.isJsonNull)
        val sources = JsonParser.parseString("""{"type":"array","items":{"type":"string","enum":["web","news"]}}""").asJsonObject
        assertEquals(listOf("web", "news"), parseSearchParameter(sources, " web,\nnews ")!!.asJsonArray.map { it.asString })
        assertNull(parseSearchParameter(sources, "unsupported"))
    }

    @Test fun reasoningSheetSavesRepeatedAdjustmentsInOrder() = kotlinx.coroutines.test.runTest {
        val writes = RoomSettingWrites()
        val firstSave = kotlinx.coroutines.CompletableDeferred<Unit>()
        val applied = mutableListOf<String>()
        writes.enqueue(this) { firstSave.await(); applied += "low" }
        writes.enqueue(this) { applied += "high" }
        writes.enqueue(this) { applied += "medium" }
        assertTrue(writes.saving)
        assertTrue(applied.isEmpty())
        firstSave.complete(Unit)
        testScheduler.advanceUntilIdle()
        assertFalse(writes.saving)
        assertEquals(listOf("low", "high", "medium"), applied)
    }

    @Test fun hostedImagePromptWaitsOnlyWhileRunningWithoutPromptText() {
        assertTrue(waitingForImagePrompt("generate_image", "running", null, null))
        assertFalse(waitingForImagePrompt("generate_image", "running", null, "返回的提示词"))
        assertFalse(waitingForImagePrompt("generate_image", "running", "原始提示词", null))
        assertFalse(waitingForImagePrompt("generate_image", "failed", null, null))
        assertFalse(waitingForImagePrompt("search_web", "running", null, null))
    }

    @Test fun parsesInlineMathAndAllMatrixDelimiters() {
        fun row(text: String) = MathExpr.Row(listOf(MathExpr.Glyph(text)))
        assertEquals(row("α+1"), parseFormula("""\alpha+1"""))
        assertEquals(MathExpr.Row(listOf(MathExpr.Fraction(row("a"), row("b")))), parseFormula("""\frac{a}{b}"""))
        val script = MathExpr.Script(MathExpr.Glyph("x"), MathExpr.Glyph("2"), MathExpr.Glyph("i"))
        assertEquals(MathExpr.Row(listOf(script)), parseFormula("x_i^2"))

        val rows = listOf(listOf(row("a"), row("b")), listOf(row("c"), row("d")))
        val delimiters = mapOf("matrix" to ("" to ""), "pmatrix" to ("(" to ")"),
            "bmatrix" to ("[" to "]"), "vmatrix" to ("|" to "|"))
        for ((name, pair) in delimiters) {
            val formula = parseFormula("""A=\begin{$name}a&b\\c&d\end{$name}+B""")
            assertEquals(name, MathExpr.Row(listOf(row("A="), MathExpr.Matrix(rows, pair), row("+B"))), formula)
        }
    }

    @Test fun matrixPatternEscapesBothPairsOfLiteralBracesForAndroidIcu() {
        // The desktop JVM accepts bare closing braces, so matching alone misses this crash.
        val field = Class.forName("com.nautilus.compose.room.StudyFormulaKt").getDeclaredField("matrixPattern")
        field.isAccessible = true
        val pattern = (field.get(null) as Regex).pattern
        val braces = pattern.filterIndexed { index, char ->
            char in "{}" && pattern.getOrNull(index - 1) == '\\'
        }
        assertEquals("{}{}", braces)
        assertEquals(braces, pattern.filter { it in "{}" })
    }

    @Test fun everyToolbarGlyphHasDrawableGeometry() {
        val icons = StudyIcons::class.java.methods.filter { it.returnType == ImageVector::class.java }
        assertEquals(67,icons.size)
        for (getter in icons) {
            val vector = getter.invoke(StudyIcons) as ImageVector
            assertEquals(24f,vector.viewportWidth,0f)
            assertEquals(24f,vector.viewportHeight,0f)
            assertTrue(vector.root.size > 0)
            for (i in 0 until vector.root.size) {
                val path = vector.root[i] as VectorPath
                assertTrue(vector.name,path.pathData.isNotEmpty())
                assertEquals(2f,path.strokeLineWidth,0f)
            }
        }
        // Relative moves in independent SVG elements must begin at their own origin.
        assertEquals(4, StudyIcons.Maximize2.root.size)
    }

    @Test fun dialAndRouteMatchTheApprovedEndpoints() {
        val efforts = listOf("minimal","low","medium","high","xhigh","max")
        assertEquals(listOf(-80f,-80f,-40f,0f,40f,80f),efforts.map {
            dialAngle(reasoningLevel(fields("mode" to "effort","effort" to it)))
        })
        assertEquals(0,reasoningLevel(fields("mode" to "off")))
        assertEquals(1,reasoningLevel(null))
        assertEquals(.04f,routeFraction(-1f),.00001f)
        assertEquals(.50f,routeFraction(.5f),.00001f)
        assertEquals(.96f,routeFraction(2f),.00001f)
    }

    @Test fun completedAnswersFoldAndFailuresStayVisible() {
        assertTrue(processExpanded(live = true,failed = false))
        assertTrue(processExpanded(live = false,failed = true))
        assertFalse(processExpanded(live = false,failed = false))
        assertEquals(3,firstVisibleStep(5,false))
        assertEquals(0,firstVisibleStep(5,true))
        assertEquals(0,firstVisibleStep(1,false))
    }

    @Test fun toolTimeAdvancesWhileRunningAndKeepsTheRecordedFinish() {
        val part = fields("started_at" to "1970-01-01T00:00:01Z", "duration_ms" to "200")
        assertEquals("0.3 秒", seconds(toolElapsed(part, "running", 1320L, null)!!))
        assertEquals(200L, toolElapsed(part, "running", 900L, null))
        assertEquals("0.2 秒", seconds(toolElapsed(part, "failed", 9000L, null)!!))
        assertEquals(0L, toolElapsed(fields("duration_ms" to "-100"), "succeeded", 9000L, null))
        assertNull(toolElapsed(fields(), "succeeded", 9000L, null))
        assertEquals(560L, toolElapsed(fields(), "running", 1560L, 1000L))
    }

    @Test fun failureBadgesKeepCancellationAndReceiptsAndNeverMarkAnInterruptedToolSuccessful() {
        for (status in listOf("failed", "canceled", "interrupted")) {
            assertEquals(status, toolStatus(fields("status" to status), false))
            assertTrue(failedToolStatus(status))
        }
        assertFalse(failedToolStatus("running"))
        assertFalse(failedToolStatus("succeeded"))
        assertEquals("running", toolStatus(fields("status" to "running"), true))
        assertEquals("interrupted", toolStatus(fields("status" to "running"), false))
        assertEquals("failed", toolStatus(JsonParser.parseString("""{"status":"succeeded","result":{"ok":false}}""").asJsonObject, false))
    }

    @Test fun imagePromptFilteringLeavesOtherArgumentsAndOriginalReceiptIntact() {
        val part = JsonParser.parseString("""{"name":"generate_image","call_args":{"prompt":"原文","revised_prompt":"润色","model":"test","size":"square"}}""").asJsonObject
        val original = part.obj("call_args")!!
        assertEquals(setOf("model","size"), toolParameters(part)!!.keySet())
        assertEquals(setOf("prompt","revised_prompt","model","size"), original.keySet())
        part.addProperty("name","custom_tool")
        assertEquals(original, toolParameters(part))
        assertNull(toolParameters(fields("name" to "generate_image")))
        assertEquals(fields("url" to "https://example.org"), toolParameters(fields("name" to "scrape_web", "url" to "https://example.org")))
    }

    @Test fun generatedPreviewUsesItsOwnReceiptOrAnUnambiguousGeneratedAnswerImage() {
        val part = fields("name" to "generate_image","status" to "succeeded")
        val preview = "/api/materials/conversation/room/versions/version/preview/1"
        val markdown = "![生成图片]($preview)"
        assertEquals(preview, generatedImagePreview(part, markdown, listOf(part)))
        assertNull(generatedImagePreview(part, "![附件]($preview)", listOf(part)))
        assertNull(generatedImagePreview(part, "`$markdown`", listOf(part)))
        assertNull(generatedImagePreview(part, markdown, listOf(part, part.deepCopy())))
        part.add("answer", fields("preview_url" to preview))
        assertEquals(preview, generatedImagePreview(part, "", listOf(part, part.deepCopy())))
        part.addProperty("status", "failed")
        assertNull(generatedImagePreview(part, markdown, listOf(part)))
    }

    @Test fun brandFramesFollowTheirOriginalTimingsAndWrapExactly() {
        data class Loop(val brand: String, val duration: Int, val frames: Int, val firstChange: Long)
        val loops = listOf(
            Loop("claude", 810, 9, 90),
            Loop("deepseek", 14433, 433, 34),
            Loop("gemini", 2200, 66, 34),
            Loop("kimi", 960, 8, 120),
            Loop("nautilus", 1900, 57, 34),
            Loop("openai", 2800, 84, 34)
        )
        for ((brand, duration, frames, firstChange) in loops) {
            fun at(ms: Long) = motionFrameIndex(ms, duration, frames)
            assertEquals(brand, 0, at(firstChange - 1))
            assertEquals(brand, 1, at(firstChange))
            assertEquals(brand, frames - 1, at(duration - 1L))
            assertEquals(brand, 0, at(duration.toLong()))
            assertEquals(brand, 1, at(duration + firstChange))
        }
        assertEquals(0, motionFrameIndex(-1, 960, 8))
        assertEquals(0, motionFrameIndex(120, 0, 8))
        assertEquals(0, motionFrameIndex(120, 960, 0))
        assertEquals(0, motionFrameIndex(120, 960, 1))
    }

    @Test fun processRowsKeepMeaningfulActivityAndActualSearchCallsInOrder() {
        val trace = JsonParser.parseString("""
            {
              "search_trace": {"status": "not_used"},
              "generation_trace": {"parts": [
                {"id":"intro","type":"text","text":"回答"},
                {"id":"model","type":"activity","label":"模型调用"},
                {"id":"waiting","type":"activity","label":"等待模型回复","message":" "},
                {"id":"empty","type":"activity","label":" "},
                {"id":"missing","type":"activity"},
                {"id":"thinking","type":"reasoning","text":"分析"},
                {"id":"failure","type":"activity","label":"模型调用","message":"连接失败"},
                {"id":"permission","type":"tool","name":"native_search"},
                {"id":"custom","type":"activity","label":"重试连接","message":" "},
                {"id":"called","type":"tool","name":"native_search","call_id":"call-1"}
              ]}
            }
        """).asJsonObject
        val message = RoomMessage("reply", "assistant", "回答", "", "succeeded", trace)
        assertEquals(listOf("thinking", "failure", "custom", "called"),
            processRows(message).map { it.stringOrNull("id") })
    }

    @Test fun materialPreviewsUseTheConversationVersionAndEncodeItsPathSegments() {
        assertEquals("/api/materials/conversation/room-1/versions/version-3/preview/1",
            materialPreviewUrl("room-1", "version-3"))
        assertEquals("/api/materials/conversation/room%2F1/versions/version%20%3F3/preview/1",
            materialPreviewUrl("room/1", "version ?3"))
    }

    @Test fun roomOwnsBrowsersAndRemembersLoadedDocuments() {
        val disposed = mutableListOf<Any>()
        val pool = ArtifactWebViewPool<Any> { disposed += it }
        val inline = pool.acquire("first",::Any)
        inline.loaded = true
        val fullscreen = pool.acquire("first") { fail("Document recreated"); Any() }
        val other = pool.acquire("second",::Any)
        assertSame(inline,fullscreen)
        assertTrue(fullscreen.loaded)
        assertFalse(other.loaded)
        assertTrue(disposed.isEmpty())
        pool.close()
        pool.close()
        assertEquals(listOf(inline.view,other.view),disposed)
    }

    @Test fun glowDefaultsToMeshAndPreservesExplicitChoice() {
        val default = HostSessionSnapshot("",null,null,0,false,.22f,9f)
        assertEquals("G3",default.composerGlow)
        assertEquals("off",default.copy(composerGlow = "off").copy(isNight = true).composerGlow)
    }
}
