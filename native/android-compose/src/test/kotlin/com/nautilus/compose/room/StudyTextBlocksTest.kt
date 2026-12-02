package com.nautilus.compose.room

import androidx.compose.ui.graphics.Color
import org.junit.Assert.*
import org.junit.Test

class StudyTextBlocksTest {
    @Test fun separatesProseListsAndFencedCodeIncludingPartialStream() {
        val blocks = studyBlocks("# 标题\n第一段\n续行\n\n- 一\n2. 二\n```kotlin\nval x = 3\n# 原样")
        assertEquals(listOf(BlockKind.Heading, BlockKind.Paragraph, BlockKind.ListRow, BlockKind.ListRow, BlockKind.Code),
            blocks.map { it.kind })
        assertEquals("第一段\n续行", blocks[1].text)
        assertEquals("2.", blocks[3].label)
        assertEquals("kotlin", blocks.last().label)
        assertEquals("val x = 3\n# 原样", blocks.last().text)
        assertEquals("后文", studyBlocks("~~~\n- code\n~~~\n后文").last().text)
    }

    @Test fun longUnbrokenParagraphRetainsFormattingAndUnicodeAcrossLayouts() {
        val paragraph = "字".repeat(1535) + "🎓" + "文".repeat(2000)
        val slices = textSlices(styledText("**$paragraph**", Color.Gray))
        assertEquals(paragraph, slices.joinToString("") { it.text })
        assertTrue(slices.all { it.length <= 1536 && !it.last().isHighSurrogate() && it.spanStyles.size == 1 })
    }

    @Test fun stripsControlFramesAndCitationGroupsWithoutDamagingChineseOrInlineFormatting() {
        assertEquals("甲乙丙", cleanResponse("甲\ue200cite\ue202turn0search1\ue201乙cite turn2view1 turn3search2()丙"))
        assertEquals("已有", cleanResponse("已有\ue200cite\ue202turn"))
        val styled = styledText("**加粗** *强调* `code`", Color.Gray)
        assertEquals("加粗 强调 code", styled.text)
        assertEquals(3, styled.spanStyles.size)
    }
}
