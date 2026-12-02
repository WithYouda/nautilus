package com.nautilus.compose.settings

import android.net.Uri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.data.GatewayHttpException
import java.io.IOException
import java.net.SocketTimeoutException
import kotlin.contracts.ExperimentalContracts
import kotlin.contracts.contract
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

internal const val PROVIDERS = "/api/ai/providers"
internal const val AI_PROVIDER = "/api/ai/provider"
internal fun providerPath(id: String) = "$PROVIDERS/${Uri.encode(id)}"
internal fun providerModelPath(provider: String, record: String) = "${providerPath(provider)}/models/${Uri.encode(record)}"
internal fun JsonObject.pText(key: String, fallback: String = "") =
    get(key)?.takeIf { it.isJsonPrimitive }?.asString ?: fallback
internal fun JsonObject.pBool(key: String, fallback: Boolean = false) =
    get(key)?.takeIf { it.isJsonPrimitive }?.asBoolean ?: fallback
internal fun JsonObject.pObject(key: String): JsonObject = get(key)?.takeIf { it.isJsonObject }?.asJsonObject ?: JsonObject()
internal fun JsonObject.pStrings(key: String): List<String> = get(key)?.takeIf { it.isJsonArray }?.asJsonArray
    ?.filter { it.isJsonPrimitive }?.map { it.asString }.orEmpty()
internal fun JsonObject.pRecords(key: String = "models"): List<JsonObject> = get(key)?.takeIf { it.isJsonArray }?.asJsonArray
    ?.filter { it.isJsonObject }?.map { it.asJsonObject }.orEmpty()
internal fun Iterable<String>.pArray() = JsonArray().also { arr -> forEach { arr.add(it) } }
internal val providerProtocols = linkedMapOf("openai_compatible" to "OpenAI Chat Completions",
    "openai_responses" to "OpenAI Responses", "anthropic" to "Anthropic Messages", "google" to "Google Gemini")
internal fun providerModelType(id: String): String = when {
    id.startsWith("gpt-image", true) || id.startsWith("dall-e", true) -> "image"
    id.contains("embedding", true) -> "embedding"
    else -> "chat"
}

internal class ProviderInputError(message: String) : IllegalArgumentException(message)

@OptIn(ExperimentalContracts::class)
internal inline fun providerRequire(condition: Boolean, label: () -> String) {
    contract { returns() implies condition }
    if (!condition) throw ProviderInputError(label())
}

internal fun providerError(error: Exception): String = when (error) {
    is ProviderInputError -> error.message ?: "请检查填写的内容"
    is GatewayHttpException -> when (error.status) {
        400, 422 -> "配置未被接受，请检查填写的内容"
        401 -> "请重新登录后再试"
        403 -> "当前用户无权执行这项操作"
        404 -> "这项配置已不存在，请重新打开"
        409 -> "配置已变化，请重新打开后再试"
        429 -> "请求过于频繁，请稍后再试"
        502, 503, 504 -> "提供方暂时无法连接，请稍后再试"
        else -> "操作未完成，请稍后再试"
    }
    is SocketTimeoutException -> "连接超时，请稍后重试"
    is IOException -> "无法连接服务，请检查网络后重试"
    else -> "操作未完成，请重试"
}

internal class ProviderAction(private val scope: CoroutineScope) {
    var busy by mutableStateOf(false)
        private set
    var message by mutableStateOf("")
    var failed by mutableStateOf(false)
        private set
    fun run(block: suspend () -> Unit) {
        if (busy) return
        busy = true
        failed = false
        message = ""
        scope.launch {
            try { block() } catch (e: CancellationException) { throw e } catch (e: Exception) {
                failed = true
                message = providerError(e)
            } finally { busy = false }
        }
    }
}
@Composable internal fun providerAction(): ProviderAction {
    val scope = rememberCoroutineScope()
    return remember(scope) { ProviderAction(scope) }
}
@Composable internal fun ProviderFeedback(action: ProviderAction, neutralColor: Boolean = false) {
    if (action.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
    if (action.message.isNotEmpty()) Text(action.message, color = when { neutralColor -> MaterialTheme.colorScheme.onSurfaceVariant
        action.failed -> MaterialTheme.colorScheme.error; else -> MaterialTheme.colorScheme.primary }, style = MaterialTheme.typography.bodySmall)
}

@Composable internal fun ProviderField(label: String, value: String, onChange: (String) -> Unit,
    modifier: Modifier = Modifier.fillMaxWidth(), secret: Boolean = false, multiline: Boolean = false,
    hint: String = "", number: Boolean = false, readOnly: Boolean = false) {
    var reveal by remember { mutableStateOf(false) }
    OutlinedTextField(value, onChange, modifier = modifier, label = { Text(label) },
        placeholder = { if (hint.isNotEmpty()) Text(hint) }, readOnly = readOnly,
        visualTransformation = if (secret && !reveal) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(keyboardType = when {
            secret -> KeyboardType.Password
            number -> KeyboardType.Number
            else -> KeyboardType.Text
        }), singleLine = !multiline, maxLines = if (multiline) 6 else 1,
        trailingIcon = if (secret) { { IconButton({ reveal = !reveal }) {
            Icon(if (reveal) Icons.Default.VisibilityOff else Icons.Default.Visibility,
                if (reveal) "隐藏输入" else "显示输入")
        } } } else null)
}
@Composable internal fun ProviderSwitch(label: String, selected: Boolean, enabled: Boolean = true, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked = selected, onCheckedChange = onChange, enabled = enabled)
    }
}
@Composable internal fun ProviderPick(label: String, value: String, options: Map<String, String>,
    enabled: Boolean = true, onChange: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    Column {
        Row(Modifier.fillMaxWidth().clickable(enabled = enabled) { expanded = !expanded }.heightIn(min = 48.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Text(label, Modifier.weight(1f))
            Text(options[value] ?: value.ifEmpty { "选择" }, Modifier.weight(1.2f, fill = false),
                maxLines = 2, overflow = TextOverflow.Ellipsis, color = MaterialTheme.colorScheme.primary)
            Icon(if (expanded) Icons.Default.ExpandLess else Icons.Default.ExpandMore, null)
        }
        if (expanded && enabled) options.forEach { (key, name) ->
            Row(Modifier.fillMaxWidth().clickable { expanded = false; onChange(key) }
                .padding(horizontal = 12.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(name, Modifier.weight(1f))
                if (key == value) Icon(Icons.Default.Check, null, tint = MaterialTheme.colorScheme.primary)
            }
        }
    }
}
@Composable internal fun ProviderTabs(tabs: List<String>, selected: String, onChange: (String) -> Unit) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        tabs.forEach { tab ->
            TextButton({ onChange(tab) }, Modifier.weight(1f)) {
                Text(tab, color = if (tab == selected) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
    HorizontalDivider()
}
@Composable internal fun ProviderFold(title: String, expanded: Boolean, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).heightIn(min = 48.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
        Icon(if (expanded) Icons.Default.ExpandLess else Icons.Default.ChevronRight, null)
    }
}

internal data class ProviderPair(val name: String, val value: String?, val original: String)
internal fun JsonObject.providerPairs(body: Boolean = false) = entrySet().map { (key, v) ->
    ProviderPair(key, if (body) v.toString() else if (v.isJsonNull) null else v.asString, key)
}
internal fun List<ProviderPair>.providerObject(kind: String): JsonObject {
    val result = JsonObject()
    for ((key, value, original) in this) {
        if (key.isBlank() && value.isNullOrBlank()) continue
        val name = key.trim().let { if (kind == "headers") it.lowercase() else it }
        providerRequire(name.isNotEmpty() && !result.has(name)) { "请检查重复或空白的字段名" }
        when (kind) {
            "body" -> {
                providerRequire(!value.isNullOrBlank()) { "请填写请求体字段的值" }
                result.add(name, try { JsonParser.parseString(value) } catch (e: JsonParseException) {
                    throw ProviderInputError("请检查请求体中的 JSON 值")
                })
            }
            "headers" -> {
                providerRequire(value != null || name.equals(original, true)) { "请补全请求头的值" }
                result.addProperty(name, value)
            }
            else -> { providerRequire(!value.isNullOrBlank()) { "请填写覆盖地址" }; result.addProperty(name, value.trim()) }
        }
    }
    return result
}
@Composable internal fun ProviderPairs(title: String, kind: String, entries: List<ProviderPair>, onChange: (List<ProviderPair>) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f), style = MaterialTheme.typography.titleSmall)
        IconButton({ onChange(entries + ProviderPair("", if (kind == "body") "\"\"" else "", "")) }) {
            Icon(Icons.Default.Add, "添加$title")
        }
    }
    entries.forEachIndexed { index, item ->
        fun update(next: ProviderPair) = onChange(entries.toMutableList().apply { set(index, next) })
        Row(verticalAlignment = Alignment.CenterVertically) {
            ProviderField(when (kind) { "urls" -> "模型 ID"; "body" -> "键"; else -> "名称" },
                item.name, { update(item.copy(name = it)) }, Modifier.weight(1f))
            IconButton({ onChange(entries.filterIndexed { i, _ -> i != index }) }) { Icon(Icons.Default.DeleteOutline, "移除$title") }
        }
        ProviderField(when (kind) { "urls" -> "覆盖地址"; "body" -> "值（JSON）"; else -> "值" }, item.value.orEmpty(),
            { update(item.copy(value = it)) }, secret = kind == "headers", multiline = kind == "body",
            hint = if (item.value == null) "已保存" else "")
    }
}
