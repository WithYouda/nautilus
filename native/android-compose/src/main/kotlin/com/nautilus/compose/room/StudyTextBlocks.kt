package com.nautilus.compose.room

import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.*
import androidx.compose.ui.unit.*
import kotlinx.coroutines.delay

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
    LaunchedEffect(copied) { if (copied) { delay(1300); copied = false } }
    IconButton(onClick = { copy(value); copied = true },modifier = Modifier.size(38.dp)) {
        Icon(if (copied) Icons.Default.Check else Icons.Default.ContentCopy,if (copied) "已复制" else "复制",Modifier.size(17.dp))
    }
}
