package com.nautilus.compose.media

import android.annotation.SuppressLint
import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.draw.clip
import com.nautilus.compose.room.StudyIcons
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.delay
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.*
import com.nautilus.compose.ports.HostClipboardPort
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayInputStream
import java.io.IOException

private val packagedModules = mapOf(
    "three" to "three", "three/addons/controls/OrbitControls.js" to "orbit-controls",
    "three/examples/jsm/controls/OrbitControls.js" to "orbit-controls", "d3" to "d3",
    "chart.js" to "chart-js", "chart.js/auto" to "chart-js", "gsap" to "gsap",
)

@SuppressLint("SetJavaScriptEnabled")
@Suppress("DEPRECATION")
private fun previewBrowser(context: Context, bgArgb: Int) = WebView(context).apply {
    setBackgroundColor(bgArgb)
    settings.apply {
        javaScriptEnabled = true
        allowFileAccess = false
        allowContentAccess = false
        allowFileAccessFromFileURLs = false
        allowUniversalAccessFromFileURLs = false
        blockNetworkLoads = true
        domStorageEnabled = false
        databaseEnabled = false
        setGeolocationEnabled(false)
        javaScriptCanOpenWindowsAutomatically = false
        // Route new-window requests to the default WebChromeClient, which rejects them.
        setSupportMultipleWindows(true)
        mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        cacheMode = WebSettings.LOAD_NO_CACHE
    }
    importantForAutofill = android.view.View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
    isHorizontalScrollBarEnabled = false
    isVerticalScrollBarEnabled = false
    webViewClient = object : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true
        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
            if (allowsArtifactResource(request.url.toString())) null
            else WebResourceResponse("text/plain", "UTF-8", 403, "Blocked", emptyMap(), ByteArrayInputStream(byteArrayOf()))
    }
}

/** Each room owns the instances; detaching a viewport must preserve its document and JS state. */
internal class ArtifactWebViewPool<V>(private val dispose: (V) -> Unit) {
    class Entry<V>(val view: V, var loaded: Boolean = false)
    private val entries = mutableMapOf<String, Entry<V>>()
    fun acquire(key: String, create: () -> V): Entry<V> = entries.getOrPut(key) { Entry(create()) }
    fun close() {
        entries.values.forEach { dispose(it.view) }
        entries.clear()
    }
}

internal val LocalArtifactPool = staticCompositionLocalOf<ArtifactWebViewPool<WebView>> { error("Missing room") }

internal fun roomArtifactPool() = ArtifactWebViewPool<WebView> { view ->
    (view.parent as? ViewGroup)?.removeView(view)
    view.stopLoading()
    view.destroy()
}

@Composable private fun ArtifactButton(icon: ImageVector, label: String, action: () -> Unit) {
    val c = LocalNautilusColors.current
    val shape = RoundedCornerShape(6.dp)
    val line = if (c.card == Color.White) Color(0xFFDFE3E8) else Color.White.copy(alpha = .15f)
    Box(Modifier.size(34.dp).clip(shape).background(c.card).border(1.dp, line, shape)
        .clickable(onClick = action), contentAlignment = Alignment.Center) {
        Icon(icon, label, Modifier.size(16.dp), tint = c.inkSecondary)
    }
}

@Composable
fun ArtifactSandboxView(artifact: InteractiveArtifact, clipboard: HostClipboardPort, modifier: Modifier = Modifier) {
    key(artifact.code) {
        val context = LocalContext.current
        val c = LocalNautilusColors.current
        val bg = c.card.toArgb()
        val pool = LocalArtifactPool.current
        // Include the composable occurrence so identical fences in distinct messages can coexist.
        val occurrence = currentCompositeKeyHashCode
        val artifactKey = remember(artifact.code, occurrence) {
            val digest = java.security.MessageDigest.getInstance("SHA-256").digest(artifact.code.toByteArray())
            "$occurrence:${artifact.title}:" + android.util.Base64.encodeToString(digest, android.util.Base64.NO_WRAP)
        }
        val entry = remember(pool, artifactKey) { pool.acquire(artifactKey) { previewBrowser(context, bg) } }
        val browser = entry.view
        LaunchedEffect(browser, bg) { browser.setBackgroundColor(bg) }
        var copied by remember { mutableStateOf(false) }
        LaunchedEffect(copied) { if (copied) { delay(2000); copied = false } }
        var failed by remember { mutableStateOf(false) }
        var source by remember { mutableStateOf(false) }
        var expanded by remember { mutableStateOf(false) }
        LaunchedEffect(entry) {
            if (entry.loaded) return@LaunchedEffect
            try {
                val document = withContext(Dispatchers.IO) {
                    val modules = packagedModules.filterKeys { artifact.code.contains("\"$it\"") ||
                        artifact.code.contains("'$it'") || artifact.code.contains("\\\"$it\\\"") }.mapValues { (_, file) ->
                        context.assets.open("generative-libraries/$file.js").bufferedReader().use { it.readText() }
                    }
                    artifactDocument(artifact, modules)
                }
                browser.loadDataWithBaseURL(null, document, "text/html", "UTF-8", null)
                entry.loaded = true
            } catch (_: IOException) { failed = true }
        }
        val panel: @Composable (Modifier) -> Unit = { container ->
            Column(container.background(c.card)) {
                Row(Modifier.fillMaxWidth().padding(bottom = 5.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.End)) {
                    if (source) ArtifactButton(if (copied) StudyIcons.Check else StudyIcons.Copy, "复制代码") {
                        clipboard.copyText(artifact.title, artifact.code)
                        copied = true
                    }
                    ArtifactButton(if (source) StudyIcons.PanelsTopLeft else StudyIcons.CodeXml,
                        if (source) "渲染作品" else "作品代码") { source = !source }
                    ArtifactButton(if (expanded) StudyIcons.Minimize2 else StudyIcons.Maximize2,
                        if (expanded) "退出全屏" else "全屏") { expanded = !expanded }
                }
                if (source) SelectionContainer {
                    Text(artifact.code, Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp), fontFamily = FontFamily.Monospace)
                } else if (failed) Text("作品组件加载失败。")
                else AndroidView(factory = { ctx ->
                    FrameLayout(ctx).also { frame ->
                        (browser.parent as? ViewGroup)?.removeView(browser)
                        // Haze samples this surface again through a small composer-sized clip.
                        // Keep a complete GPU raster for the visible browser across both draws.
                        browser.settings.offscreenPreRaster = true
                        browser.setLayerType(View.LAYER_TYPE_HARDWARE, null)
                        frame.addView(browser, FrameLayout.LayoutParams(-1, -1))
                    }
                }, modifier = Modifier.fillMaxSize(), onRelease = { frame ->
                    if (browser.parent === frame) {
                        frame.removeView(browser)
                        browser.settings.offscreenPreRaster = false
                        browser.setLayerType(View.LAYER_TYPE_NONE, null)
                    }
                })
            }
        }
        val inline = modifier.fillMaxWidth().height((artifact.height.coerceIn(150, 560) + 39).dp)
        if (expanded) {
            Spacer(inline)
            Dialog({ expanded = false }, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
                panel(Modifier.fillMaxSize().safeDrawingPadding())
            }
        } else panel(inline)
    }
}
