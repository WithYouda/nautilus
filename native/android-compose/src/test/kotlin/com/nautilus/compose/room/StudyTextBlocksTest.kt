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
