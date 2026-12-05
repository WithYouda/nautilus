package com.nautilus.compose.branch

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import java.util.PriorityQueue
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

internal const val nodeWidth = 158f
internal const val nodeHeight = 72f
internal fun bounds(p: Offset) = Rect(p.x, p.y, p.x + nodeWidth, p.y + nodeHeight)
internal data class Link(val from: String, val to: String, val mergeIndex: Int? = null)

internal fun links(nodes: List<BranchNode>): List<Link> = nodes.flatMap { n ->
    if (!n.mergeSources.isNullOrEmpty()) n.mergeSources.mapIndexed { i, s -> Link(s.id, n.id, i) }
    else listOfNotNull(n.parentId?.let { Link(it, n.id) })
}

internal fun layout(nodes: List<BranchNode>, wide: Boolean): Map<String, Offset> {
    val known = nodes.mapTo(hashSetOf()) { it.id }
    val dependencies = links(nodes).filter { it.from in known }.groupBy { it.to }
    val depths = mutableMapOf<String, Int>()
    val remaining = nodes.toMutableList()
    while (remaining.isNotEmpty()) {
        val ready = remaining.filter { n -> dependencies[n.id].orEmpty().all { it.from in depths } }
        if (ready.isEmpty()) { remaining.forEach { depths[it.id] = 0 }; break }
        ready.forEach { n -> depths[n.id] = dependencies[n.id]?.maxOf { depths.getValue(it.from) + 1 } ?: 0 }
        remaining.removeAll(ready.toSet())
    }
    val result = mutableMapOf<String, Offset>()
    nodes.groupBy { depths[it.id] ?: 0 }.forEach { (depth, group) ->
        group.forEachIndexed { index, n ->
            val slot = index - (group.size - 1) / 2f
            result[n.id] = if (wide) Offset(depth * 224f, slot * 104f) else Offset(slot * 183f, depth * 152f)
        }
    }
    return result
}

private fun clear(a: Offset, b: Offset, obstacles: List<Rect>) = obstacles.none { r ->
    if (a.x == b.x) a.x > r.left && a.x < r.right && max(a.y, b.y) > r.top && min(a.y, b.y) < r.bottom
    else a.y > r.top && a.y < r.bottom && max(a.x, b.x) > r.left && min(a.x, b.x) < r.right
}

/** Orthogonal visibility grid. Nodes act as obstacles including the two endpoints beyond their ports. */
internal fun route(link: Link, positions: Map<String, Offset>, wide: Boolean): List<Offset> {
    val a = positions[link.from]?.let(::bounds) ?: return emptyList()
    val b = positions[link.to]?.let(::bounds) ?: return emptyList()
    val fraction = when (link.mergeIndex) { 0 -> .30f; 1 -> .70f; else -> .5f }
    val start = if (wide) Offset(a.right, a.center.y) else Offset(a.center.x, a.bottom)
    val end = if (wide) Offset(b.left, b.top + nodeHeight * fraction) else Offset(b.left + nodeWidth * fraction, b.top)
    val normal = if (wide) Offset(8f, 0f) else Offset(0f, 8f)
    val entry = start + normal
    val exit = end - normal
    val blocks = positions.values.map { bounds(it).inflate(5f) }
    val mid = (entry + exit) / 2f
    val direct = if (wide) listOf(entry, Offset(mid.x, entry.y), Offset(mid.x, exit.y), exit)
        else listOf(entry, Offset(entry.x, mid.y), Offset(exit.x, mid.y), exit)
    if (direct.zipWithNext().all { (p, q) -> clear(p, q, blocks) }) return listOf(start) + direct + end

    val xs = (blocks.flatMap { listOf(it.left, it.right) } + entry.x + exit.x).distinct().sorted()
    val ys = (blocks.flatMap { listOf(it.top, it.bottom) } + entry.y + exit.y).distinct().sorted()
    fun distance(p: Offset, q: Offset) = abs(p.x - q.x) + abs(p.y - q.y)
    data class Step(val p: Offset, val cost: Float, val estimate: Float)
    val queue = PriorityQueue(compareBy<Step> { it.estimate }.thenByDescending { it.cost })
    val costs = mutableMapOf(entry to 0f)
    val previous = mutableMapOf<Offset, Offset>()
    queue.add(Step(entry, 0f, distance(entry, exit)))
    while (queue.isNotEmpty()) {
        val (p, cost) = queue.remove()
        if (p == exit) {
            val path = generateSequence(exit) { previous[it] }.toList().asReversed()
            return listOf(start) + path + end
        }
        if (cost != costs[p]) continue
        val x = xs.binarySearch(p.x)
        val y = ys.binarySearch(p.y)
        val next = listOfNotNull(xs.getOrNull(x - 1)?.let { Offset(it, p.y) }, xs.getOrNull(x + 1)?.let { Offset(it, p.y) },
            ys.getOrNull(y - 1)?.let { Offset(p.x, it) }, ys.getOrNull(y + 1)?.let { Offset(p.x, it) })
        for (q in next) {
            val newCost = cost + distance(p, q)
            if (newCost < (costs[q] ?: Float.POSITIVE_INFINITY) && clear(p, q, blocks)) {
                costs[q] = newCost; previous[q] = p
                queue.add(Step(q, newCost, newCost + distance(q, exit)))
            }
        }
    }
    return emptyList()
}
