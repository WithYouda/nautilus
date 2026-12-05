package com.nautilus.compose.room

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.*
import androidx.compose.ui.unit.*
import kotlinx.coroutines.delay
import org.commonmark.ext.gfm.strikethrough.StrikethroughExtension
import org.commonmark.ext.gfm.tables.TableCell
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.node.*
import org.commonmark.node.Text as Literal
import org.commonmark.parser.IncludeSourceSpans
import org.commonmark.parser.Parser
import org.commonmark.text.Characters

private val citations = Regex("""\uE200[^\uE201]*(?:\uE201|$)|[\uE201\uE202]|(?<![A-Za-z0-9_])cite(?:[ \t]+turn\d+(?:search|view|news|image|fetch|product)\d*(?:\(\))?)+|【\d+(?:[:：]\d+)?†[^】]{1,40}】""")
internal fun cleanResponse(value: String): String {
    if (!citations.containsMatchIn(value)) return value
    // A citation-shaped example inside code, a destination or a formula is user-visible content.
    val protected = protectedRanges(value, markdownParser.parse(value))
    return buildString {
        fun appendProse(start: Int, end: Int) {
            val prose = value.subSequence(start, end)
            var offset = 0
            for (hit in mathDelimiters.findAll(prose)) {
                if (hit.groupValues.drop(1).all { it.isEmpty() }) continue
                append(citations.replace(prose.subSequence(offset, hit.range.first), ""))
                append(hit.value)
                offset = hit.range.last + 1
            }
            append(citations.replace(prose.subSequence(offset, prose.length), ""))
        }
        var offset = 0
        for (range in protected) {
            if (range.last < offset) continue
            val start = maxOf(offset, range.first)
            appendProse(offset, start)
            append(value, start, range.last + 1)
            offset = range.last + 1
        }
        appendProse(offset, value.length)
    }
}

// Bound each text layout while retaining inline spans across slice boundaries.
internal fun textSlices(text: AnnotatedString): List<AnnotatedString> = buildList {
    var start = 0
    while (start < text.length) {
        var end = (start + 1536).coerceAtMost(text.length)
        if (end < text.length) {
            val boundary = (end - 1 downTo end - 256).firstOrNull { text[it] in "。！？.!?\n " }
            if (boundary != null) end = boundary + 1
            else if (text[end - 1].isHighSurrogate()) end--
        }
        add(text.subSequence(start, end))
        start = end
    }
}

@Composable
internal fun CopyAction(value: String, copy: (String) -> Unit) {
    var copied by remember(value) { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(2000); copied = false } }
    CompactAction(if (copied) StudyIcons.Check else StudyIcons.Copy, if (copied) "已复制" else "复制") {
        copy(value)
        copied = true
    }
}

private val markdownParser = Parser.builder()
    .extensions(listOf(TablesExtension.create(), StrikethroughExtension.create()))
    .includeSourceSpans(IncludeSourceSpans.BLOCKS_AND_INLINES)
    .build()

internal data class Formula(val source: String, val block: Boolean)
internal data class StudyDocument(val root: Node, val expressions: Map<String, Formula>, val markers: Regex)
internal fun Node.children() = generateSequence(firstChild) { it.next }

internal class InlineHtmlStyle(val tag: String) : CustomNode()
internal class TaskMarker(val checked: Boolean) : CustomNode()

private val mathDelimiters = Regex("""\\(?:\\|\x24)|\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<!\\)\$(?!\s)([^\n$]+?)(?<![\s\\])\$(?!\d)""")
private val inlineTag = Regex("""<(/?)(br|sup|sub|b|strong|i|em|code|u|del|s)\s*/?>""", RegexOption.IGNORE_CASE)
private val taskPrefix = Regex("""^\[([ xX])\](?:[ \t]+|$)""")
private val bareUrl = Regex("""(?<![A-Za-z0-9_])(?:https?://|www\.)[^\s<>"'\uE500\uE501，。！？；：、（）【】「」『』《》“”‘’]+""", RegexOption.IGNORE_CASE)

internal fun FencedCodeBlock.displayFormula(): Formula? =
    if (info.orEmpty().trim().lowercase() in setOf("math", "latex")) Formula(literal.trimEnd(), true) else null

// Source spans cover code nested inside quotes/lists as well as ordinary top-level fences.
private fun protectedRanges(source: String, root: Node, boundaries: MutableList<Int>? = null): List<IntRange> {
    val spans = mutableListOf<IntRange>()
    fun visit(node: Node) {
        val first = node.sourceSpans.firstOrNull()?.inputIndex
        val end = node.sourceSpans.lastOrNull()?.let { it.inputIndex + it.length }
        if (first != null && end != null) {
            when (node) {
                is Code, is FencedCodeBlock, is IndentedCodeBlock, is HtmlBlock, is HtmlInline,
                is LinkReferenceDefinition -> {
                    spans += first until end
                    return
                }
                is org.commonmark.node.Paragraph, is Heading, is TableCell -> {
                    boundaries?.add(first)
                    boundaries?.add(end)
                }
                is Link, is Image -> {
                    val labelEnd = node.lastChild?.sourceSpans?.lastOrNull()
                    // Includes autolinks, empty labels and reference link destinations.
                    if (source[first] == '<' || labelEnd == null) spans += first until end
                    else spans += labelEnd.inputIndex + labelEnd.length until end
                }
            }
        }
        var htmlCodeStart: Int? = null
        for (child in node.children()) {
            if (child is HtmlInline) {
                val span = child.sourceSpans.firstOrNull()
                if (child.literal.equals("<code>", true)) htmlCodeStart = span?.inputIndex
                if (child.literal.equals("</code>", true) && htmlCodeStart != null && span != null) {
                    spans += htmlCodeStart until span.inputIndex + span.length
                    htmlCodeStart = null
                }
            }
            visit(child)
        }
    }
    visit(root)
    return spans.filterNot { it.isEmpty() }.sortedBy { it.first }
}

private data class StarRun(
    val start: Int, val length: Int, val canOpen: Boolean, val canClose: Boolean,
    val nativeLeft: Boolean, val nativeRight: Boolean, var remaining: Int = length
)

// Keep a delimiter stack per inline block. The original run lengths govern the rule of three,
// even when a triple run has already supplied two stars to a StrongEmphasis.
private fun normalizeStars(
    masked: String, boundaries: Set<Int>, protectedEdges: Map<Int, Int>, spacing: String
): String {
    val openers = mutableListOf<StarRun>()
    val insertions = mutableSetOf<Int>()
    var i = 0
    while (i < masked.length) {
        if (i in boundaries) openers.clear()
        if (masked[i] == '\\' && i + 1 < masked.length && masked[i + 1] in "\\*") {
            i += 2
            continue
        }
        if (masked[i] != '*') {
            i++
            continue
        }
        val start = i
        while (i < masked.length && masked[i] == '*') i++
        val before = protectedEdges[start - 1] ?: if (start == 0) 0x20 else masked.codePointBefore(start)
        val after = protectedEdges[i] ?: if (i == masked.length) 0x20 else masked.codePointAt(i)
        val beforeWs = Characters.isWhitespaceCodePoint(before)
        val afterWs = Characters.isWhitespaceCodePoint(after)
        val beforePunct = Characters.isPunctuationCodePoint(before)
        val afterPunct = Characters.isPunctuationCodePoint(after)
        val run = StarRun(start, i - start, !afterWs, !beforeWs,
            !afterWs && (!afterPunct || beforeWs || beforePunct),
            !beforeWs && (!beforePunct || afterWs || afterPunct))
        while (run.canClose && run.remaining > 0) {
            val index = openers.indexOfLast { opener ->
                !((opener.canClose || run.canOpen) && (opener.length + run.length) % 3 == 0 &&
                    (opener.length % 3 != 0 || run.length % 3 != 0))
            }
            if (index < 0) break
            val opener = openers[index]
            val used = minOf(2, opener.remaining, run.remaining)
            opener.remaining -= used
            run.remaining -= used
            if (!opener.nativeLeft) insertions += opener.start
            if (!run.nativeRight) insertions += i
            openers.subList(if (opener.remaining == 0) index else index + 1, openers.size).clear()
        }
        if (run.canOpen && run.remaining > 0) openers += run
    }
    if (insertions.isEmpty()) return masked
    return buildString {
        var start = 0
        for (end in insertions.sorted()) {
            append(masked, start, end)
            append(spacing)
            start = end
        }
        append(masked, start, masked.length)
    }
}

internal fun studyDocument(raw: String): StudyDocument {
    val source = cleanResponse(raw)
    fun uniquePrefix(char: Char): String {
        var prefix = char.toString()
        while (prefix in source) prefix += char
        return prefix
    }
    val mathPrefix = uniquePrefix('\uE500')
    val original = markdownParser.parse(source)
    var spacing = uniquePrefix('\u200A')
    if ('&' in source) {
        // Character references (including numeric ones) may decode to a genuine hair space.
        original.accept(object : AbstractVisitor() {
            override fun visit(text: Literal) {
                while (spacing in text.literal) spacing += '\u200A'
            }
        })
    }
    val expressions = mutableMapOf<String, Formula>()
    val markers = Regex(Regex.escape(mathPrefix) + "\\d+\uE501")
    val hasMath = '$' in source || "\\(" in source || "\\[" in source
    val safe = if (!hasMath && '*' !in source) source else {
        val breaks = mutableListOf<Int>()
        val protected = protectedRanges(source, original, breaks)
        // Translate CommonMark's real block/cell boundaries as tokens change the source length.
        val cuts = breaks.distinct().sorted()
        var cut = 0
        val masked = StringBuilder()
        val boundaries = mutableSetOf<Int>()
        val edges = mutableMapOf<Int, Int>()
        val prefix = uniquePrefix('\uE502')
        val literals = mutableListOf<String>()
        fun copy(start: Int, end: Int) {
            while (cut < cuts.size && cuts[cut] <= end) {
                boundaries += masked.length + (cuts[cut++] - start).coerceAtLeast(0)
            }
            masked.append(source, start, end)
        }
        fun prose(start: Int, end: Int) {
            var offset = start
            if (hasMath && start < end) {
                for (hit in mathDelimiters.findAll(source.subSequence(start, end))) {
                    val group = (1..4).firstOrNull { hit.groups[it] != null } ?: continue
                    copy(offset, start + hit.range.first)
                    val token = mathPrefix + expressions.size + "\uE501"
                    val block = group <= 2
                    expressions[token] = Formula(hit.groupValues[group].trim(), block)
                    if (block) boundaries += masked.length
                    masked.append(if (block) "\n\n$token\n\n" else token)
                    offset = start + hit.range.last + 1
                }
            }
            copy(offset, end)
        }
        var offset = 0
        for (range in protected) {
            if (range.last < offset) continue
            prose(offset, maxOf(offset, range.first))
            var start = maxOf(offset, range.first)
            val end = range.last + 1
            while (start < end) {
                if (source[start] in "\r\n") {
                    masked.append(source[start++])
                } else {
                    var stop = start + 1
                    while (stop < end && source[stop] !in "\r\n") stop++
                    edges[masked.length] = source.codePointAt(start)
                    masked.append(prefix).append(literals.size).append('\uE503')
                    edges[masked.lastIndex] = source.codePointBefore(stop)
                    literals += source.substring(start, stop)
                    start = stop
                }
            }
            offset = end
        }
        prose(offset, source.length)
        val normalized = normalizeStars(masked.toString(), boundaries, edges, spacing)
        if (literals.isEmpty()) normalized else Regex(Regex.escape(prefix) + "(\\d+)\uE503")
            .replace(normalized) { literals[it.groupValues[1].toInt()] }
    }
    val root = if (safe == source) original else markdownParser.parse(safe)
    decorateMarkdown(root, safe, spacing)
    return StudyDocument(root, expressions, markers)
}

private fun decorateMarkdown(node: Node, source: String, spacing: String, inLink: Boolean = false) {
    if (node is Code) return
    if (node is ListItem) {
        val paragraph = node.firstChild as? org.commonmark.node.Paragraph
        val first = paragraph?.firstChild as? Literal
        val start = first?.sourceSpans?.firstOrNull()?.inputIndex
        val marker = first?.let { taskPrefix.find(it.literal) }
        if (first != null && marker != null && start != null && source[start] == '[') {
            first.literal = first.literal.substring(marker.value.length)
            node.prependChild(TaskMarker(marker.groupValues[1] != " "))
        }
    }
    if (node is Literal) {
        node.literal = node.literal.replace(spacing, "")
        if (!inLink) linkBareUrls(node)
        return
    }

    // HTML wrappers are siblings in CommonMark. Pair matching tags before visiting their contents.
    val open = ArrayDeque<Pair<String, HtmlInline>>()
    var part = node.firstChild
    while (part != null) {
        val next = part.next
        if (part is HtmlInline) {
            val tag = inlineTag.matchEntire(part.literal)
            val name = tag?.groupValues?.get(2)?.lowercase()
            when {
                name == "br" -> {
                    part.insertBefore(HardLineBreak())
                    part.unlink()
                }
                name == null -> Unit
                tag.groupValues[1].isEmpty() -> open.addLast(name to part)
                open.lastOrNull()?.first == name -> {
                    val start = open.removeLast().second
                    if (name == "code") {
                        val opening = start.sourceSpans.last()
                        val end = part.sourceSpans.first().inputIndex
                        start.insertBefore(Code(source.substring(opening.inputIndex + opening.length, end)))
                        while (start.next !== part) start.next.unlink()
                    } else {
                        val wrapper = InlineHtmlStyle(name)
                        start.insertBefore(wrapper)
                        while (start.next !== part) wrapper.appendChild(start.next)
                    }
                    start.unlink()
                    part.unlink()
                }
            }
        }
        part = next
    }
    // Linkification replaces text nodes, so save the original next sibling before each visit.
    var child = node.firstChild
    while (child != null) {
        val next = child.next
        decorateMarkdown(child, source, spacing, inLink || node is Link || node is Image)
        child = next
    }
}

private fun linkBareUrls(text: Literal) {
    var offset = 0
    for (hit in bareUrl.findAll(text.literal)) {
        var url = hit.value.trimEnd('.', ',', ':', ';', '!', '?')
        for ((left, right) in listOf('(' to ')', '[' to ']', '{' to '}')) {
            val excess = url.count { it == right } - url.count { it == left }
            if (excess > 0) url = url.dropLast(minOf(excess, url.takeLastWhile { it == right }.length))
        }
        val destination = if (url.startsWith("www.", true)) "https://$url" else url
        val host = runCatching { java.net.URI(destination).rawAuthority }.getOrNull()
        if (host.isNullOrBlank() || host.equals("www", true)) continue
        if (offset < hit.range.first) text.insertBefore(Literal(text.literal.substring(offset, hit.range.first)))
        text.insertBefore(Link(destination, null).apply { appendChild(Literal(url)) })
        offset = hit.range.first + url.length
    }
    if (offset > 0) {
        if (offset < text.literal.length) text.insertBefore(Literal(text.literal.substring(offset)))
        text.unlink()
    }
}

// Visible history cells need their final height on the first layout, including after LazyColumn recycling.
private val historyDocuments = LinkedHashMap<String, StudyDocument>(32, .75f, true)
private var historyCharacters = 0
private const val historyCharacterLimit = 400_000

internal fun cachedStudyDocument(source: String): StudyDocument {
    synchronized(historyDocuments) { historyDocuments[source]?.let { return it } }
    val doc = studyDocument(source)
    if (source.length > historyCharacterLimit) return doc
    synchronized(historyDocuments) {
        historyDocuments[source]?.let { return it }
        historyDocuments[source] = doc
        historyCharacters += source.length
        val oldest = historyDocuments.entries.iterator()
        while (historyCharacters > historyCharacterLimit || historyDocuments.size > 32) {
            historyCharacters -= oldest.next().key.length
            oldest.remove()
        }
    }
    return doc
}
