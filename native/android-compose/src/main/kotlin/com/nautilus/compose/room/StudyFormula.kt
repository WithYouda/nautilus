package com.nautilus.compose.room

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Rect
import android.graphics.Typeface
import kotlin.math.max

// Positions are relative to the mathematical baseline. A row can be drawn at any canvas origin.
internal class MathBox(
    val width: Float, val above: Float, val below: Float,
    val draw: (Canvas, Float, Float) -> Unit
)

internal fun layoutFormula(expr: MathExpr, size: Float, color: Int, display: Boolean = false): MathBox =
    FormulaLayout(size, size, color, display).box(expr)

internal fun MathExpr.Script.stacked(display: Boolean): Boolean = limits ?: when (base) {
    is MathExpr.Operator -> display && base.displayLimits
    is MathExpr.Accent -> base.kind == "overbrace" || base.kind == "underbrace"
    else -> false
}

private val zeroBox = MathBox(0f, 0f, 0f) { _, _, _ -> }
private val MathBox.height get() = above + below

private fun hstack(parts: List<MathBox>): MathBox {
    val width = parts.sumOf { it.width.toDouble() }.toFloat().coerceAtLeast(0f)
    return MathBox(width, parts.maxOfOrNull { it.above } ?: 0f, parts.maxOfOrNull { it.below } ?: 0f) { c, x, y ->
        var left = x
        for (b in parts) { b.draw(c, left, y); left += b.width }
    }
}

private data class FormulaLayout(
    val rootSize: Float, val size: Float, val color: Int, val display: Boolean,
    val font: String? = null
) {
    private val gap = size * .13f
    private val axis = size * .25f
    private val paint by lazy(LazyThreadSafetyMode.NONE) {
        val family = when (font) {
            "mathsf", "textsf" -> "sans-serif"
            "mathtt", "texttt" -> "monospace"
            else -> "serif"
        }
        val face = when (font) {
            "mathbf", "textbf" -> Typeface.BOLD
            "mathit", "textit" -> Typeface.ITALIC
            "boldsymbol", "bm" -> Typeface.BOLD_ITALIC
            else -> Typeface.NORMAL
        }
        Paint(Paint.ANTI_ALIAS_FLAG or Paint.SUBPIXEL_TEXT_FLAG).also {
            it.color = color
            it.textSize = size
            it.typeface = Typeface.create(family, face)
            it.strokeWidth = (size * .05f).coerceAtLeast(.8f)
        }
    }

    private val stroke by lazy(LazyThreadSafetyMode.NONE) {
        Paint(paint).apply {
            style = Paint.Style.STROKE
            strokeJoin = Paint.Join.ROUND
            strokeCap = Paint.Cap.ROUND
        }
    }

    private fun child(factor: Float) = copy(size = max(size * factor, rootSize * .45f), display = false)
    private val script by lazy(LazyThreadSafetyMode.NONE) { child(.7f) }

    private fun styled(change: MathStyleChange): FormulaLayout {
        val newSize = when (change.mode) {
            "scriptstyle" -> rootSize * .7f
            "scriptscriptstyle" -> rootSize * .5f
            "textstyle", "displaystyle" -> rootSize
            else -> size
        }
        val newDisplay = change.mode?.let { it == "displaystyle" } ?: display
        val newColor = change.color?.let(::formulaColor) ?: color
        return copy(size = newSize, display = newDisplay, color = newColor, font = change.font ?: font)
    }

    fun box(expr: MathExpr): MathBox = when (expr) {
        is MathExpr.Glyph -> glyph(expr.text)
        is MathExpr.Row -> row(expr)
        is MathExpr.Space -> MathBox(size * expr.em, 0f, 0f) { _, _, _ -> }
        is MathExpr.Style -> expr.body?.let { styled(expr.change).box(it) } ?: zeroBox
        is MathExpr.Operator -> {
            val op = if (display && expr.enlarge) copy(size = size * 1.38f) else this
            op.textBox(expr.text, op.paint)
        }
        is MathExpr.Fraction -> fraction(expr)
        is MathExpr.Radical -> radical(expr)
        is MathExpr.Script -> scripts(expr)
        is MathExpr.Fence -> {
            // Middle delimiters share the height of the content on both sides.
            val body = if (expr.body is MathExpr.Row) row(expr.body) else box(expr.body)
            fenced(body, expr.left, expr.right)
        }
        is MathExpr.Delimiter -> {
            val height = size * (expr.scale ?: 1f)
            fenceGlyph(expr.symbol, height / 2 + axis, height / 2 - axis)
        }
        is MathExpr.Matrix -> matrix(expr)
        is MathExpr.Accent -> accent(expr)
    }

    private fun row(expr: MathExpr.Row): MathBox {
        var current = this
        val middles = mutableListOf<Pair<Int, MathExpr.Delimiter>>()
        val parts = mutableListOf<MathBox>()
        for (item in expr.items) {
            if (item is MathExpr.Style && item.body == null) current = current.styled(item.change)
            else if (item is MathExpr.Delimiter && item.scale == null) {
                middles += parts.size to item
                parts += zeroBox
            } else parts += current.box(item)
        }
        if (middles.isNotEmpty()) {
            val above = max(parts.maxOf { it.above }, size * .75f)
            val below = max(parts.maxOf { it.below }, size * .25f)
            for ((i, middle) in middles) parts[i] = fenceGlyph(middle.symbol, above, below)
        }
        return hstack(parts)
    }

    private fun textBox(text: String, ink: Paint): MathBox {
        if (text.isEmpty()) return zeroBox
        val width = ink.measureText(text)
        return MathBox(width, -ink.ascent(), ink.descent()) { c, x, y -> c.drawText(text, x, y, ink) }
    }

    private fun glyph(raw: String): MathBox {
        if (font?.startsWith("text") == true || font == "mbox") return textBox(raw, paint)
        val value = mathAlphabet(raw, font)
        val spaced = buildString {
            for ((i, ch) in value.withIndex()) {
                if (ch in relationSigns || (ch in binarySigns && i != 0)) append('\u2009')
                append(if (ch == '-') '−' else ch)
                if (ch in relationSigns || (ch in binarySigns && i != 0) || ch == ',') append('\u2009')
            }
        }
        if (font != null && font != "mathnormal") return textBox(spaced, paint)
        val runs = mutableListOf<MathBox>()
        var start = 0
        fun variable(c: Char) = c in 'a'..'z' || c in 'A'..'Z' || c in 'α'..'ω'
        for (end in 1..spaced.length) {
            if (end == spaced.length || variable(spaced[start]) != variable(spaced[end])) {
                val ink = if (variable(spaced[start])) italicPaint else paint
                runs += textBox(spaced.substring(start, end), ink)
                start = end
            }
        }
        return hstack(runs)
    }

    private val italicPaint by lazy(LazyThreadSafetyMode.NONE) {
        Paint(paint).apply { typeface = Typeface.create("serif", Typeface.ITALIC) }
    }

    private fun fraction(expr: MathExpr.Fraction): MathBox {
        val inner = child(if (display) 1f else .80f)
        val a = inner.box(expr.top)
        val b = inner.box(expr.bottom)
        val width = max(a.width, b.width) + 3 * gap
        val clearance = if (display) gap * 1.4f else gap
        val upper = -axis - clearance - a.below
        val lower = -axis + clearance + b.above
        return MathBox(width, a.above - upper, max(0f, lower + b.below)) { c, x, y ->
            a.draw(c, x + (width - a.width) / 2, y + upper)
            if (expr.rule) c.drawLine(x + gap / 2, y - axis, x + width - gap / 2, y - axis, paint)
            b.draw(c, x + (width - b.width) / 2, y + lower)
        }
    }

    private fun radical(expr: MathExpr.Radical): MathBox {
        val body = box(expr.value)
        val index = expr.index?.let { child(.53f).box(it) }
        val inset = max(0f, (index?.width ?: 0f) - size * .20f)
        val hook = size * .85f
        val top = -max(body.above, size * .48f) - gap
        val bottom = max(body.below * .85f, size * .05f)
        val indexY = top * .58f - (index?.below ?: 0f)
        val line = Path().apply {
            moveTo(inset, -size * .23f)
            lineTo(inset + hook * .22f, -size * .30f)
            lineTo(inset + hook * .43f, bottom)
            lineTo(inset + hook, top)
            lineTo(inset + hook + body.width + gap, top)
        }
        return MathBox(inset + hook + body.width + gap, max(-top + gap / 3, (index?.above ?: 0f) - indexY), max(body.below, bottom + gap / 3)) { c, x, y ->
            c.save()
            c.translate(x, y)
            c.drawPath(line, stroke)
            index?.draw?.invoke(c, inset + hook * .25f - index.width, indexY)
            body.draw(c, inset + hook + gap / 2, 0f)
            c.restore()
        }
    }

    private fun scripts(expr: MathExpr.Script): MathBox {
        val base = box(expr.base)
        val up = expr.upper?.let { script.box(it) }
        val down = expr.lower?.let { script.box(it) }
        val stacked = expr.stacked(display)
        val rise = if (stacked) base.above + gap + (up?.below ?: 0f)
            else max(size * .47f, base.above * .65f)
        var drop = if (stacked) base.below + gap + (down?.above ?: 0f)
            else max(size * .32f, base.below + (down?.above ?: 0f) * .26f)
        if (up != null && down != null) drop = max(drop, -rise + up.below + gap + down.above)
        val scriptWidth = max(up?.width ?: 0f, down?.width ?: 0f)
        val width = if (stacked) max(base.width, scriptWidth) else base.width + scriptWidth
        fun left(b: MathBox) = if (stacked) (width - b.width) / 2 else base.width
        return MathBox(width, max(base.above, up?.let { rise + it.above } ?: 0f),
            max(base.below, down?.let { drop + it.below } ?: 0f)) { c, x, y ->
            base.draw(c, if (stacked) x + (width - base.width) / 2 else x, y)
            up?.draw?.invoke(c, x + left(up), y - rise)
            down?.draw?.invoke(c, x + left(down), y + drop)
        }
    }

    private fun fenced(body: MathBox, left: String, right: String): MathBox {
        if (left.isEmpty() && right.isEmpty()) return body
        val above = max(body.above, size * .73f)
        val below = max(body.below, size * .23f)
        return hstack(listOf(fenceGlyph(left, above, below), body, fenceGlyph(right, above, below)))
    }

    private fun fenceGlyph(symbol: String, above: Float, below: Float): MathBox {
        if (symbol.isEmpty()) return zeroBox
        val bounds = Rect()
        paint.getTextBounds(symbol, 0, symbol.length, bounds)
        if (bounds.height() <= 0) return textBox(symbol, paint)
        val stretch = (above + below) / bounds.height()
        val wide = (1f + (stretch - 1f) * .12f).coerceIn(1f, 1.65f)
        val width = bounds.width() * wide + gap
        return MathBox(width, above, below) { c, x, y ->
            c.save()
            c.translate(x + gap / 2, y - above)
            c.scale(wide, stretch)
            c.drawText(symbol, -bounds.left.toFloat(), -bounds.top.toFloat(), paint)
            c.restore()
        }
    }

    private fun matrix(expr: MathExpr.Matrix): MathBox {
        val inner = if (expr.small) child(.73f) else this
        val rows = expr.rows.map { r -> r.map { inner.box(it) } }
        val count = rows.maxOfOrNull { it.size } ?: 0
        val widths = List(count) { i -> rows.maxOf { it.getOrNull(i)?.width ?: 0f } }
        val starts = FloatArray(count)
        val preamble = expr.columns.filter { it != '|' }
        val verticals = mutableListOf<Int>()
        var column = 0
        for (c in expr.columns) if (c == '|') verticals += column else column++
        fun alignment(i: Int) = if (expr.aligned) (if (i % 2 == 0) 'r' else 'l')
            else preamble.getOrNull(i) ?: preamble.lastOrNull() ?: 'c'
        fun separation(i: Int): Float = when {
            expr.aligned -> if (i % 2 == 0) 0f else size
            expr.small -> size * .32f
            else -> size * .6f
        }
        var width = if (0 in verticals) gap else 0f
        for (i in widths.indices) {
            starts[i] = width
            width += widths[i]
            if (i < widths.lastIndex) width += separation(i)
        }
        if (count in verticals) width += gap
        val offsets = rows.map { r -> r.mapIndexed { i, b ->
            starts[i] + when (alignment(i)) {
                'l' -> 0f
                'r' -> widths[i] - b.width
                else -> (widths[i] - b.width) / 2
            }
        } }
        var height = if (0 in expr.rowRules) gap else 0f
        val baselines = FloatArray(rows.size)
        val rowTops = FloatArray(rows.size + 1)
        for ((i, r) in rows.withIndex()) {
            rowTops[i] = if (i == 0) 0f else height - gap / 2
            height += max(r.maxOfOrNull { it.above } ?: 0f, inner.size * .7f)
            baselines[i] = height
            height += max(r.maxOfOrNull { it.below } ?: 0f, inner.size * .18f)
            if (i != rows.lastIndex) {
                height += (gap * 1.5f + size * (expr.rowPadding[i] ?: 0f)).coerceAtLeast(0f)
            }
        }
        if (rows.size in expr.rowRules) height += gap
        rowTops[rows.size] = height
        val above = height / 2 + axis
        val innerBox = MathBox(width, above, max(0f, height - above)) { c, x, y ->
            val top = y - above
            for (i in rows.indices) for ((j, b) in rows[i].withIndex()) {
                b.draw(c, x + offsets[i][j], top + baselines[i])
            }
            for (i in expr.rowRules) if (i in rowTops.indices) {
                val lineY = (top + rowTops[i]).coerceIn(top + stroke.strokeWidth / 2, top + max(stroke.strokeWidth / 2, height - stroke.strokeWidth / 2))
                c.drawLine(x, lineY, x + width, lineY, stroke)
            }
            for (i in verticals) {
                val lineX = when (i) {
                    0 -> x + gap / 2
                    in 1 until count -> x + starts[i] - separation(i - 1) / 2
                    else -> x + width - gap / 2
                }
                c.drawLine(lineX, top, lineX, top + height, stroke)
            }
        }
        return fenced(innerBox, expr.delimiters.first, expr.delimiters.second)
    }

    private fun accent(expr: MathExpr.Accent): MathBox {
        val body = box(expr.body)
        val kind = expr.kind
        if (kind == "boxed" || kind == "cancel") {
            val pad = if (kind == "boxed") gap else 0f
            val width = body.width + 2 * pad
            val above = body.above + pad
            val below = body.below + pad
            return MathBox(width, above, below) { c, x, y ->
                body.draw(c, x + pad, y)
                if (kind == "cancel") c.drawLine(x, y + below, x + width, y - above, stroke)
                else c.drawRect(x + pad / 3, y - above + pad / 3, x + width - pad / 3, y + below - pad / 3, stroke)
            }
        }

        val under = kind.startsWith("under")
        val wide = under || kind.startsWith("over") || kind.startsWith("wide")
        val span = if (wide) max(body.width, size * .38f) else (body.width * .8f).coerceIn(size * .24f, size * .72f)
        val width = max(span, body.width)
        val center = span / 2
        val h = when (kind) {
            "bar", "overline", "underline" -> stroke.strokeWidth
            "underbrace", "overbrace" -> size * .24f
            else -> size * .19f
        }
        val line = Path()
        val dots = when (kind) { "dot" -> 1; "ddot" -> 2; "dddot" -> 3; "ddddot" -> 4; else -> 0 }
        when (kind) {
            "hat", "widehat", "check" -> {
                val tip = if (kind == "check") h else 0f
                line.moveTo(0f, h - tip); line.lineTo(center, tip); line.lineTo(span, h - tip)
            }
            "tilde", "widetilde" -> {
                line.moveTo(0f, h * .8f)
                line.cubicTo(span * .30f, -h, span * .68f, 2f * h, span, h * .14f)
            }
            "breve" -> {
                line.moveTo(0f, 0f); line.cubicTo(center * .3f, h * 1.3f, span - center * .3f, h * 1.3f, span, 0f)
            }
            "acute", "grave" -> {
                val delta = if (kind == "acute") h else -h
                line.moveTo(center - delta / 2, h); line.lineTo(center + delta / 2, 0f)
            }
            "overbrace", "underbrace" -> {
                fun y(v: Float) = if (under) h - v else v
                line.moveTo(0f, y(h))
                line.cubicTo(span * .02f, y(h * .3f), span * .08f, y(h * .55f), span * .25f, y(h * .55f))
                line.cubicTo(span * .44f, y(h * .55f), span * .47f, y(h * .55f), center, y(0f))
                line.cubicTo(span * .53f, y(h * .55f), span * .56f, y(h * .55f), span * .75f, y(h * .55f))
                line.cubicTo(span * .92f, y(h * .55f), span * .98f, y(h * .3f), span, y(h))
            }
            "mathring" -> line.addCircle(center, h / 2, h * .4f, Path.Direction.CW)
            else -> if (dots == 0) {
                line.moveTo(0f, h / 2); line.lineTo(span, h / 2)
                if (kind == "vec" || "rightarrow" in kind) {
                    line.moveTo(span - h, 0f); line.lineTo(span, h / 2); line.lineTo(span - h, h)
                }
                if ("leftarrow" in kind || "leftrightarrow" in kind) {
                    line.moveTo(h, 0f); line.lineTo(0f, h / 2); line.lineTo(h, h)
                }
            }
        }
        val radius = size * .056f
        val advance = minOf(radius * 3.1f, span / max(1, dots))
        val extra = h + gap
        return MathBox(width, body.above + if (under) 0f else extra, body.below + if (under) extra else 0f) { c, x, y ->
            body.draw(c, x + (width - body.width) / 2, y)
            c.save()
            c.translate(x + (width - span) / 2, if (under) y + body.below + gap / 2 else y - body.above - extra + gap / 2)
            if (dots > 0) for (i in 0 until dots) c.drawCircle(center + advance * (i - (dots - 1) / 2f), h / 2, radius, paint)
            else c.drawPath(line, stroke)
            c.restore()
        }
    }
}

private const val binarySigns = "+-±∓×÷∪∩⊕⊗⋅·∖∧∨"
private const val relationSigns = "=<>≤≥≠≈≡∼≃≅≪≫∈∉∋⊂⊃⊆⊇⊥∥∝→←↔⇒⇐⇔"

private fun formulaColor(value: String): Int? {
    val color = value.trim().lowercase()
    val name = when (color) {
        "orange" -> "#ffa500"
        "purple" -> "#800080"
        "brown" -> "#a52a2a"
        "violet" -> "#ee82ee"
        "teal" -> "#008080"
        "olive" -> "#808000"
        "pink" -> "#ffc0cb"
        else -> if (color.length == 4 && color[0] == '#') {
            "#" + color.drop(1).map { "" + it + it }.joinToString("")
        } else color
    }
    return runCatching { Color.parseColor(name) }.getOrNull()
}
