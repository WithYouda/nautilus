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
        assertEquals(47,icons.size)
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
