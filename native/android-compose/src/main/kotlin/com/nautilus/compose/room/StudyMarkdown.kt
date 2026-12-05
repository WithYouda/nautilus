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
import org.commonmark.parser.Parser
import kotlinx.coroutines.flow.conflate

private val markdownParser = Parser.builder().extensions(listOf(TablesExtension.create(), StrikethroughExtension.create())).build()
internal data class Formula(val source: String, val block: Boolean)
internal data class StudyDocument(val root: Node, val expressions: Map<String,Formula>, val markers: Regex)
internal fun Node.children() = generateSequence(firstChild) { it.next }

// Tokenize fenced/inline code and escapes before recognizing math. Select a marker prefix
// absent from this document so literal model output can never alias another expression.
private val protected = Regex("""(?m)^ {0,3}(\x60{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^ {0,3}\1[\x60~]*[ \t]*(?=\n|$)|\z)|(\x60+)[\s\S]*?\2(?!\x60)|^ {4}[^\n]*|\\(?:\\|\x24)|\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<!\\)\$(?!\s)([^\n$]+?)(?<![\s\\])\$(?!\d)""")
private const val cjkPunctuation = "，。！？；：、（）［］【】「」『』《》〈〉“”‘’…—"
private val cjkStrong = Regex("""(?<=[\p{L}\p{N}_])(?=\*\*[$cjkPunctuation])|(?<=[$cjkPunctuation]\*\*)(?=[\p{L}\p{N}_])""")
private val spannedParser = Parser.builder().includeSourceSpans(org.commonmark.parser.IncludeSourceSpans.BLOCKS_AND_INLINES).build()

// CommonMark's own source spans also identify code nested in lists and quotes.
private fun fixStrongFlanking(source: String): String {
    if (!cjkStrong.containsMatchIn(source)) return source
    val preserve = BooleanArray(source.length)
    fun protect(node: Node) {
        if (node is Code || node is FencedCodeBlock || node is IndentedCodeBlock || node is HtmlBlock || node is HtmlInline) {
            for (span in node.sourceSpans) preserve.fill(true, span.inputIndex, span.inputIndex + span.length)
        } else node.children().forEach(::protect)
    }
    protect(spannedParser.parse(source))
    return cjkStrong.replace(source) { if (preserve[it.range.first]) "" else "\u200A" }
}

internal fun studyDocument(raw: String): StudyDocument {
    val source = cleanResponse(raw)
    var prefix = "\uE500"
    while (prefix in source) prefix += "\uE500"
    val expressions = mutableMapOf<String,Formula>()
    val safe = protected.replace(source) { hit ->
        val group = (3..6).firstOrNull { hit.groups[it] != null }
        if (group == null) hit.value else {
            val token = prefix + expressions.size + "\uE501"
            val block = group <= 4
            expressions[token] = Formula(hit.groupValues[group].trim(),block)
            if (block) "\n\n$token\n\n" else token
        }
    }
    return StudyDocument(markdownParser.parse(fixStrongFlanking(safe)),expressions, Regex(Regex.escape(prefix) + "\\d+\uE501"))
}

@Composable internal fun StudyMarkdown(message: RoomMessage, immersiveMode: Boolean = false, immediate: Boolean = false, copy: (String) -> Unit) {
    MarkdownContent(message.content, message, immersiveMode, immediate, copy)
}

@Composable internal fun ThoughtMarkdown(source: String) {
    val clipboard = LocalClipboard.current
    MarkdownContent(source, null) { clipboard.copyText("思考内容", it) }
}

@Composable private fun MarkdownContent(source: String, message: RoomMessage?, immersiveMode: Boolean = false, immediate: Boolean = false, copy: (String) -> Unit) {
    var document by remember { mutableStateOf(if (immediate) studyDocument(source) else null) }
    val latest by rememberUpdatedState(source)
    LaunchedEffect(Unit) {
        if (immediate) return@LaunchedEffect
        snapshotFlow { latest }.conflate().collect { snapshot ->
            document = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { studyDocument(snapshot) }
        }
    }
    val doc = document ?: return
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
            val code = node.literal.removeSuffix("\n")
            val artifact = remember(node, message?.status, message?.fields) {
                message?.let { publishedArtifact(it, node.info.orEmpty(), code) }
            }
            if (artifact == null) CodeCard(code, node.info.orEmpty(), copy)
            else ArtifactSandboxView(artifact, LocalClipboard.current, immersiveMode = immersiveMode)
        }
        is IndentedCodeBlock -> CodeCard(node.literal.removeSuffix("\n"), "", copy)
        is org.commonmark.node.Paragraph, is Heading -> {
            val only = node.firstChild?.takeIf { it.next == null }
            val formula = (only as? Literal)?.let { doc.expressions[it.literal] }
            if (only is Image) ZoomableImage(only.destination,only.children().filterIsInstance<Literal>().joinToString("") { it.literal },
                Modifier.fillMaxWidth().heightIn(min = 96.dp,max = 360.dp))
            else if (formula?.block == true) {
                val box = mathBox(formula, if (thought) 15.sp else 19.sp)
                Box(Modifier.fillMaxWidth().background(c.surface,RoundedCornerShape(6.dp)).padding(10.dp)
                    .horizontalScroll(rememberScrollState()), contentAlignment = Alignment.Center) {
                    FormulaCanvas(box,formula.source)
                }
            } else InlineMarkdown(node,doc,when {
                node is Heading && !thought -> (reading.sizeSp + (7 - node.level) * 1.6f).sp
                else -> proseSize.sp
            },node is Heading,thought)
        }
        is ThematicBreak -> HorizontalDivider(color = c.line)
        is BlockQuote -> Row(Modifier.height(IntrinsicSize.Min)) {
            Spacer(Modifier.fillMaxHeight().width(3.dp).background(c.blue))
            Column(Modifier.padding(start = 10.dp)) { node.children().forEach { MarkdownBlock(it,doc,message,immersiveMode,copy) } }
        }
        is ListBlock -> Column {
            node.children().forEachIndexed { i, item ->
                Row {
                    Text(if (node is OrderedList) "%d%s".format(node.markerStartNumber + i, node.markerDelimiter) else "•",
                        Modifier.padding(end = 6.dp),color = c.blue, fontFamily = reading.fontFamily,
                        fontSize = proseSize.sp, letterSpacing = reading.trackSp.sp, lineHeight = proseLine)
                    Column { item.children().forEach { MarkdownBlock(it,doc,message,immersiveMode,copy) } }
                }
            }
        }
        is TableBlock -> Column(Modifier.horizontalScroll(rememberScrollState()).border(1.dp,c.line)) {
            node.children().forEach { section -> section.children().forEach { row ->
                Row(Modifier.height(IntrinsicSize.Min).background(if (section is TableHead) c.surface else c.card)) {
                    row.children().forEach { cell ->
                        Box(Modifier.width(140.dp).fillMaxHeight().border(.5.dp,c.line).padding(8.dp)) {
                            InlineMarkdown(cell,doc,(reading.sizeSp * .875f).coerceIn(12.5f, 18f).sp,section is TableHead,thought)
                        }
                    }
                }
            } }
        }
        is HtmlBlock -> Text(node.literal,color = c.ink, fontFamily = reading.fontFamily, fontSize = proseSize.sp,
            lineHeight = proseLine, letterSpacing = reading.trackSp.sp)
    }
}

@Composable private fun mathBox(formula: Formula, font: TextUnit): MathBox {
    val px = with(LocalDensity.current) { font.toPx() }; val ink = LocalNautilusColors.current.ink.toArgb()
    return remember(formula,px,ink) { layoutFormula(parseFormula(formula.source),px,ink) }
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

@Composable private fun InlineMarkdown(node: Node, doc: StudyDocument, size: TextUnit, strong: Boolean, thought: Boolean) {
    val c = LocalNautilusColors.current; val browser = LocalBrowser.current
    val (text,objects) = remember(node,c,browser,thought) {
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
    for (slice in remember(text) { textSlices(text) }) Text(slice,inlineContent = inline,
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
