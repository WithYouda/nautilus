package com.nautilus.compose.room

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.*
import androidx.compose.ui.text.font.*
import androidx.compose.ui.unit.*
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.delay

internal enum class BlockKind { Paragraph, Heading, ListRow, Code }
internal data class TextBlock(val kind: BlockKind, val text: String, val label: String = "")

private val citations = Regex("""\uE200[^\uE201]*(?:\uE201|$)|[\uE201\uE202]|(?<![A-Za-z0-9_])cite(?:[ \t]+turn\d+(?:search|view|news|image|fetch|product)\d*(?:\(\))?)+|【\d+(?:[:：]\d+)?†[^】]{1,40}】""")
internal fun cleanResponse(value: String) = citations.replace(value, "")
private val heading = Regex("""^(#{1,6})\s+(.+)$""")
private val listRow = Regex("""^\s*([-+*]|\d+[.)])\s+(.+)$""")

internal fun studyBlocks(value: String): List<TextBlock> = buildList {
    var fence: String? = null
    var language = ""
    val lines = mutableListOf<String>()
    fun flush() {
        if (fence != null || lines.isNotEmpty()) add(TextBlock(if (fence != null) BlockKind.Code else BlockKind.Paragraph,
            lines.joinToString("\n"), if (fence != null) language else ""))
        lines.clear()
    }
    for (line in cleanResponse(value).lineSequence()) {
        val trimmed = line.trimStart()
        val marker = trimmed.takeWhile { it == trimmed.firstOrNull() }
        if (fence != null) {
            if (trimmed.trimEnd() == marker && marker.startsWith(fence!!)) { flush(); fence = null }
            else lines.add(line)
        } else if (marker.length >= 3 && marker[0] in "`~") {
            flush(); fence = marker; language = trimmed.drop(marker.length).trim()
        } else {
            val h = heading.matchEntire(trimmed)
            val row = listRow.matchEntire(line)
            when {
                h != null -> { flush(); add(TextBlock(BlockKind.Heading, h.groupValues[2], h.groupValues[1])) }
                row != null -> { flush(); add(TextBlock(BlockKind.ListRow, row.groupValues[2], row.groupValues[1])) }
                line.isBlank() -> flush()
                else -> lines.add(line)
            }
        }
    }
    flush()
}

private val inline = Regex("""(\*\*|__)(.+?)\1|`([^`]+)`|([*_])([^*_]+?)\4""")
internal fun styledText(value: String, codeBackground: Color) = buildAnnotatedString {
    var pos = 0
    for (m in inline.findAll(value)) {
        append(value.substring(pos, m.range.first))
        when {
            m.groups[2] != null -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(m.groupValues[2]) }
            m.groups[3] != null -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = codeBackground)) { append(m.groupValues[3]) }
            else -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(m.groupValues[5]) }
        }
        pos = m.range.last + 1
    }
    append(value.substring(pos))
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
    LaunchedEffect(copied) { if (copied) { delay(1300); copied = false } }
    TextButton(onClick = { copy(value); copied = true }) { Text(if (copied) "已复制" else "复制") }
}

@Composable
internal fun StudyTextBlocks(content: String, copy: (String) -> Unit) {
    val c = LocalNautilusColors.current
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        for (block in remember(content) { studyBlocks(content) }) {
            when (block.kind) {
                BlockKind.Code -> Column(Modifier.fillMaxWidth().background(c.surface, RoundedCornerShape(6.dp)).padding(10.dp)) {
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Text(block.label, Modifier.weight(1f), color = c.muted)
                        CopyAction(block.text, copy)
                    }
                    Text(block.text, color = c.ink, fontFamily = FontFamily.Monospace, fontSize = 14.sp)
                }
                else -> Row {
                    if (block.kind == BlockKind.ListRow) Text(if (block.label.first().isDigit()) "${block.label}  " else "•  ", color = c.blue)
                    val isTitle = block.kind == BlockKind.Heading
                    val slices = remember(block.text, c.surface) { textSlices(styledText(block.text, c.surface)) }
                    Column {
                        for (slice in slices) Text(slice, color = c.ink, fontSize = if (isTitle) 20.sp else 16.sp,
                            lineHeight = 25.sp, fontWeight = if (isTitle) FontWeight.Bold else FontWeight.Normal)
                    }
                }
            }
        }
    }
}
