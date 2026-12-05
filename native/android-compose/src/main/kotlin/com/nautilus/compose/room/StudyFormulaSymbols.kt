package com.nautilus.compose.room

private fun symbolTable(pairs: String): Map<String, String> =
    pairs.trim().split(Regex("""\s+""")).chunked(2).associate { (name, glyph) -> name to glyph }

internal val formulaSymbols = symbolTable("""
    alpha α beta β gamma γ delta δ epsilon ϵ varepsilon ε zeta ζ eta η theta θ vartheta ϑ
    iota ι kappa κ varkappa ϰ lambda λ mu μ nu ν xi ξ omicron ο pi π varpi ϖ rho ρ varrho ϱ
    sigma σ varsigma ς tau τ upsilon υ phi ϕ varphi φ chi χ psi ψ omega ω digamma ϝ
    Alpha Α Beta Β Gamma Γ Delta Δ Epsilon Ε Zeta Ζ Eta Η Theta Θ Iota Ι Kappa Κ Lambda Λ Mu Μ
    Nu Ν Xi Ξ Omicron Ο Pi Π Rho Ρ Sigma Σ Tau Τ Upsilon Υ Phi Φ Chi Χ Psi Ψ Omega Ω
    infty ∞ partial ∂ nabla ∇ ell ℓ hbar ℏ hslash ℏ imath ı jmath ȷ aleph ℵ beth ℶ gimel ℷ daleth ℸ
    Re ℜ Im ℑ wp ℘ emptyset ∅ varnothing ∅ complement ∁ prime ′ backprime ‵
    forall ∀ exists ∃ nexists ∄ neg ¬ lnot ¬ top ⊤ bot ⊥ angle ∠ measuredangle ∡ sphericalangle ∢
    triangle △ square □ Box □ blacksquare ■ Diamond ◇ lozenge ◊ blacklozenge ◆
    checkmark ✓ flat ♭ natural ♮ sharp ♯ clubsuit ♣ diamondsuit ♢ heartsuit ♡ spadesuit ♠
    times × cdot ⋅ cdotp · centerdot · div ÷ pm ± mp ∓ ast ∗ star ⋆ circ ∘ bullet ∙
    setminus ∖ smallsetminus ∖ cap ∩ cup ∪ sqcap ⊓ sqcup ⊔ uplus ⊎ vee ∨ lor ∨ wedge ∧ land ∧
    oplus ⊕ ominus ⊖ otimes ⊗ oslash ⊘ odot ⊙ bigcirc ◯ wr ≀ amalg ⨿ dagger † ddagger ‡
    boxplus ⊞ boxminus ⊟ boxtimes ⊠ boxdot ⊡ circledast ⊛ circledcirc ⊚ circleddash ⊝
    triangleleft ◁ triangleright ▷ bigtriangleup △ bigtriangledown ▽ diamond ⋄
    le ≤ leq ≤ leqslant ⩽ ge ≥ geq ≥ geqslant ⩾ ne ≠ neq ≠ equiv ≡ nequiv ≢
    approx ≈ simeq ≃ sim ∼ cong ≅ asymp ≍ propto ∝ doteq ≐ ll ≪ gg ≫ lesssim ≲ gtrsim ≳
    leqq ≦ geqq ≧ lneq ⪇ gneq ⪈ lneqq ≨ gneqq ≩ nleq ≰ ngeq ≱ nless ≮ ngtr ≯
    lessgtr ≶ gtrless ≷ triangleq ≜ coloneqq ≔ eqqcolon ≕ models ⊨ vDash ⊨ Vdash ⊩
    dashv ⊣ vdash ⊢ nvdash ⊬ prec ≺ succ ≻ preceq ⪯ succeq ⪰ precsim ≾ succsim ≿
    in ∈ ni ∋ owns ∋ notin ∉ subset ⊂ supset ⊃ subseteq ⊆ supseteq ⊇
    nsubseteq ⊈ nsupseteq ⊉ subsetneq ⊊ supsetneq ⊋ sqsubset ⊏ sqsupset ⊐ sqsubseteq ⊑ sqsupseteq ⊒
    mid ∣ nmid ∤ parallel ∥ nparallel ∦ perp ⊥ bowtie ⋈ smile ⌣ frown ⌢
    therefore ∴ because ∵ dots … ldots … cdots ⋯ vdots ⋮ ddots ⋱ dotsc … dotsb ⋯ dotsm ⋯ dotsi ⋯
    to → gets ← rightarrow → leftarrow ← leftrightarrow ↔ Rightarrow ⇒ Leftarrow ⇐ Leftrightarrow ⇔
    longrightarrow ⟶ longleftarrow ⟵ longleftrightarrow ⟷ Longrightarrow ⟹ Longleftarrow ⟸ Longleftrightarrow ⟺
    implies ⟹ impliedby ⟸ iff ⟺ mapsto ↦ longmapsto ⟼ hookrightarrow ↪ hookleftarrow ↩
    uparrow ↑ downarrow ↓ updownarrow ↕ Uparrow ⇑ Downarrow ⇓ Updownarrow ⇕
    nearrow ↗ searrow ↘ swarrow ↙ nwarrow ↖ rightleftharpoons ⇌ leftrightharpoons ⇋
    leftharpoonup ↼ leftharpoondown ↽ rightharpoonup ⇀ rightharpoondown ⇁
    leftrightarrows ⇆ rightleftarrows ⇄ twoheadrightarrow ↠ twoheadleftarrow ↞
    nrightarrow ↛ nleftarrow ↚ nleftrightarrow ↮ nRightarrow ⇏ nLeftarrow ⇍ nLeftrightarrow ⇎
    leadsto ⇝ rightsquigarrow ⇝ curvearrowright ↷ curvearrowleft ↶ circlearrowright ↻ circlearrowleft ↺
    lbrace { rbrace } lbrack [ rbrack ] lparen ( rparen ) langle ⟨ rangle ⟩ lfloor ⌊ rfloor ⌋
    lceil ⌈ rceil ⌉ vert | lvert | rvert | Vert ‖ lVert ‖ rVert ‖ | ‖ backslash ∖
    doubleapprox ≈ degree ° colon : mathcolon : ldotp . And &
""")

internal val formulaLargeOperators = symbolTable("""
    sum ∑ prod ∏ coprod ∐ int ∫ iint ∬ iiint ∭ iiiint ⨌ oint ∮ oiint ∯ oiiint ∰ smallint ∫
    bigcup ⋃ bigcap ⋂ bigvee ⋁ bigwedge ⋀ bigoplus ⨁ bigotimes ⨂ bigodot ⨀ biguplus ⨄ bigsqcup ⨆
""")

internal val namedLimitOperators = setOf("lim", "liminf", "limsup", "min", "max", "inf", "sup", "det", "gcd", "Pr")
internal val formulaNamedOperators = namedLimitOperators + """
    sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh coth exp log ln lg
    arg deg dim hom ker mod bmod sign sgn tr rank lcm
""".trim().split(Regex("""\s+"""))

internal val formulaFontCommands = setOf(
    "mathrm", "mathnormal", "mathit", "mathbf", "boldsymbol", "bm", "mathsf", "mathtt",
    "mathbb", "mathcal", "mathscr", "mathfrak"
)

internal val formulaAccents = setOf(
    "hat", "widehat", "check", "tilde", "widetilde", "bar", "overline", "underline",
    "vec", "overrightarrow", "overleftarrow", "overleftrightarrow", "underrightarrow", "underleftarrow",
    "dot", "ddot", "dddot", "ddddot", "breve", "acute", "grave", "mathring",
    "overbrace", "underbrace", "boxed", "cancel"
)

internal val formulaSpaces = mapOf(
    "," to 3f / 18, "thinspace" to 3f / 18, ":" to 4f / 18, "medspace" to 4f / 18,
    ";" to 5f / 18, "thickspace" to 5f / 18, "!" to -3f / 18, "negthinspace" to -3f / 18,
    "negmedspace" to -4f / 18, "negthickspace" to -5f / 18, " " to .33f, "space" to .33f,
    "enspace" to .5f, "enskip" to .5f, "quad" to 1f, "qquad" to 2f
)

internal val bigDelimiters = buildMap {
    for ((name, scale) in listOf("big" to 1.2f, "Big" to 1.6f, "bigg" to 2f, "Bigg" to 2.5f)) {
        for (suffix in listOf("", "l", "r", "m")) put(name + suffix, scale)
    }
}

// Mathematical Alphanumeric Symbols leaves holes for signs already encoded in Letterlike Symbols.
private val alphabetExceptions = mapOf(
    0x1D53A to 'ℂ', 0x1D53F to 'ℍ', 0x1D545 to 'ℕ', 0x1D547 to 'ℙ',
    0x1D548 to 'ℚ', 0x1D549 to 'ℝ', 0x1D551 to 'ℤ',
    0x1D49D to 'ℬ', 0x1D4A0 to 'ℰ', 0x1D4A1 to 'ℱ', 0x1D4A3 to 'ℋ',
    0x1D4A4 to 'ℐ', 0x1D4A7 to 'ℒ', 0x1D4A8 to 'ℳ', 0x1D4AD to 'ℛ',
    0x1D4BA to 'ℯ', 0x1D4BC to 'ℊ', 0x1D4C4 to 'ℴ',
    0x1D506 to 'ℭ', 0x1D50B to 'ℌ', 0x1D50C to 'ℑ', 0x1D515 to 'ℜ', 0x1D51D to 'ℨ'
)

internal fun mathAlphabet(text: String, font: String?): String {
    val (upper, lower) = when (font) {
        "mathbb" -> 0x1D538 to 0x1D552
        "mathcal", "mathscr" -> 0x1D49C to 0x1D4B6
        "mathfrak" -> 0x1D504 to 0x1D51E
        else -> return text
    }
    return buildString {
        for (c in text) {
            val mapped = when (c) {
                in 'A'..'Z' -> upper + (c - 'A')
                in 'a'..'z' -> lower + (c - 'a')
                in '0'..'9' -> if (font == "mathbb") 0x1D7D8 + (c - '0') else c.code
                else -> c.code
            }
            appendCodePoint(alphabetExceptions[mapped]?.code ?: mapped)
        }
    }
}
