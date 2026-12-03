package com.nautilus.compose.room

import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Typeface

internal sealed interface MathExpr {
    data class Glyph(val text: String) : MathExpr
    data class Row(val items: List<MathExpr>) : MathExpr
    data class Fraction(val top: MathExpr, val bottom: MathExpr) : MathExpr
    data class Radical(val value: MathExpr) : MathExpr
    data class Script(val base: MathExpr, val upper: MathExpr?, val lower: MathExpr?) : MathExpr
    data class Matrix(val rows: List<List<MathExpr>>, val delimiters: Pair<String,String>) : MathExpr
}

private val symbols = ("alpha α beta β gamma γ delta δ epsilon ε varepsilon ϵ zeta ζ eta η theta θ iota ι kappa κ lambda λ mu μ nu ν xi ξ pi π rho ρ sigma σ tau τ upsilon υ phi φ varphi ϕ chi χ psi ψ omega ω " +
    "Gamma Γ Delta Δ Theta Θ Lambda Λ Xi Ξ Pi Π Sigma Σ Phi Φ Psi Ψ Omega Ω sum ∑ prod ∏ int ∫ infty ∞ partial ∂ nabla ∇ times × cdot · div ÷ pm ± le ≤ ge ≥ leq ≤ geq ≥ neq ≠ approx ≈ equiv ≡ in ∈ notin ∉ subset ⊂ subseteq ⊆ cup ∪ cap ∩ to → rightarrow → Rightarrow ⇒ leftarrow ← forall ∀ exists ∃ ldots … cdots ⋯").split(" ").chunked(2).associate { it[0] to it[1] }

private val matrixPattern = Regex("""\\begin\{([bpv]?matrix)\}([\s\S]*?)\\end\{\1\}""")

internal fun parseFormula(source: String): MathExpr {
    class Reader(val value: String) {
        var at = 0
        fun row(depth: Int): MathExpr {
            val items = mutableListOf<MathExpr>()
            val literal = StringBuilder()
            fun flush() {
                if (literal.isNotEmpty()) { items.add(MathExpr.Glyph(literal.toString())); literal.clear() }
            }
            while (at < value.length && value[at] != '}') {
                var base = atom(depth)
                var upper: MathExpr? = null
                var lower: MathExpr? = null
                while (at < value.length && value[at] in "^_") {
                    val sup = value[at++] == '^'
                    val arg = atom(depth + 1)
                    if (sup) upper = arg else lower = arg
                }
                if (upper != null || lower != null) base = MathExpr.Script(base, upper, lower)
                if (base is MathExpr.Glyph) literal.append(base.text) else { flush(); items.add(base) }
            }
            flush()
            return MathExpr.Row(items)
        }
        fun atom(depth: Int): MathExpr {
            if (at >= value.length) return MathExpr.Glyph("")
            if (depth > 32) return MathExpr.Glyph(value.substring(at).also { at = value.length })
            val start = at
            val char = value[at++]
            if (char == '{') return row(depth + 1).also { if (at < value.length) at++ }
            if (char != '\\') {
                if (char.isHighSurrogate() && value.getOrNull(at)?.isLowSurrogate() == true) at++
                return MathExpr.Glyph(value.substring(start, at))
            }
            val from = at
            while (at < value.length && value[at].isLetter()) at++
            if (from == at) return MathExpr.Glyph(value.getOrNull(at++)?.toString().orEmpty())
            return when (val cmd = value.substring(from, at)) {
                "frac", "dfrac", "tfrac" -> MathExpr.Fraction(atom(depth + 1), atom(depth + 1))
                "sqrt" -> MathExpr.Radical(atom(depth + 1))
                "left", "right" -> MathExpr.Glyph("")
                "mathrm", "mathbf", "text", "mathit", "operatorname" -> atom(depth + 1)
                "quad", "qquad" -> MathExpr.Glyph("　")
                else -> MathExpr.Glyph(symbols[cmd] ?: cmd)
            }
        }
    }
    val matrix = matrixPattern.find(source)
    if (matrix != null) {
        val delim = when (matrix.groupValues[1]) {
            "pmatrix" -> "(" to ")"
            "bmatrix" -> "[" to "]"
            "vmatrix" -> "|" to "|"
            else -> "" to ""
        }
        val rows = matrix.groupValues[2].split("\\\\").map { line -> line.split('&').map { Reader(it.trim()).row(0) } }
        return MathExpr.Row(listOf(Reader(source.substring(0, matrix.range.first)).row(0), MathExpr.Matrix(rows, delim),
            Reader(source.substring(matrix.range.last + 1)).row(0)))
    }
    return Reader(source).row(0)
}

// Each box carries its mathematical baseline in pixels. Super/subscripts share an x origin.
internal class MathBox(val width: Float, val above: Float, val below: Float, val draw: (Canvas, Float, Float) -> Unit)
internal fun layoutFormula(expr: MathExpr, size: Float, color: Int): MathBox {
    val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = size; this.color = color; typeface = Typeface.SERIF; strokeWidth = (size / 16f).coerceAtLeast(1f)
    }
    fun layout(e: MathExpr, scale: Float = 1f) = layoutFormula(e, size * scale, color)
    val gap = size * .13f
    return when (expr) {
        is MathExpr.Glyph -> MathBox(paint.measureText(expr.text), -paint.ascent(), paint.descent()) { c,x,y -> c.drawText(expr.text,x,y,paint) }
        is MathExpr.Row -> {
            val boxes = expr.items.map { layout(it) }
            MathBox(boxes.sumOf { it.width.toDouble() }.toFloat(), boxes.maxOfOrNull { it.above } ?: size,
                boxes.maxOfOrNull { it.below } ?: 0f) { c,x,y ->
                var left = x
                for (b in boxes) { b.draw(c,left,y); left += b.width }
            }
        }
        is MathExpr.Fraction -> {
            val a = layout(expr.top,.86f); val b = layout(expr.bottom,.86f)
            val width = maxOf(a.width,b.width) + 4*gap
            val axis = size * .28f
            MathBox(width, axis + gap + a.above + a.below, b.above + b.below + gap - axis) { c,x,y ->
                a.draw(c,x+(width-a.width)/2,y-axis-gap-a.below)
                c.drawLine(x+gap,y-axis,x+width-gap,y-axis,paint)
                b.draw(c,x+(width-b.width)/2,y-axis+gap+b.above)
            }
        }
        is MathExpr.Radical -> {
            val b = layout(expr.value); val hook = size*.8f
            MathBox(hook+b.width+gap,b.above+gap,b.below) { c,x,y ->
                c.drawLine(x,y-size*.22f,x+hook*.3f,y,paint)
                c.drawLine(x+hook*.3f,y,x+hook*.5f,y+b.below,paint)
                c.drawLine(x+hook*.5f,y+b.below,x+hook,y-b.above-gap*.5f,paint)
                c.drawLine(x+hook,y-b.above-gap*.5f,x+hook+b.width,y-b.above-gap*.5f,paint)
                b.draw(c,x+hook,y)
            }
        }
        is MathExpr.Script -> {
            val b = layout(expr.base); val up = expr.upper?.let { layout(it,.68f) }; val down = expr.lower?.let { layout(it,.68f) }
            val rise = b.above*.6f; val drop = size*.35f
            MathBox(b.width + maxOf(up?.width ?: 0f,down?.width ?: 0f),maxOf(b.above,(up?.above ?: 0f)+rise),
                maxOf(b.below, down?.let { it.below+drop } ?: 0f)) { c,x,y ->
                b.draw(c,x,y); up?.draw?.invoke(c,x+b.width,y-rise); down?.draw?.invoke(c,x+b.width,y+drop)
            }
        }
        is MathExpr.Matrix -> {
            val rows = expr.rows.map { r -> r.map { layout(it,.9f) } }
            val widths = List(rows.maxOf { it.size }) { i -> rows.maxOf { it.getOrNull(i)?.width ?: 0f } + gap*4 }
            val heights = rows.map { r -> r.maxOf { it.above } + r.maxOf { it.below } + gap }
            val h = heights.sum(); val side = if (expr.delimiters.first.isEmpty()) 0f else size*.48f
            val w = widths.sum()+2*side
            MathBox(w,h/2+size*.25f,h/2-size*.25f) { c,x,y ->
                var top = y-h/2-size*.25f
                if (side > 0) {
                    c.save(); c.translate(x,top); c.scale(1f,h/(paint.descent()-paint.ascent()))
                    c.drawText(expr.delimiters.first,0f,-paint.ascent(),paint)
                    c.drawText(expr.delimiters.second,w-side,-paint.ascent(),paint); c.restore()
                }
                rows.forEachIndexed { i,r ->
                    var left = x+side
                    for ((j,b) in r.withIndex()) { b.draw(c,left+(widths[j]-b.width)/2,top+r.maxOf { it.above }); left += widths[j] }
                    top += heights[i]
                }
            }
        }
    }
}
