package com.nautilus.compose.settings

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PersistableBundle
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.google.gson.*
import com.nautilus.compose.ports.FileKind
import com.nautilus.compose.ports.HostAppControlPort
import com.nautilus.compose.ports.HostFilePort
import java.util.Base64

internal data class ProviderImport(val profile: JsonObject, val connection: JsonObject)

internal fun parseProviderCode(raw: String): ProviderImport {
    val text = raw.trim()
    val prefix = "ai-provider:v1:"
    providerRequire(text.startsWith(prefix) && text.length <= 250000) { "无法识别提供方分享码" }
    val data = try {
        val bytes = Base64.getDecoder().decode(text.substring(prefix.length))
        JsonParser.parseString(bytes.toString(Charsets.UTF_8)).asJsonObject
    } catch (_: RuntimeException) { throw ProviderInputError("分享码内容不完整") }
    val protocol = when (data.pText("type")) {
        "openai" -> if (data.pBool("useResponseApi")) "openai_responses" else "openai_compatible"
        "claude" -> "anthropic"
        "google" -> "google"
        else -> throw ProviderInputError("此提供方协议暂不支持")
    }
    val defaultUrl = when (protocol) {
        "anthropic" -> "https://api.anthropic.com/v1"
        "google" -> "https://generativelanguage.googleapis.com/v1beta"
        else -> "https://api.openai.com/v1"
    }
    val url = data.pText("baseUrl", defaultUrl)
    val parsed = runCatching { java.net.URI(url) }.getOrNull()
    providerRequire(parsed != null && parsed.scheme in setOf("https", "http") && !parsed.host.isNullOrBlank()) { "提供方连接配置无效" }
    val extras = data.pObject("nautilus")
    val timeout = extras.pText("timeout", "600").toIntOrNull()
    providerRequire(timeout != null && timeout in 5..600) { "总等待时间应在 5 至 600 秒之间" }
    val ids = extras.pStrings("models")
    providerRequire((!extras.has("models") || (extras.get("models").isJsonArray && extras.getAsJsonArray("models").all { it.isJsonPrimitive && it.asJsonPrimitive.isString })) &&
        ids.size <= 512 && ids.all { it.isNotBlank() && it.length <= 120 }) { "模型清单无效" }
    val model = extras.pText("model", ids.firstOrNull().orEmpty())
    providerRequire(model.length <= 120) { "模型 ID 超长" }
    val headers = JsonObject()
    providerRequire(!data.has("customHeaders") || data.get("customHeaders").isJsonArray) { "请求头格式不正确" }
    data.getAsJsonArray("customHeaders")?.forEach { element ->
        providerRequire(element.isJsonObject) { "请求头格式不正确" }
        val h = element.asJsonObject
        providerRequire(h.pText("name").isNotBlank() && h.get("value")?.isJsonPrimitive == true && h.get("value").asJsonPrimitive.isString) { "请求头格式不正确" }
        headers.addProperty(h.pText("name"), h.pText("value"))
    }
    val modelUrls = extras.pObject("modelUrls")
    providerRequire((!extras.has("modelUrls") || extras.get("modelUrls").isJsonObject) &&
        modelUrls.entrySet().all { it.value.isJsonPrimitive && it.value.asJsonPrimitive.isString }) { "模型地址格式不正确" }
    val profile = JsonObject().apply {
        addProperty("display_name", data.pText("name", data.pText("type"))); addProperty("base_url", url)
        addProperty("api_protocol", protocol); addProperty("api_key", data.pText("apiKey"))
        addProperty("request_timeout_seconds", timeout); addProperty("model", model)
        add("models", JsonArray().apply {
            (ids + model).filter { it.isNotBlank() }.distinct().forEach { id -> add(JsonObject().apply {
                addProperty("model_id", id); addProperty("display_name", id); addProperty("enabled", true)
            }) }
        })
    }
    return ProviderImport(profile, JsonObject().apply { add("headers", headers); add("model_urls", modelUrls) })
}

@Composable internal fun ProviderImportPanel(files: HostFilePort, control: HostAppControlPort, read: (ProviderImport) -> Unit) {
    var text by remember { mutableStateOf("") }
    val action = providerAction()
    fun accept(code: String) { action.run { read(parseProviderCode(code)) } }
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton({ control.scanQrCode { if (!it.isNullOrBlank()) accept(it) } }, enabled = !action.busy) { Text("扫码") }
        OutlinedButton({ action.run {
            files.select(FileKind.Photos) { file ->
                val code = decodeSettingsQrImage(file)
                providerRequire(!code.isNullOrBlank()) { "图片中没有可识别的二维码" }
                read(parseProviderCode(code))
            }
        } }, enabled = !action.busy) { Text("从图片导入") }
    }
    ProviderField("分享码", text, { text = it.take(250001) }, secret = true, multiline = true)
    Button({ accept(text) }, enabled = text.isNotBlank() && !action.busy) { Text("读取配置") }
    ProviderFeedback(action)
}

@Composable internal fun ProviderSharePanel(code: String, close: () -> Unit) {
    val context = LocalContext.current
    val action = providerAction()
    val bitmap by produceState<android.graphics.Bitmap?>(null, code) { value = pairingQrBitmap(code) }
    val image = bitmap
    AlertDialog(onDismissRequest = close, title = { Text("分享提供方配置") }, text = {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()), horizontalAlignment = Alignment.CenterHorizontally) {
            if (image != null) Image(image.asImageBitmap(), "提供方配置二维码", Modifier.fillMaxWidth().aspectRatio(1f))
            else if (code.length > 2300) Text("配置较长，请使用文本分享码。")
            Text("分享码包含 API 密钥和已保存的请求头。", style = MaterialTheme.typography.bodySmall)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextButton({ action.run {
                    val clip = ClipData.newPlainText("提供方分享码", code)
                    if (Build.VERSION.SDK_INT >= 33) clip.description.extras = PersistableBundle().apply {
                        putBoolean(android.content.ClipDescription.EXTRA_IS_SENSITIVE, true)
                    }
                    (context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(clip)
                    action.message = "已复制分享码"
                } }) { Text("复制分享码") }
                TextButton({ context.startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"; putExtra(Intent.EXTRA_TEXT, code)
                }, "分享提供方")) }) { Text("分享") }
            }
            ProviderFeedback(action)
        }
    }, confirmButton = { TextButton(close) { Text("完成") } })
}
