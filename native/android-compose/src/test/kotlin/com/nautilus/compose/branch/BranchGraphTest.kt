package com.nautilus.compose.branch

import androidx.compose.ui.geometry.Offset
import org.junit.Assert.*
import org.junit.Test

class BranchGraphTest {
    private val root = BranchNode("root", "起点", true)
    private val left = BranchNode("left", "问题", true, "root")
    private val right = BranchNode("right", "问题", true, "root")
    private val merge = BranchNode("new", "合并", true, mergeSources = listOf(
        BranchSource(left.id, "a", left.title, true), BranchSource(right.id, "b", right.title, true)))
    @Test fun orientationAndDistinctPortsSurviveDragging() {
        val nodes = listOf(merge, right, root, left)
        for (wide in listOf(false, true)) {
            val pos = layout(nodes, wide)
            val p = pos.getValue(merge.id)
            val a = pos.getValue(left.id)
            assertTrue(if (wide) p.x > a.x else p.y > a.y)
            val moved = pos + (merge.id to p + Offset(50f, 45f))
            val paths = links(nodes).filter { it.to == merge.id }.map { route(it, moved, wide) }
            assertEquals(2, paths.size)
            assertNotEquals(paths[0].last(), paths[1].last())
            paths.forEach { path ->
                assertEquals(if (wide) p.x + 50 else p.y + 45, if (wide) path.last().x else path.last().y, .01f)
            }
        }
    }
    @Test fun routeDetoursAroundUnrelatedNode() {
        val positions = mapOf("a" to Offset.Zero, "middle" to Offset(0f, 90f), "b" to Offset(0f, 190f))
        val path = route(Link("a", "b"), positions, false)
        val blocker = bounds(positions.getValue("middle"))
        assertTrue(path.size > 3)
        path.zipWithNext().forEach { (start, end) ->
            for (i in 0..100) assertFalse(blocker.contains(start + (end - start) * (i / 100f)))
        }
    }
    @Test fun mergeRequiresEveryConflictAndKeepsUneditedTextForSideSelections() {
        val a = MergeVariant("turn1", "left", "原文 A")
        val b = MergeVariant("turn2", "right", "原文 B")
        val conflict = MergeCard("c", "题目", true, listOf(a, b))
        val extra = MergeCard("e", "新增", false, listOf(b))
        val preview = ComparisonPreview("preview", null, emptyList(), listOf(extra, conflict))
        fun select(choice: String, text: String) = preview.selections(mapOf("c" to MergeSelection("c", choice, text)))
        assertNull(preview.selections(emptyMap()))
        assertNull(select("manual", "   "))
        assertNull(select("left", b.text))
        assertEquals(listOf("auto", "right"), select("right", b.text)!!.map { it.choice })
        assertEquals("我的合写", select("manual", "我的合写")!!.last().text)
        assertEquals(a.text, conflict.variants.first().text)
    }
}
