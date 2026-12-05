package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.InlineTextContent
import androidx.compose.foundation.text.appendInlineContent
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.semantics.*
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.*
import androidx.compose.ui.text.font.*
import androidx.compose.ui.text.style.*
import androidx.compose.ui.unit.*
import com.nautilus.compose.LocalClipboard
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.media.*
import com.nautilus.compose.theme.LocalStudyReadingStyle
import com.nautilus.compose.theme.LocalNautilusColors
import org.commonmark.node.*
import androidx.compose.material3.Text
import org.commonmark.node.Text as Literal
import org.commonmark.ext.gfm.tables.*
import org.commonmark.ext.gfm.strikethrough.*
import kotlinx.coroutines.flow.conflate

@Composable internal fun StudyMarkdown(message: RoomMessage, immersiveMode: Boolean = false, immediate: Boolean = false, copy: (String) -> Unit) {
    MarkdownContent(message.content, message, immersiveMode, immediate || message.status != "streaming", copy)
}

@Composable internal fun ThoughtMarkdown(source: String) {
    val clipboard = LocalClipboard.current
    MarkdownContent(source, null) { clipboard.copyText("思考内容", it) }
}

@Composable private fun MarkdownContent(source: String, message: RoomMessage?, immersiveMode: Boolean = false, immediate: Boolean = false, copy: (String) -> Unit) {
    val doc = if (immediate) remember(source) { cachedStudyDocument(source) } else {
        var document by remember(message?.id) { mutableStateOf<StudyDocument?>(null) }
        val latest by rememberUpdatedState(source)
        LaunchedEffect(message?.id) {
            snapshotFlow { latest }.conflate().collect { snapshot ->
                document = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { studyDocument(snapshot) }
            }
        }
        document ?: return
    }
    Column(verticalArrangement = Arrangement.spacedBy(if (message == null) 6.dp else 7.dp)) {
        doc.root.children().forEach { MarkdownBlock(it,doc,message,immersiveMode,copy) }
    }
}

internal fun publishedArtifact(message: RoomMessage, language: String, code: String): InteractiveArtifact? {
    if (message.role != "assistant" || message.status != "complete") return null
    val definition = message.fields.rows("interactive").firstOrNull { it.stringOrNull("code") == code.trim() } ?: return null
    val published = definition.obj("spec") ?: return null
    return parseInteractiveArtifactBlock(language, code)?.takeIf { it.spec == published }
}

@Composable private fun MarkdownBlock(node: Node, doc: StudyDocument, message: RoomMessage?, immersiveMode: Boolean, copy: (String) -> Unit) {
    val c = LocalNautilusColors.current
    val thought = message == null
    val reading = LocalStudyReadingStyle.current
    val proseSize = if (thought) (reading.sizeSp * .84f).coerceIn(12.5f, 16f) else reading.sizeSp
    val proseLine = (proseSize * if (thought) 1.65f else reading.leading).sp
    when (node) {
        is FencedCodeBlock -> {
            val formula = node.displayFormula()
            if (formula != null) BlockFormula(formula, thought) else {
                val code = node.literal.removeSuffix("\n")
                val artifact = remember(node, message?.status, message?.fields) {
                    message?.let { publishedArtifact(it, node.info.orEmpty(), code) }
                }
                if (artifact == null) CodeCard(code, node.info.orEmpty(), copy)
                else ArtifactSandboxView(artifact, LocalClipboard.current, immersiveMode = immersiveMode)
            }
        }
        is IndentedCodeBlock -> CodeCard(node.literal.removeSuffix("\n"), "", copy)
        is org.commonmark.node.Paragraph, is Heading -> {
            val only = node.firstChild?.takeIf { it.next == null }
            val formula = (only as? Literal)?.let { doc.expressions[it.literal] }
            if (only is Image) ZoomableImage(only.destination,only.children().filterIsInstance<Literal>().joinToString("") { it.literal },
                Modifier.fillMaxWidth().heightIn(min = 96.dp,max = 360.dp))
            else if (formula?.block == true) BlockFormula(formula, thought)
            else InlineMarkdown(node,doc,when {
                node is Heading && !thought -> (reading.sizeSp + (7 - node.level) * 1.6f).sp
                else -> proseSize.sp
            },node is Heading,thought)
        }
        is ThematicBreak -> HorizontalDivider(color = c.line)
        is BlockQuote -> Row(Modifier.height(IntrinsicSize.Min)) {
            Spacer(Modifier.fillMaxHeight().width(3.dp).background(c.blue))
            Column(Modifier.padding(start = 10.dp)) { node.children().forEach { MarkdownBlock(it,doc,message,immersiveMode,copy) } }
        }
        is ListBlock -> Column(verticalArrangement = Arrangement.spacedBy(if (node.isTight) 3.dp else 7.dp)) {
            val depth = remember(node) { generateSequence(node.parent) { it.parent }.count { it is ListBlock } }
            node.children().forEachIndexed { index, item ->
                val task = item.firstChild as? TaskMarker
                Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    if (task != null) {
                        val shape = RoundedCornerShape(3.dp)
                        val lineHeight = with(LocalDensity.current) { proseLine.toDp() }
                        Box(Modifier.width(15.dp).height(lineHeight), contentAlignment = Alignment.CenterStart) {
                            Box(Modifier.size(14.dp).border(1.5.dp, c.blue, shape)
                                .background(if (task.checked) c.blue else Color.Transparent, shape)
                                .semantics {
                                    role = Role.Checkbox
                                    toggleableState = if (task.checked) androidx.compose.ui.state.ToggleableState.On
                                        else androidx.compose.ui.state.ToggleableState.Off
                                    disabled()
                                }, contentAlignment = Alignment.Center) {
                                if (task.checked) Icon(StudyIcons.Check, null, Modifier.size(12.dp), tint = c.bg)
                            }
                        }
                    } else {
                        val marker = when {
                            node is OrderedList -> "${node.markerStartNumber + index}${node.markerDelimiter}"
                            depth % 3 == 0 -> "•"
                            depth % 3 == 1 -> "◦"
                            else -> "▪"
                        }
                        Text(marker, Modifier.widthIn(min = 13.dp), color = c.blue, fontFamily = reading.fontFamily,
                            fontWeight = FontWeight.SemiBold, fontSize = proseSize.sp, textAlign = TextAlign.End,
                            letterSpacing = reading.trackSp.sp, lineHeight = proseLine)
                    }
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        item.children().filterNot { it is TaskMarker }.forEach { MarkdownBlock(it,doc,message,immersiveMode,copy) }
                    }
                }
            }
        }
        is TableBlock -> MarkdownTable(node, doc, thought)
        is HtmlBlock -> Text(node.literal,color = c.ink, fontFamily = reading.fontFamily, fontSize = proseSize.sp,
            lineHeight = proseLine, letterSpacing = reading.trackSp.sp)
    }
}

@Composable private fun BlockFormula(formula: Formula, thought: Boolean) {
    val c = LocalNautilusColors.current
    val box = mathBox(formula, if (thought) 15.sp else 19.sp)
    val shape = RoundedCornerShape(8.dp)
    BoxWithConstraints(Modifier.fillMaxWidth().background(c.surface, shape).border(1.dp, c.line, shape)
        .padding(horizontal = 12.dp, vertical = 11.dp)) {
        val available = maxWidth
        Box(Modifier.horizontalScroll(rememberScrollState())) {
            Box(Modifier.widthIn(min = available), contentAlignment = Alignment.Center) { FormulaCanvas(box, formula.source) }
        }
    }
}

@Composable private fun MarkdownTable(table: TableBlock, doc: StudyDocument, thought: Boolean) {
    val c = LocalNautilusColors.current
    val reading = LocalStudyReadingStyle.current
    val size = (reading.sizeSp * .875f).coerceIn(12.5f, 18f).sp
    val rows = remember(table) {
        table.children().flatMap { section -> section.children().map { row ->
            row.children().filterIsInstance<TableCell>().toList()
        } }.toList()
    }
    val measure = rememberTextMeasurer()
    val density = LocalDensity.current
    val preferred = remember(doc, rows, size, reading, measure, density) {
        val widths = MutableList(rows.maxOfOrNull { it.size } ?: 0) { 58.dp }
        rows.forEach { row -> row.forEachIndexed { column, cell ->
            val style = TextStyle(fontFamily = reading.fontFamily, fontSize = size,
                letterSpacing = reading.trackSp.sp, fontWeight = if (cell.isHeader) FontWeight.Bold else FontWeight.Normal)
            val plain = buildString {
                fun visit(node: Node) {
                    when (node) {
                        is Literal -> append(doc.markers.replace(node.literal) { doc.expressions.getValue(it.value).source })
                        is Code -> append(node.literal)
                        is HardLineBreak, is SoftLineBreak -> append('\n')
                        is Image -> append("图片")
                        else -> node.children().forEach(::visit)
                    }
                }
                visit(cell)
            }
            // Cells wrap long prose. Measuring a bounded sample avoids a wide offscreen text layout for it.
            val px = measure.measure(plain.take(120), style = style, softWrap = false).size.width
            val desired = with(density) { px.toDp() } + 16.dp
            widths[column] = maxOf(widths[column], minOf(260.dp, desired))
        } }
        widths
    }
    if (preferred.isEmpty()) return
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val available = maxWidth
        val widths = remember(preferred, available) {
            val minimum = 58.dp
            val natural = preferred.sumOf { it.value.toDouble() }.toFloat().dp
            val floor = minimum * preferred.size
            when {
                available <= floor -> List(preferred.size) { minimum }
                available >= natural -> preferred.map { it + (available - natural) / preferred.size }
                else -> preferred.map { minimum + (it - minimum) * ((available - floor) / (natural - floor)) }
            }
        }
        Column(Modifier.horizontalScroll(rememberScrollState())) {
            rows.forEach { row ->
                Row(Modifier.height(IntrinsicSize.Min).background(if (row.firstOrNull()?.isHeader == true) c.surface else c.card)) {
                    row.forEachIndexed { index, cell ->
                        val align = when (cell.alignment) {
                            TableCell.Alignment.CENTER -> TextAlign.Center
                            TableCell.Alignment.RIGHT -> TextAlign.End
                            else -> TextAlign.Start
                        }
                        Column(Modifier.width(widths[index]).fillMaxHeight().border(.5.dp,c.line)
                            .padding(horizontal = 8.dp, vertical = 6.dp)) {
                            InlineMarkdown(cell, doc, size, cell.isHeader, thought, align)
                        }
                    }
                }
            }
        }
    }
}

@Composable private fun mathBox(formula: Formula, font: TextUnit): MathBox {
    val px = with(LocalDensity.current) { font.toPx() }; val ink = LocalNautilusColors.current.ink.toArgb()
    return remember(formula,px,ink) { layoutFormula(parseFormula(formula.source),px,ink, display = formula.block) }
}

@Composable private fun FormulaCanvas(box: MathBox, label: String) {
    val density = LocalDensity.current
    Canvas(Modifier.size(with(density){ box.width.toDp() },with(density){ (box.above+box.below).toDp() })
        .semantics { contentDescription = label }) { drawIntoCanvas { box.draw(it.nativeCanvas,0f,box.above) } }
}

private sealed interface InlineObject {
    data class Math(val expr: Formula) : InlineObject
    data class Photo(val image: Image) : InlineObject
}

@Composable private fun InlineMarkdown(node: Node, doc: StudyDocument, size: TextUnit, strong: Boolean, thought: Boolean, align: TextAlign? = null) {
    val c = LocalNautilusColors.current; val browser = LocalBrowser.current
    val (text,objects) = remember(node,doc,c,browser,thought) {
        val objects = mutableMapOf<String,InlineObject>()
        val text = buildAnnotatedString {
            fun obj(value: InlineObject, label: String) {
                val key = objects.size.toString(); objects[key] = value
                appendInlineContent(key,label.ifEmpty { "图片" })
            }
            fun visit(n: Node) {
                when(n) {
                    is Literal -> {
                        var start = 0
                        for (match in doc.markers.findAll(n.literal)) {
                            append(n.literal.substring(start,match.range.first))
                            val f = doc.expressions.getValue(match.value)
                            obj(InlineObject.Math(f),"\uFFFC")
                            start = match.range.last+1
                        }
                        append(n.literal.substring(start))
                    }
                    is Image -> obj(InlineObject.Photo(n),"\uFFFC")
                    is SoftLineBreak -> append(" ")
                    is HardLineBreak -> append("\n")
                    is Code -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = c.surface,
                        color = if (thought) c.blue else Color.Unspecified, fontSize = if (thought) 12.sp else TextUnit.Unspecified)) { append(n.literal) }
                    is HtmlInline -> append(n.literal)
                    is Link -> withLink(LinkAnnotation.Clickable(n.destination,
                        TextLinkStyles(SpanStyle(color = c.blue,textDecoration = TextDecoration.Underline)), { browser.openExternal(n.destination) })) {
                        n.children().forEach(::visit)
                    }
                    else -> withStyle(when(n) {
                        is InlineHtmlStyle -> when (n.tag) {
                            "sup", "sub" -> SpanStyle(fontSize = .75.em,
                                baselineShift = if (n.tag == "sup") BaselineShift.Superscript else BaselineShift.Subscript)
                            "b", "strong" -> SpanStyle(fontWeight = FontWeight.Bold, color = c.ink)
                            "i", "em" -> SpanStyle(fontStyle = FontStyle.Italic)
                            "u" -> SpanStyle(textDecoration = TextDecoration.Underline)
                            "del", "s" -> SpanStyle(textDecoration = TextDecoration.LineThrough)
                            else -> SpanStyle()
                        }
                        is StrongEmphasis -> SpanStyle(fontWeight = FontWeight.Bold, color = c.ink)
                        is Emphasis -> SpanStyle(fontStyle = FontStyle.Italic)
                        is Strikethrough -> SpanStyle(textDecoration = TextDecoration.LineThrough)
                        else -> SpanStyle()
                    }) { n.children().forEach(::visit) }
                }
            }
            node.children().forEach(::visit)
        }
        text to objects
    }
    val inline = mutableMapOf<String,InlineTextContent>()
    for ((key,obj) in objects) when (obj) {
        is InlineObject.Math -> {
            val b = mathBox(obj.expr,size)
            val placeholder = with(LocalDensity.current) { Placeholder(b.width.coerceAtLeast(1f).toSp(),(b.above+b.below).toSp(),PlaceholderVerticalAlign.TextCenter) }
            inline[key] = InlineTextContent(placeholder) { FormulaCanvas(b,obj.expr.source) }
        }
        is InlineObject.Photo -> inline[key] = InlineTextContent(Placeholder(8.em,5.em,PlaceholderVerticalAlign.Center)) {
            ZoomableImage(obj.image.destination,obj.image.children().filterIsInstance<Literal>().joinToString("") { it.literal },Modifier.fillMaxSize())
        }
    }
    val reading = LocalStudyReadingStyle.current
    for (slice in remember(text) { textSlices(text) }) Text(slice, modifier = if (align != null) Modifier.fillMaxWidth() else Modifier, textAlign = align, inlineContent = inline,
        color = if (thought) c.inkSecondary else c.ink,fontSize = size,
        fontFamily = reading.fontFamily, letterSpacing = reading.trackSp.sp,
        fontWeight = if (strong) FontWeight.Bold else FontWeight.Normal,lineHeight = size * if (thought) 1.65f else reading.leading)
}

private val syntax = Regex("""(?m)//[^\n]*|#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:val|var|fun|class|import|return|def|if|else|for|while|function|const|let|true|false|null|from|public|private|new)\b""")
@Composable private fun CodeCard(code: String, language: String, copy: (String) -> Unit) {
    val c = LocalNautilusColors.current
    Column(Modifier.fillMaxWidth().background(c.surface,RoundedCornerShape(6.dp)).padding(10.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(language.ifBlank { "代码" },Modifier.weight(1f),fontSize = 12.sp,color = c.muted)
            CopyAction(code,copy)
        }
        val styled = remember(code,c) { buildAnnotatedString {
            append(code)
            for (m in syntax.findAll(code)) addStyle(SpanStyle(color = when(m.value.first()) {
                '#','/' -> c.muted
                '"','\'' -> c.red
                else -> c.blue
            }),m.range.first,m.range.last+1)
        } }
        Text(styled,Modifier.horizontalScroll(rememberScrollState()),fontFamily = FontFamily.Monospace,
            color = c.ink,fontSize = 14.sp,softWrap = false)
    }
}
