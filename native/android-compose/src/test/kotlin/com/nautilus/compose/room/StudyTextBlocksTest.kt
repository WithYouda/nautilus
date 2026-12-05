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

    private fun spanText(node: Node): String = when (node) {
        is Text -> node.literal
        is Code -> node.literal
        else -> node.children().joinToString("") { spanText(it) }
    }

    private fun assertEmphasis(source: String, strong: List<String>, italic: List<String> = emptyList()) {
        val doc = studyDocument(source)
        val nodes = all(doc.root)
        fun content(node: Node) = doc.markers.replace(spanText(node)) { doc.expressions.getValue(it.value).source }
        assertEquals(source, strong, nodes.filterIsInstance<StrongEmphasis>().map(::content))
        assertEquals(source, italic, nodes.filterIsInstance<Emphasis>().map(::content))
        assertFalse(source, nodes.filterIsInstance<Text>().any { '*' in it.literal || '\u200A' in it.literal })
    }

    @Test fun punctuationOutsideBoldInConversation() {
        assertEmphasis("我可是**鹦鹉螺**，头足纲的", listOf("鹦鹉螺"))
        assertEmphasis("那就有点出息地说一句：**加粗这东西，真正值钱的地方在于克制**——在一段话里只加粗那一两个关键结论",
            listOf("加粗这东西，真正值钱的地方在于克制"))
        assertEmphasis("> 加粗的真功夫不在敲星号，**而在于舍得只加粗一处。**", listOf("而在于舍得只加粗一处。"))
        assertEmphasis("它是**原始版：一处都没加粗**：", listOf("原始版：一处都没加粗"))
        assertEmphasis("所以规则可以再补一句：**第一段是给名词标坐标，这一段是给逻辑标关节。** 名词加粗告诉读者",
            listOf("第一段是给名词标坐标，这一段是给逻辑标关节。"))
        assertEmphasis("判断标准很简单：**把加粗的字单独挑出来读一遍，如果它们自己就构成一段说得通的提纲，那加粗就到位了。**",
            listOf("把加粗的字单独挑出来读一遍，如果它们自己就构成一段说得通的提纲，那加粗就到位了。"))
    }

    @Test fun multipleBoldPhrasesKeepTheirOwnWords() {
        assertEmphasis("> 鹦鹉螺属于头足纲，和章鱼、乌贼是近亲，但它在五亿年间外形几乎没有大变，因此常被称为“**活化石**”。它靠壳内一系列气室调节浮力：气室里的气体比例一变，就能在海水里缓缓升降。它的眼睛结构原始，**没有晶状体**，成像模糊，主要靠嗅觉和触觉觅食。白天它通常潜伏在数百米深处，**夜间才上浮到浅水区**。",
            listOf("活化石", "没有晶状体", "夜间才上浮到浅水区"))
        assertEmphasis("> 睡眠并不只是让身体休息。在深睡阶段，大脑会以慢波的形式把白天的经历重新“播放”一遍，**海马体里的临时记录被逐步转移到新皮层**，转成更稳定的长期记忆。因此熬夜之后的记忆效果会明显变差，**并不是因为你不努力，而是搬运环节被删掉了**。相反，睡前一小时复习过的内容，往往比早上复习、晚上再熬到深夜的内容记得更牢。",
            listOf("海马体里的临时记录被逐步转移到新皮层", "并不是因为你不努力，而是搬运环节被删掉了"))
        assertEmphasis("这一段我加粗的不是“标签”，而是一条**因果链**和一次**归因反转**。", listOf("因果链", "归因反转"))
    }

    @Test fun listLabelsTableCellsAndUnicodeBoundaries() {
        assertEmphasis("1. **核心原因**：说明\n2. **自卑心理**：解释\n- （**重点**）与“**关键**”、**结论**！",
            listOf("核心原因", "自卑心理", "重点", "关键", "结论"))
        assertEmphasis("1. **没出息**：因为", listOf("没出息"))
        assertEmphasis("他说**“没出息”**，其实不对。", listOf("“没出息”"))
        assertEmphasis("称：**“没出息”**的人", listOf("“没出息”"))
        assertEmphasis("| 甲 | 乙 |\n|---|---|\n| **A**， | **（B）**说 |", listOf("A", "（B）"))
        assertEmphasis("　**💡**　甲**💡**乙", listOf("💡", "💡"))
    }

    @Test fun opaqueInlinesCanParticipateInEmphasis() {
        assertEmphasis("所谓**“调用 `foo()` 方法”**的人", listOf("“调用 foo() 方法”"))
        assertEmphasis("所谓**`code`**的人", listOf("code"))
        assertEmphasis("所谓**<i>标签</i>**的人", listOf("标签"))
        assertEmphasis("所谓**“非常*没出息*”**的人", listOf("“非常没出息”"), listOf("没出息"))
        assertEmphasis("""**核心原理：**说明。文字**(核心)**适用。前***(重点!)***后。甲**定理:**\(x\)***("公式"\(y\))***乙""",
            listOf("核心原理：", "(核心)", "(重点!)", "定理:", "(\"公式\"y)"), listOf("(重点!)", "(\"公式\"y)"))
    }

    @Test fun literalStarsAndUnmatchedRunsStayInTheirOriginalBlocks() {
        for (source in listOf("2 * 3 = 6", "a*b", "**未闭合", "甲**（未闭合", "甲**（开\n \n尾）**乙",
            "# 甲**（开\n尾）**乙", "| 标题 | 标题 |\n|--|--|\n|甲**（开|尾）**乙|")) {
            val nodes = all(studyDocument(source).root)
            assertFalse(source, nodes.any { it is StrongEmphasis || it is Emphasis })
            assertEquals(source.count { it == '*' }, nodes.filterIsInstance<Text>().sumOf { n -> n.literal.count { it == '*' } })
            assertFalse(nodes.filterIsInstance<Text>().any { '\u200A' in it.literal })
        }
        val literal = "**这段文字是加粗的。**"
        val nodes = all(studyDocument("~~~\n$literal\n~~~\n\n`__这样也可以__`\n\n\\*示例\\*\n\n* * *").root)
        assertEquals(literal + "\n", nodes.filterIsInstance<FencedCodeBlock>().single().literal)
        assertEquals("__这样也可以__", nodes.filterIsInstance<Code>().single().literal)
        assertEquals("*示例*", nodes.filterIsInstance<Text>().single().literal)
        assertEquals(1, nodes.filterIsInstance<ThematicBreak>().size)
    }

    @Test fun destinationsAndVerbatimContentRetainStarsAndPlaceholderCharacters() {
        val url = "https://example.org/甲**（x）**乙"
        val source = "原文\uE5020\uE503 \u200A\n\n[]($url) [甲**（标签）**乙]($url) ![甲**（图）**乙]($url)\n\n" +
            "甲**`\uE5020\uE503 **原样**`**乙 [引用][ref]\n\n[ref]: $url"
        val nodes = all(studyDocument(source).root)
        assertEquals(listOf(url, url, url), nodes.filterIsInstance<Link>().map { it.destination })
        assertEquals(url, nodes.filterIsInstance<Image>().single().destination)
        assertEquals(listOf("（标签）", "（图）", "\uE5020\uE503 **原样**"), nodes.filterIsInstance<StrongEmphasis>().map(::spanText))
        assertEquals("\uE5020\uE503 **原样**", nodes.filterIsInstance<Code>().single().literal)
        assertEquals(1, nodes.filterIsInstance<Text>().sumOf { n -> n.literal.count { it == '\u200A' } })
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

    @Test fun citationExamplesAndEncodedHairSpacesSurviveDecoration() {
        val source = """前cite turn1search2 后 **加粗**，`cite turn2view1` 与 \(cite turn3view1\)"""
        val doc = studyDocument(source)
        assertEquals("cite turn2view1", all(doc.root).filterIsInstance<Code>().single().literal)
        assertEquals("cite turn3view1", doc.expressions.values.single().source)
        assertFalse("turn1search2" in spanText(doc.root))
        assertEquals("甲\u200A\u200A乙（重点）丙", spanText(studyDocument("甲&hairsp;&#8202;乙**（重点）**丙").root))
    }

    @Test fun messageListUsesOnlyTheSharedImeInsetBoundary() {
        val source = File("src/main/kotlin/com/nautilus/compose/room/StudyRoomScreen.kt").readText()
        assertTrue(source.contains("LazyColumn("))
        assertTrue(source.contains(".imePadding()"))
        assertFalse(source.contains("imeNestedScroll"))
    }
}
