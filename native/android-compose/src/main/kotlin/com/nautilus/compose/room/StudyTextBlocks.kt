package com.nautilus.compose.room

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.*
import androidx.compose.ui.unit.*
import kotlinx.coroutines.delay
import org.commonmark.ext.gfm.strikethrough.StrikethroughExtension
import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.node.*
import org.commonmark.node.Text as Literal
import org.commonmark.parser.IncludeSourceSpans
import org.commonmark.parser.Parser

private val citations = Regex("""\uE200[^\uE201]*(?:\uE201|$)|[\uE201\uE202]|(?<![A-Za-z0-9_])cite(?:[ \t]+turn\d+(?:search|view|news|image|fetch|product)\d*(?:\(\))?)+|【\d+(?:[:：]\d+)?†[^】]{1,40}】""")
internal fun cleanResponse(value: String) = citations.replace(value, "")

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
private const val punctuation = """[\p{P}\p{S}&&[^*]]"""
private const val wordOrFormula = """[\p{L}\p{N}_\uE500\uE501]"""
private val strongFlanking = Regex(
    """(?<=$wordOrFormula)(?=\*{2,3}$punctuation)|(?<=$punctuation\*\*)(?=$wordOrFormula)|(?<=$punctuation\*\*\*)(?=$wordOrFormula)"""
)
private val inlineTag = Regex("""<(/?)(br|sup|sub|b|strong|i|em|code|u|del|s)\s*/?>""", RegexOption.IGNORE_CASE)
private val taskPrefix = Regex("""^\[([ xX])\](?:[ \t]+|$)""")
private val bareUrl = Regex("""(?<![A-Za-z0-9_])(?:https?://|www\.)[^\s<>"'\uE500\uE501，。！？；：、（）【】「」『』《》“”‘’]+""", RegexOption.IGNORE_CASE)

internal fun FencedCodeBlock.displayFormula(): Formula? =
    if (info.orEmpty().trim().lowercase() in setOf("math", "latex")) Formula(literal.trimEnd(), true) else null

// Source spans cover code nested inside quotes/lists as well as ordinary top-level fences.
private fun protectedRanges(source: String): List<IntRange> {
    if ('`' !in source && '~' !in source && '<' !in source && "](" !in source &&
        "    " !in source && '\t' !in source) return emptyList()
    val spans = mutableListOf<IntRange>()
    fun visit(node: Node) {
        when (node) {
            is Code, is FencedCodeBlock, is IndentedCodeBlock, is HtmlBlock, is HtmlInline -> {
                node.sourceSpans.forEach { spans += it.inputIndex until it.inputIndex + it.length }
            }
            else -> {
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
                if (node is Link || node is Image) {
                    val lastText = node.lastChild?.sourceSpans?.lastOrNull()
                    val end = node.sourceSpans.lastOrNull()
                    if (lastText != null && end != null) {
                        spans += lastText.inputIndex + lastText.length until end.inputIndex + end.length
                    }
                }
            }
        }
    }
    visit(markdownParser.parse(source))
    return spans.filterNot { it.isEmpty() }.sortedBy { it.first }
}

internal fun studyDocument(raw: String): StudyDocument {
    val source = cleanResponse(raw)
    var prefix = "\uE500"
    while (prefix in source) prefix += "\uE500"
    var spacing = "\u200A"
    while (spacing in source) spacing += "\u200A"
    val expressions = mutableMapOf<String, Formula>()
    val hasMath = '$' in source || "\\(" in source || "\\[" in source
    val safe = if (hasMath || strongFlanking.containsMatchIn(source)) buildString {
        fun appendProse(part: String) {
            val tokenized = if (!hasMath) part else mathDelimiters.replace(part) { hit ->
                val group = (1..4).firstOrNull { hit.groups[it] != null } ?: return@replace hit.value
                val token = prefix + expressions.size + "\uE501"
                val block = group <= 2
                expressions[token] = Formula(hit.groupValues[group].trim(), block)
                if (block) "\n\n$token\n\n" else token
            }
            append(strongFlanking.replace(tokenized, spacing))
        }
        var offset = 0
        for (range in protectedRanges(source)) {
            if (range.last < offset) continue
            if (range.first > offset) appendProse(source.substring(offset, range.first))
            append(source, maxOf(offset, range.first), range.last + 1)
            offset = range.last + 1
        }
        appendProse(source.substring(offset))
    } else source
    val root = markdownParser.parse(safe)
    decorateMarkdown(root, safe, spacing)
    return StudyDocument(root, expressions, Regex(Regex.escape(prefix) + "\\d+\uE501"))
}

private fun decorateMarkdown(node: Node, source: String, spacing: String, inLink: Boolean = false) {
    if (node is Code || node is Image) return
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
        decorateMarkdown(child, source, spacing, inLink || node is Link)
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
