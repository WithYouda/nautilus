package com.nautilus.compose.room

import androidx.compose.ui.text.*
import androidx.compose.ui.text.font.FontWeight
import org.commonmark.node.*
import org.commonmark.ext.gfm.strikethrough.Strikethrough
import org.commonmark.ext.gfm.tables.*
import org.junit.Assert.*
import org.junit.Test
import java.io.File

class StudyTextBlocksTest {
    private fun all(n: Node): List<Node> = listOf(n) + n.children().flatMap { all(it) }
    @Test fun rendersCommonMarkBlocksAndNestedInlineStructure() {
        val src = "# 标题\n\n> **强调** 和 *斜体*、~~过时~~ [链接](https://example.org)\n\n1. ![图](/api/pic)\n   - 子项\n\n---"
        val types = all(studyDocument(src).root).map { it.javaClass }.toSet()
        for (type in listOf(Heading::class.java,BlockQuote::class.java,StrongEmphasis::class.java,Emphasis::class.java,
            Strikethrough::class.java,Link::class.java,Image::class.java,OrderedList::class.java,BulletList::class.java,ThematicBreak::class.java))
            assertTrue(type.name,type in types)
    }

    @Test fun distinguishesGfmCellsFromFencesEvenBeforeFenceCloses() {
        val doc = studyDocument("| 日期 | 值 |\n| -- | -- |\n| 今天 | 24 |\n\n~~~kotlin\nval x = \"| cell |\"")
        val nodes = all(doc.root)
        assertEquals(4,nodes.filterIsInstance<TableCell>().size)
        assertEquals(1,nodes.filterIsInstance<TableHead>().size)
        assertEquals("kotlin",nodes.filterIsInstance<FencedCodeBlock>().single().info)
        assertTrue(nodes.filterIsInstance<FencedCodeBlock>().single().literal.contains("| cell |"))
    }

    @Test fun preservesAllMathDelimitersAndCodeLiterals() {
        val dollar = '$'
        val source = "${dollar}x_1^2${dollar} 和 \\(\\alpha\\)\n\n${dollar}${dollar}\\frac{a}{\\sqrt{x}}${dollar}${dollar}\n\n\\[\\begin{pmatrix}a&b\\\\c&d\\end{pmatrix}\\]\n\n" +
            "\u0060${dollar}code_x${dollar}\u0060\n\n~~~tex\n\\(literal\\)\n~~~"
        val doc = studyDocument(source)
        assertEquals(listOf(false,false,true,true),doc.expressions.values.map { it.block })
        val ast = doc.expressions.values.map { (parseFormula(it.source) as MathExpr.Row).items }
        assertTrue(ast[0].single() is MathExpr.Script)
        assertEquals(MathExpr.Glyph("α"),ast[1].single())
        assertTrue(ast[2].single() is MathExpr.Fraction)
        assertEquals(2,ast[3].filterIsInstance<MathExpr.Matrix>().single().rows.size)
        assertEquals("${dollar}code_x${dollar}",all(doc.root).filterIsInstance<Code>().single().literal)
        assertEquals("\\(literal\\)\n",all(doc.root).filterIsInstance<FencedCodeBlock>().single().literal)
    }

    @Test fun cjkPunctuationInsideStrongDelimiters() {
        val source = "**核心原理：**说明。所谓**“势垒穿透”**现象。例如**（关键区别）**在于"
        val nodes = all(studyDocument(source).root)
        assertEquals(listOf("核心原理：", "“势垒穿透”", "（关键区别）"),
            nodes.filterIsInstance<StrongEmphasis>().map { (it.firstChild as Text).literal })
        assertFalse(nodes.filterIsInstance<Text>().any { "**" in it.literal })
    }

    @Test fun leavesPunctuationInCodeAndFormulaVerbatim() {
        val sample = "所谓**（关键区别）**在于"
        val source = "`$sample`\n\n    $sample\n\n> ~~~\n> $sample\n> ~~~\n\n\\($sample\\)"
        val doc = studyDocument(source)
        val nodes = all(doc.root)
        assertEquals(sample, nodes.filterIsInstance<Code>().single().literal)
        assertEquals(sample, nodes.filterIsInstance<IndentedCodeBlock>().single().literal.trimEnd())
        assertEquals(sample, nodes.filterIsInstance<FencedCodeBlock>().single().literal.trimEnd())
        assertEquals(sample, doc.expressions.values.single().source)
    }

    @Test fun halfWidthPunctuationAndFormulaBoundariesPreserveDoubleAndTripleEmphasis() {
        val source = """文字**(核心)**适用。结论**"yes!"**成立；前***(重点!)***后。甲**定理:**\(x\)***("公式"\(y\))***乙"""
        val doc = studyDocument(source)
        val nodes = all(doc.root)
        assertEquals(5, nodes.filterIsInstance<StrongEmphasis>().size)
        assertEquals(2, nodes.filterIsInstance<Emphasis>().size)
        assertEquals(listOf("x", "y"), doc.expressions.values.map { it.source })
        assertFalse(nodes.filterIsInstance<Text>().any { "*" in it.literal || '\u200A' in it.literal })
    }

    @Test fun recognizesTasksAndBareUrlsWithoutRewritingQuotedExamples() {
        val source = """3. 主项
            |   - [x] 已读 https://example.org/wiki/F_(x)（原文）
            |   - [ ] 阅读 [https://other.org](https://other.org)。
            |   - \[x] 原文 `https://ignore.org`
            |
            |> ~~~text
            |> ${'$'}x${'$'} 前**(照录)**后
            |> ~~~
        """.trimMargin()
        val doc = studyDocument(source)
        val nodes = all(doc.root)
        assertEquals(3, nodes.filterIsInstance<OrderedList>().single().markerStartNumber)
        assertEquals(listOf(true, false), nodes.filterIsInstance<TaskMarker>().map { it.checked })
        assertEquals(listOf("https://example.org/wiki/F_(x)", "https://other.org"), nodes.filterIsInstance<Link>().map { it.destination })
        assertTrue(nodes.filterIsInstance<Text>().any { "[x] 原文" in it.literal })
        assertTrue(doc.expressions.isEmpty())
        assertEquals("\$x\$ 前**(照录)**后\n", nodes.filterIsInstance<FencedCodeBlock>().single().literal)
    }

    @Test fun handlesTableBreaksNestedHtmlStylesLiteralCodeAndFencedMath() {
        val source = """| 左 | 中 | 右 |
            || :--- | :---: | ---: |
            || A<br/>B | <b><i>x</i></b><u>y</u><s>z</s> | H<sub>2</sub>，m<sup>3</sup> |
            |
            |正文 <code>\(literal\) **bold** https://ignore.org</code>。
            |
            |~~~latex
            |\begin{aligned} x&=1 \\ y&=2 \end{aligned}
            |~~~
            |
            |~~~math
            |x^2
            |~~~
        """.trimMargin()
        val doc = studyDocument(source)
        val nodes = all(doc.root)
        val cells = nodes.filterIsInstance<TableCell>()
        assertEquals(3, cells.count { it.isHeader })
        assertEquals(listOf(TableCell.Alignment.LEFT, TableCell.Alignment.CENTER, TableCell.Alignment.RIGHT), cells.take(3).map { it.alignment })
        assertEquals(1, nodes.filterIsInstance<HardLineBreak>().size)
        assertEquals(listOf("b", "i", "u", "s", "sub", "sup"), nodes.filterIsInstance<InlineHtmlStyle>().map { it.tag })
        assertEquals("\\(literal\\) **bold** https://ignore.org", nodes.filterIsInstance<Code>().single().literal)
        assertTrue(doc.expressions.isEmpty())
        assertTrue(nodes.none { it is Link })
        assertTrue(nodes.filterIsInstance<FencedCodeBlock>().map { it.displayFormula() }.let {
            it.size == 2 && it.all { formula -> formula?.block == true }
        })
    }

    @Test fun completedDocumentsReuseOnlyIdenticalContent() {
        assertSame(cachedStudyDocument("**历史**"), cachedStudyDocument("**历史**"))
        assertNotSame(cachedStudyDocument("**历史**"), cachedStudyDocument("**已编辑**"))
    }

    @Test fun longUnbrokenParagraphRetainsFormattingAndUnicodeAcrossLayouts() {
        val paragraph = "字".repeat(1535) + "🎓" + "文".repeat(2000)
        val slices = textSlices(buildAnnotatedString { withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(paragraph) } })
        assertEquals(paragraph,slices.joinToString("") { it.text })
        assertTrue(slices.all { it.length <= 1536 && !it.last().isHighSurrogate() && it.spanStyles.size == 1 })
    }

    @Test fun stripsControlFramesAndCitationGroups() {
        assertEquals("甲乙丙",cleanResponse("甲\ue200cite\ue202turn0search1\ue201乙cite turn2view1 turn3search2()丙"))
        assertEquals("已有",cleanResponse("已有\ue200cite\ue202turn"))
    }

    @Test fun messageListUsesOnlyTheSharedImeInsetBoundary() {
        val source = File("src/main/kotlin/com/nautilus/compose/room/StudyRoomScreen.kt").readText()
        assertTrue(source.contains("LazyColumn("))
        assertTrue(source.contains(".imePadding()"))
        assertFalse(source.contains("imeNestedScroll"))
    }
}
