package com.nautilus.compose.room

import org.junit.Assert.*
import org.junit.Test

class StudyFormulaTest {
    private fun single(source: String) = (parseFormula(source) as MathExpr.Row).items.single()
    private fun single(row: MathExpr) = (row as MathExpr.Row).items.single()

    @Test fun alignedMaxwellRowsKeepSharedColumnsAndNestedFractions() {
        val math = single("""
            \begin{align*}
                \nabla\cdot\mathbf{E} &= \frac{\rho}{\varepsilon_0} & \nabla\cdot\mathbf{B} &= 0 \\
                \nabla\times\mathbf{E} &= -\frac{\partial\mathbf{B}}{\partial t} &
                \nabla\times\mathbf{B} &= \mu_0\mathbf{J} + \mu_0\varepsilon_0\frac{\partial\mathbf{E}}{\partial t}
            \end{align*}
        """.trimIndent()) as MathExpr.Matrix
        assertTrue(math.aligned)
        assertEquals(listOf(4, 4), math.rows.map { it.size })
        val fraction = (math.rows.first()[1] as MathExpr.Row).items.last() as MathExpr.Fraction
        val epsilon = single(fraction.bottom) as MathExpr.Script
        assertEquals(MathExpr.Glyph("ε"), epsilon.base)
        assertEquals(MathExpr.Glyph("0"), epsilon.lower)
    }

    @Test fun nestedRowsAndEscapedSeparatorsStayInTheirOwnEnvironment() {
        val math = single("""
            \begin{equation*}
              \begin{aligned}
              f(x)&=\begin{cases}\begin{Bmatrix}a&b\\c&d\end{Bmatrix}&\text{分区 A \& B}\\0&x<0\end{cases}\\
              g(x)&=\left\lVert\begin{Vmatrix}x\\y\end{Vmatrix}\right\rVert
              \end{aligned}
            \end{equation*}
        """.trimIndent()) as MathExpr.Matrix
        val align = single(math.rows.single().single()) as MathExpr.Matrix
        assertEquals(listOf(2, 2), align.rows.map { it.size })
        val cases = (align.rows[0][1] as MathExpr.Row).items.last() as MathExpr.Matrix
        assertEquals("{" to "", cases.delimiters)
        val curly = single(cases.rows[0][0]) as MathExpr.Matrix
        assertEquals("{" to "}", curly.delimiters)
        assertEquals(2, curly.rows.size)
        assertEquals(MathExpr.Glyph("分区 A & B"), (single(cases.rows[0][1]) as MathExpr.Style).body)
        val fence = (align.rows[1][1] as MathExpr.Row).items.last() as MathExpr.Fence
        assertEquals("‖", fence.left)
        assertEquals("‖" to "‖", (single(fence.body) as MathExpr.Matrix).delimiters)
        val absolute = single("""\left|x\right|""") as MathExpr.Fence
        assertEquals("|" to "|", absolute.left to absolute.right)
    }

    @Test fun arraysHaveExplicitColumnAlignmentAndRowSeparators() {
        val array = single("""\begin{array}{r|lc}\hline a&b&c\\[2ex]d&e&f\\\hline\end{array}""") as MathExpr.Matrix
        assertEquals("r|lc", array.columns)
        assertEquals(setOf(0, 2), array.rowRules)
        assertEquals(.9f, array.rowPadding.getValue(0), .001f)
        val gather = single("""\begin{gather*}a=b\\b=c\end{gather*}""") as MathExpr.Matrix
        assertFalse(gather.aligned)
        assertEquals(listOf(1, 1), gather.rows.map { it.size })
    }

    @Test fun displayOperatorsAndExplicitLimitsUseCorrectPlacements() {
        val sum = single("""\sum_{i=0}^{n}""") as MathExpr.Script
        assertTrue(sum.stacked(true))
        assertFalse(sum.stacked(false))
        assertTrue((single("""\lim_{x\to\infty}""") as MathExpr.Script).stacked(true))
        for (name in listOf("int", "iint", "iiint", "oint")) {
            val integral = single("""\${name}_0^1""") as MathExpr.Script
            assertTrue(name, integral.stacked(true))
            assertFalse(name, integral.stacked(false))
        }
        assertFalse((single("""\int\nolimits_0^1""") as MathExpr.Script).stacked(true))
        assertFalse((single("""\prod\nolimits_0^n""") as MathExpr.Script).stacked(true))
        assertTrue((single("""\oint\limits_C""") as MathExpr.Script).stacked(false))
    }

    @Test fun accentsChooseRootsAndScopedStylesKeepTheirArguments() {
        val root = single("""\sqrt[3]{\widehat{\mathbf{x}}}""") as MathExpr.Radical
        assertEquals(MathExpr.Glyph("3"), single(root.index!!))
        val accent = single(root.value) as MathExpr.Accent
        assertEquals("widehat", accent.kind)
        assertEquals("mathbf", (single(accent.body) as MathExpr.Style).change.font)
        val choose = single(single("""{n \choose k}""")) as MathExpr.Fence
        val binomial = single("""\binom{n}{k}""") as MathExpr.Fence
        assertEquals(binomial, choose)
        assertFalse((binomial.body as MathExpr.Fraction).rule)
        val styles = (parseFormula("""\textcolor{red}{\mathbb{R}}\!\quad\hspace{6mu}""") as MathExpr.Row).items
        assertEquals("red", (styles[0] as MathExpr.Style).change.color)
        assertEquals(-1f / 6, (styles[1] as MathExpr.Space).em, .001f)
        assertEquals(1f, (styles[2] as MathExpr.Space).em, 0f)
        assertEquals(1f / 3, (styles[3] as MathExpr.Space).em, .001f)
        assertEquals("ℝℂℕℤ", mathAlphabet("RCNZ", "mathbb"))
        val scopedColor = (parseFormula("""\color{red}{x}y""") as MathExpr.Row).items
        assertEquals(MathExpr.Glyph("x"), single((scopedColor.first() as MathExpr.Style).body!!))
        assertEquals(MathExpr.Glyph("y"), scopedColor.last())
        val declaration = (parseFormula("""\color{red} x+y""") as MathExpr.Row).items
        assertNull((declaration.first() as MathExpr.Style).body)
        assertEquals(MathExpr.Glyph("x+y"), declaration.last())
    }

    @Test fun streamingIncompleteGroupsReturnReadablePrefix() {
        val fence = single("""\left\{\begin{aligned}a&=\frac{b}{c""") as MathExpr.Fence
        assertEquals("{", fence.left)
        assertEquals("", fence.right)
        val matrix = single(fence.body) as MathExpr.Matrix
        assertEquals(2, matrix.rows.single().size)
        assertTrue((matrix.rows[0][1] as MathExpr.Row).items.last() is MathExpr.Fraction)
    }
}
