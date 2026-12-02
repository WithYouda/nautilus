package com.nautilus.compose.library

import com.google.gson.JsonParser
import com.nautilus.compose.plans.id
import org.junit.Assert.*
import org.junit.Test

class LibraryTest {
    private fun rows(json: String) = JsonParser.parseString(json).asJsonArray.map { it.asJsonObject }

    @Test fun materialSearchCombinesTypeWithFilenameTitleOrContent() {
        val items = rows("""[{"id":"i","title":"笔记","original":{"media_type":"image/png","filename":"Diagram.PNG"}},
            {"id":"t","content":"See the DIAGRAM","original":null},{"id":"n","title":"其他"}]""")
        assertEquals(listOf("i","t"),filterMaterials(items,"  diagram ","全部").map { it.id })
        assertEquals("i",filterMaterials(items,"png","图片").single().id)
        assertEquals("t",filterMaterials(items,"diagram","文本笔记").single().id)
        assertEquals(listOf("t","n"),filterMaterials(items,"","文本笔记").map { it.id })
        assertTrue(filterMaterials(items,"笔记","文本笔记").isEmpty())
    }

    @Test fun recordsUseGoalArchiveAndActualPendingVerification() {
        val items = rows("""[{"id":"w","status":"active"},{"id":"p","status":"active"},{"id":"c","status":"completed"},
            {"id":"a","status":"completed"},{"id":"r","status":"ready"}]""")
        val records = Records(items,setOf("p","c"),setOf("a"))
        assertEquals(items,records.filtered("全部"))
        assertEquals(listOf("w","p","c","a"),recordFilters.drop(1).map { records.filtered(it).single().id })
        assertEquals("待开始",records.label(items.last()))
    }

    @Test fun graphPlacesForkCycleAndDisconnectedNodesOnceWithoutOverlap() {
        val nodes = listOf("a","b","c","d","e")
        val edges = listOf("a" to "b","a" to "c","b" to "a","c" to "d","d" to "missing")
        val layout = graphLayout(nodes,edges)
        assertEquals(nodes.toSet(),layout.map { it.id }.toSet())
        assertEquals(nodes.size,layout.size)
        for (box in layout) {
            assertTrue(box.contains(box.x+NodeBox.WIDTH/2,box.y))
            assertFalse(box.contains(box.x+NodeBox.WIDTH,box.y))
            assertTrue(layout.none { other -> other.id != box.id && kotlin.math.abs(other.x-box.x)<NodeBox.WIDTH &&
                kotlin.math.abs(other.y-box.y)<NodeBox.HEIGHT })
        }
        assertEquals(layout,graphLayout(nodes,edges))
        assertTrue(graphLayout(emptyList(),edges).isEmpty())
    }
}
