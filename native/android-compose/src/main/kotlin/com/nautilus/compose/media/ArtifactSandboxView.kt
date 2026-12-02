package com.nautilus.compose.media

import android.annotation.SuppressLint
import android.content.Context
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
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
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
private fun previewBrowser(context: Context) = WebView(context).apply {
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

@Composable
fun ArtifactSandboxView(artifact: InteractiveArtifact, clipboard: HostClipboardPort, modifier: Modifier = Modifier) {
    key(artifact.code) {
        val context = LocalContext.current
        val browser = remember(context) { previewBrowser(context) }
        var failed by remember { mutableStateOf(false) }
        var source by remember { mutableStateOf(false) }
        var expanded by remember { mutableStateOf(false) }
        DisposableEffect(browser) {
            onDispose {
                (browser.parent as? ViewGroup)?.removeView(browser)
                browser.stopLoading()
                browser.destroy()
            }
        }
        LaunchedEffect(browser, artifact.code) {
            try {
                val document = withContext(Dispatchers.IO) {
                    val modules = packagedModules.filterKeys { artifact.code.contains("\"$it\"") ||
                        artifact.code.contains("'$it'") || artifact.code.contains("\\\"$it\\\"") }.mapValues { (_, file) ->
                        context.assets.open("web/generative-libraries/$file.js").bufferedReader().use { it.readText() }
                    }
                    artifactDocument(artifact, modules)
                }
                browser.loadDataWithBaseURL(null, document, "text/html", "UTF-8", null)
            } catch (_: IOException) { failed = true }
        }
        val panel: @Composable (Modifier) -> Unit = { container ->
            Column(container.background(MaterialTheme.colorScheme.surface)) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Text(artifact.title, Modifier.weight(1f).padding(start = 12.dp), maxLines = 1, overflow = TextOverflow.Ellipsis)
                    TextButton({ source = !source }) { Text(if (source) "渲染作品" else "查看代码") }
                    if (source) IconButton({ clipboard.copyText(artifact.title, artifact.code) }) { Icon(Icons.Default.ContentCopy, "复制代码") }
                    IconButton({ expanded = !expanded }) {
                        Icon(if (expanded) Icons.Default.FullscreenExit else Icons.Default.Fullscreen, if (expanded) "退出全屏" else "全屏")
                    }
                }
                if (source) SelectionContainer {
                    Text(artifact.code, Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp), fontFamily = FontFamily.Monospace)
                } else if (failed) Text("作品组件加载失败。")
                else AndroidView(factory = { ctx ->
                    FrameLayout(ctx).also { frame ->
                        (browser.parent as? ViewGroup)?.removeView(browser)
                        frame.addView(browser, FrameLayout.LayoutParams(-1, -1))
                    }
                }, modifier = Modifier.fillMaxSize(), onRelease = { it.removeAllViews() })
            }
        }
        val inline = modifier.fillMaxWidth().height((artifact.height.coerceIn(150, 560) + 48).dp)
        if (expanded) {
            Spacer(inline)
            Dialog({ expanded = false }, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
                panel(Modifier.fillMaxSize().safeDrawingPadding())
            }
        } else panel(inline)
    }
}
