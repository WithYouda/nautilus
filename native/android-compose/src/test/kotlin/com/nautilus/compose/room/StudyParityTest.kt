package com.nautilus.compose.room

import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.VectorPath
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
