package com.nautilus.compose.settings

import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.ExpandLess
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.gson.*
import com.nautilus.compose.room.stringOrNull
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.*
import java.net.URLEncoder

internal fun toolParam(value: String): String = URLEncoder.encode(value, "UTF-8").replace("+", "%20")
internal fun JsonObject.toolFlag(name: String) = stringOrNull(name) in setOf("true", "1")
internal fun JsonObject.toolText(name: String) = stringOrNull(name).orEmpty()
internal fun List<JsonObject>.toolArray() = JsonArray().also { list -> forEach(list::add) }
internal fun JsonObject.edited(change: JsonObject.() -> Unit) = deepCopy().apply(change)

internal class ToolRequest<T>(private val scope: CoroutineScope, private val load: suspend () -> T) {
    var value by mutableStateOf<T?>(null)
    var busy by mutableStateOf(false)
        private set
    var message by mutableStateOf("")
    var failed by mutableStateOf(false)
        private set

    fun run(failure: String, operation: suspend () -> Unit) {
        if (busy || !scope.isActive) return
        busy = true
        message = ""
        failed = false
        scope.launch {
            try {
                operation()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                message = failure
                failed = true
            } finally {
                busy = false
            }
        }
    }
    suspend fun refresh() { value = load() }
    fun reload() = run("读取失败，请重试。") { refresh() }
}

@Composable internal fun <T> rememberToolRequest(key: Any, load: suspend () -> T): ToolRequest<T> {
    val latest by rememberUpdatedState(load)
    val scope = rememberCoroutineScope()
    val request = remember(key, scope) { ToolRequest(scope) { latest() } }
    LaunchedEffect(request) { request.reload() }
    return request
}

@Composable internal fun ToolStatus(state: ToolRequest<*>) {
    if (state.value == null && !state.failed) ToolHint("正在读取…")
    if (state.message.isNotBlank()) {
        Text(state.message, color = if (state.failed) LocalNautilusColors.current.red else LocalNautilusColors.current.inkSecondary)
    }
    if (state.value == null && state.failed) TextButton(state::reload) { Text("重试") }
}

@Composable internal fun ToolSection(title: String) {
    Text(title, Modifier.padding(top = 10.dp, bottom = 4.dp), color = LocalNautilusColors.current.blue,
        fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
}

@Composable internal fun ToolHint(text: String) {
    Text(text, color = LocalNautilusColors.current.muted, fontSize = 13.sp)
}

@Composable internal fun ToolCard(content: @Composable ColumnScope.() -> Unit) {
    val c = LocalNautilusColors.current
    Column(Modifier.fillMaxWidth().border(1.dp, c.line, RoundedCornerShape(8.dp)).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
}

@Composable internal fun ToolDisclosure(title: String, initial: Boolean = false, content: @Composable () -> Unit) {
    var expanded by remember { mutableStateOf(initial) }
    Column {
        Row(Modifier.fillMaxWidth().clickable { expanded = !expanded }.padding(vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Text(title, Modifier.weight(1f))
            Icon(if (expanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore, if (expanded) "收起" else "展开")
        }
        if (expanded) content()
    }
}

@Composable internal fun ToolToggle(label: String, checked: Boolean, enabled: Boolean, toggle: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled) { toggle(!checked) }.padding(vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked, null, enabled = enabled)
    }
}

internal data class ToolOption(val id: String, val label: String, val enabled: Boolean = true,
                               val model: ToolModel? = null, val group: String? = null)

@Composable internal fun ToolSelect(label: String, value: String, options: List<ToolOption>, enabled: Boolean = true,
                                    searchable: Boolean = false, labelAbove: Boolean = true, choose: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    var filter by remember { mutableStateOf("") }
    val selected = options.firstOrNull { it.id == value }
    Column {
        OutlinedButton({ expanded = !expanded; filter = "" }, Modifier.fillMaxWidth().semantics { contentDescription = label }, enabled = enabled,
            contentPadding = PaddingValues(horizontal = 10.dp, vertical = 7.dp)) {
            selected?.model?.let { ModelOptionIcon(it) }
            Column(Modifier.weight(1f).padding(start = 5.dp)) {
                if (labelAbove) Text(label, fontSize = 12.sp)
                Text(selected?.label ?: "请选择", maxLines = 2, overflow = TextOverflow.Ellipsis)
                selected?.model?.let { ToolHint(it.providerName) }
            }
            Icon(if (expanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
        }
        if (expanded) {
            if (searchable) OutlinedTextField(filter, { filter = it }, Modifier.fillMaxWidth(),
                label = { Text("搜索模型") }, singleLine = true)
            var group: String? = null
            options.filter { filter.isBlank() || it.label.contains(filter, true) ||
                it.model?.let { m -> m.providerName.contains(filter, true) || m.remote.contains(filter,true) } == true
            }.forEach { entry ->
                if (entry.group != null && group != entry.group) ToolHint(entry.group)
                group = entry.group
                Row(Modifier.fillMaxWidth().clickable(enabled && entry.enabled) {
                    expanded = false; choose(entry.id)
                }.padding(vertical = 8.dp, horizontal = 5.dp), verticalAlignment = Alignment.CenterVertically) {
                    entry.model?.let { ModelOptionIcon(it) }
                    val name = entry.model?.let { it.providerName + " · " + entry.label } ?: entry.label
                    Text(name, Modifier.weight(1f).padding(start = 5.dp), maxLines = 2, overflow = TextOverflow.Ellipsis,
                        color = if (entry.enabled) LocalNautilusColors.current.ink else LocalNautilusColors.current.muted)
                    if (entry.id == value) Icon(Icons.Default.Check, "已选", Modifier.size(17.dp))
                }
            }
        }
    }
}

@Composable internal fun ToolSecret(label: String, draft: String, enabled: Boolean, hint: String = "", change: (String) -> Unit) {
    var revealed by remember { mutableStateOf(false) }
    OutlinedTextField(draft, change, Modifier.fillMaxWidth(), enabled = enabled, singleLine = true,
        label = { Text(label) }, placeholder = { Text(hint) },
        visualTransformation = if (revealed) VisualTransformation.None else PasswordVisualTransformation(),
        trailingIcon = { TextButton({ revealed = !revealed }) { Text(if (revealed) "隐藏" else "显示") } })
}

@Composable private fun ModelOptionIcon(model: ToolModel) {
    com.nautilus.compose.room.StudyBrand(model.remote, false, Modifier.size(24.dp),
        displayName = model.label, providerName = model.providerName, baseUrl = model.baseUrl, apiProtocol = model.protocol)
}
