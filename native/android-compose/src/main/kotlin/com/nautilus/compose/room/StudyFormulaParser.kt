package com.nautilus.compose.room

internal sealed interface MathExpr {
    data class Glyph(val text: String) : MathExpr
    data class Row(val items: List<MathExpr>) : MathExpr
    data class Fraction(val top: MathExpr, val bottom: MathExpr, val rule: Boolean = true) : MathExpr
    data class Radical(val value: MathExpr, val index: MathExpr? = null) : MathExpr
    data class Script(
        val base: MathExpr, val upper: MathExpr?, val lower: MathExpr?, val limits: Boolean? = null
    ) : MathExpr
    data class Operator(val text: String, val enlarge: Boolean, val displayLimits: Boolean) : MathExpr
    data class Matrix(
        val rows: List<List<MathExpr>>, val delimiters: Pair<String, String>,
        val columns: String = "", val aligned: Boolean = false, val small: Boolean = false,
        val rowRules: Set<Int> = emptySet(), val rowPadding: Map<Int, Float> = emptyMap()
    ) : MathExpr
    data class Fence(val left: String, val body: MathExpr, val right: String) : MathExpr
    data class Delimiter(val symbol: String, val scale: Float? = null) : MathExpr
    data class Accent(val kind: String, val body: MathExpr) : MathExpr
    data class Style(val change: MathStyleChange, val body: MathExpr? = null) : MathExpr
    data class Space(val em: Float) : MathExpr
}

internal data class MathStyleChange(val font: String? = null, val color: String? = null, val mode: String? = null)

internal fun parseFormula(source: String): MathExpr = FormulaReader(source).row(0) { false }

private class FormulaReader(private val source: String) {
    private var at = 0
    private val current get() = source.getOrNull(at)

    private fun skipSpaces() {
        while (current?.isWhitespace() == true) at++
    }

    private fun isCommand(name: String): Boolean {
        if (!source.startsWith("\\" + name, at)) return false
        return !name.last().isLetter() || source.getOrNull(at + 1 + name.length)?.isCommandLetter() != true
    }

    private fun Char.isCommandLetter() = this in 'a'..'z' || this in 'A'..'Z'

    private fun takeCommand(): String {
        at++
        val start = at
        while (current?.isCommandLetter() == true) at++
        if (at == start && at < source.length) at++
        return source.substring(start, at)
    }

    private fun groupText(open: Char = '{', close: Char = '}'): String {
        skipSpaces()
        if (current != open) return ""
        val start = ++at
        var level = 1
        while (at < source.length) {
            when (source[at++]) {
                '\\' -> if (at < source.length) at++
                open -> level++
                close -> if (--level == 0) return source.substring(start, at - 1)
            }
        }
        return source.substring(start)
    }

    fun row(depth: Int, stop: () -> Boolean): MathExpr.Row {
        val items = mutableListOf<MathExpr>()
        val text = StringBuilder()
        fun flush() {
            if (text.isNotEmpty()) {
                items += MathExpr.Glyph(text.toString())
                text.clear()
            }
        }
        var numerator: MathExpr.Row? = null
        var infix = ""
        skipSpaces()
        while (at < source.length && !stop()) {
            if (isCommand("choose") || isCommand("over") || isCommand("atop")) {
                flush()
                numerator = MathExpr.Row(items.toList())
                items.clear()
                infix = takeCommand()
                skipSpaces()
                continue
            }
            var base = atom(depth)
            skipSpaces()
            var upper: MathExpr? = null
            var lower: MathExpr? = null
            var limits: Boolean? = null
            while (at < source.length) {
                when {
                    current == '^' -> { at++; upper = atom(depth + 1) }
                    current == '_' -> { at++; lower = atom(depth + 1) }
                    current == '\'' -> {
                        val start = at
                        while (current == '\'') at++
                        upper = MathExpr.Glyph("′".repeat(at - start))
                    }
                    isCommand("limits") -> { takeCommand(); limits = true }
                    isCommand("nolimits") -> { takeCommand(); limits = false }
                    isCommand("displaylimits") -> { takeCommand(); limits = null }
                    else -> break
                }
                skipSpaces()
            }
            if (upper != null || lower != null) base = MathExpr.Script(base, upper, lower, limits)
            if (base is MathExpr.Glyph) text.append(base.text) else {
                flush()
                items += base
            }
        }
        flush()
        val body = MathExpr.Row(items)
        val top = numerator ?: return body
        val fraction = MathExpr.Fraction(top, body, rule = infix == "over")
        return MathExpr.Row(listOf(if (infix == "choose") MathExpr.Fence("(", fraction, ")") else fraction))
    }

    private fun group(depth: Int, close: Char): MathExpr {
        val body = row(depth + 1) { current == close }
        if (current == close) at++
        return body
    }

    private fun delimiter(): String {
        skipSpaces()
        if (at >= source.length) return ""
        if (current == '\\') {
            val name = takeCommand()
            return formulaSymbols[name] ?: name
        }
        return source[at++].toString().takeUnless { it == "." }.orEmpty()
    }

    private fun atom(depth: Int): MathExpr {
        skipSpaces()
        if (at >= source.length) return MathExpr.Glyph("")
        // Streaming or malformed input must still render, even with excessive nesting.
        if (depth > 48) return MathExpr.Glyph(source.substring(at).also { at = source.length })
        if (current == '{') {
            at++
            return group(depth, '}')
        }
        if (current != '\\') {
            val start = at++
            if (source[start].isHighSurrogate() && current?.isLowSurrogate() == true) at++
            return if (source[start] == '~') MathExpr.Space(.33f) else MathExpr.Glyph(source.substring(start, at))
        }
        val cmd = takeCommand()
        fun arg() = atom(depth + 1)
        return when (cmd) {
            "begin" -> environment(groupText(), depth + 1)
            "left" -> {
                val left = delimiter()
                val body = row(depth + 1) { isCommand("right") || current == '}' || isCommand("end") }
                val right = if (isCommand("right")) { takeCommand(); delimiter() } else ""
                MathExpr.Fence(left, body, right)
            }
            "middle" -> MathExpr.Delimiter(delimiter())
            "right" -> MathExpr.Glyph(delimiter())
            "frac", "dfrac", "tfrac", "cfrac", "binom", "dbinom", "tbinom" -> {
                val binomial = cmd.endsWith("binom")
                val fraction = MathExpr.Fraction(arg(), arg(), rule = !binomial)
                val body = if (binomial) MathExpr.Fence("(", fraction, ")") else fraction
                when (cmd.first()) {
                    'd', 'c' -> MathExpr.Style(MathStyleChange(mode = "displaystyle"), body)
                    't' -> MathExpr.Style(MathStyleChange(mode = "textstyle"), body)
                    else -> body
                }
            }
            "sqrt" -> {
                skipSpaces()
                val index = if (current == '[') { at++; group(depth, ']') } else null
                MathExpr.Radical(arg(), index)
            }
            "overset", "stackrel", "underset" -> {
                val annotation = arg()
                val base = arg()
                if (cmd == "underset") MathExpr.Script(base, null, annotation, true)
                else MathExpr.Script(base, annotation, null, true)
            }
            "substack" -> {
                skipSpaces()
                if (current != '{') arg() else { at++; environment("substack", depth + 1, braced = true) }
            }
            "operatorname", "mathop" -> {
                val starred = current == '*'
                if (starred) at++
                MathExpr.Operator(groupText(), false, starred || cmd == "mathop")
            }
            "text", "textrm", "textnormal", "textbf", "textit", "textsf", "texttt", "mbox" -> {
                val content = groupText().replace(escapedTextChar, "$1")
                MathExpr.Style(MathStyleChange(font = cmd), MathExpr.Glyph(content))
            }
            "color", "textcolor" -> {
                val color = groupText()
                skipSpaces()
                MathExpr.Style(MathStyleChange(color = color), if (cmd == "textcolor" || current == '{') arg() else null)
            }
            "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle" -> MathExpr.Style(MathStyleChange(mode = cmd))
            "hspace", "kern", "mkern", "hskip", "mskip" -> {
                if (current == '*') at++
                skipSpaces()
                val dimension = if (current == '{') groupText() else {
                    val start = at
                    while (current?.let { it.isDigit() || it in ".+-" } == true) at++
                    while (current?.isCommandLetter() == true) at++
                    source.substring(start, at)
                }
                MathExpr.Space(dimensionEm(dimension))
            }
            "nolimits", "limits", "nonumber", "notag", "label", "tag" -> {
                if (cmd == "label" || cmd == "tag") groupText()
                MathExpr.Glyph("")
            }
            in formulaFontCommands -> MathExpr.Style(MathStyleChange(font = cmd), arg())
            in formulaAccents -> MathExpr.Accent(cmd, arg())
            in formulaLargeOperators -> MathExpr.Operator(formulaLargeOperators.getValue(cmd), true, true)
            in formulaNamedOperators -> MathExpr.Operator(cmd.replace("limsup", "lim sup").replace("liminf", "lim inf"), false, cmd in namedLimitOperators)
            in formulaSpaces -> MathExpr.Space(formulaSpaces.getValue(cmd))
            in bigDelimiters -> MathExpr.Delimiter(delimiter(), bigDelimiters.getValue(cmd))
            else -> MathExpr.Glyph(formulaSymbols[cmd] ?: if (cmd.length == 1) cmd else "\\" + cmd)
        }
    }

    // A cell consumes nested groups and environments before testing its own separators.
    private fun environment(name: String, depth: Int, braced: Boolean = false): MathExpr {
        val kind = name.removeSuffix("*")
        var columns = ""
        skipSpaces()
        if (current == '[') {
            val option = groupText('[', ']')
            if (kind.endsWith("matrix") && option in listOf("l", "r", "c")) columns = option
        }
        if (kind == "array") columns = groupText().filter { it in "lcr|" }
        if (kind == "alignedat" || kind == "alignat") groupText()
        val rows = mutableListOf<List<MathExpr>>()
        val cells = mutableListOf<MathExpr>()
        val rules = mutableSetOf<Int>()
        val padding = mutableMapOf<Int, Float>()
        fun end() = if (braced) current == '}' else isCommand("end")
        fun lineBreak() = isCommand("\\") || isCommand("cr") || isCommand("newline")
        while (at < source.length) {
            skipSpaces()
            if (isCommand("hline")) {
                takeCommand()
                rules += rows.size
                continue
            }
            if (end()) break
            cells += row(depth) { current == '&' || lineBreak() || end() }
            when {
                current == '&' -> { at++; continue }
                lineBreak() -> {
                    takeCommand()
                    rows += cells.toList()
                    cells.clear()
                    if (current == '*') at++
                    skipSpaces()
                    if (current == '[') padding[rows.lastIndex] = dimensionEm(groupText('[', ']'))
                }
                else -> break
            }
        }
        if (cells.isNotEmpty() || rows.isEmpty()) rows += cells.toList()
        if (end()) {
            if (braced) at++ else { takeCommand(); groupText() }
        }
        val aligned = kind in alignedEnvironments
        val delimiters = when (kind) {
            "pmatrix" -> "(" to ")"
            "bmatrix" -> "[" to "]"
            "Bmatrix" -> "{" to "}"
            "vmatrix" -> "|" to "|"
            "Vmatrix" -> "‖" to "‖"
            "cases", "dcases" -> "{" to ""
            "rcases", "drcases" -> "" to "}"
            else -> "" to ""
        }
        if (kind.endsWith("cases")) columns = "l"
        return MathExpr.Matrix(rows, delimiters, columns, aligned, kind == "smallmatrix" || braced, rules, padding)
    }
}

private val escapedTextChar = Regex("""\\([{}%&#_$\\])""")
private val alignedEnvironments = setOf("align", "aligned", "alignat", "alignedat", "split", "flalign")
private val dimensionPattern = Regex("""([+-]?(?:\d*\.\d+|\d+))\s*(em|ex|mu|pt|px|cm|mm|in)?""")
private fun dimensionEm(raw: String): Float {
    val match = dimensionPattern.matchEntire(raw.trim()) ?: return 0f
    val number = match.groupValues[1].toFloatOrNull() ?: return 0f
    val unit = when (match.groupValues[2]) {
        "mu" -> 1f / 18f
        "ex" -> .45f
        "pt" -> .1f
        "px" -> .075f
        "cm" -> 2.845f
        "mm" -> .2845f
        "in" -> 7.227f
        else -> 1f
    }
    return (number * unit).coerceIn(-16f, 64f)
}
