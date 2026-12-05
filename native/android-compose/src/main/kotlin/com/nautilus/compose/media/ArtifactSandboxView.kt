package com.nautilus.compose.media

import android.graphics.Bitmap
import android.graphics.Canvas
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import android.app.Activity
import android.content.ContextWrapper
import android.content.pm.ActivityInfo
import android.content.res.Configuration
import android.webkit.JavascriptInterface
import androidx.compose.animation.core.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.geometry.lerp
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInWindow
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.input.pointer.pointerInput
import kotlinx.coroutines.awaitCancellation
import androidx.activity.compose.BackHandler
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.room.overlayEase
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
import androidx.compose.ui.draw.clipToBounds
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
    class Entry<V>(val view: V, var loaded: Boolean = false) {
        var measuredHeight by mutableIntStateOf(0)
        var onTap: (() -> Unit)? = null
        var transferImage by mutableStateOf<Bitmap?>(null)
        var displayGeneration by mutableIntStateOf(0)
        var paintedGeneration by mutableIntStateOf(-1)
        var inline = true
        var bounds by mutableStateOf(Rect.Zero)
    }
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

internal fun measuredArtifactHeight(cssPixels: Int): Int? = cssPixels.takeIf { it in 120..3000 }?.coerceAtMost(2400)

private class ArtifactSignals(private val entry: ArtifactWebViewPool.Entry<WebView>) {
    @JavascriptInterface fun reportHeight(px: Int) {
        val height = measuredArtifactHeight(px) ?: return
        entry.view.post { if (entry.inline) entry.measuredHeight = height }
    }
    @JavascriptInterface fun onDoubleTap() { entry.view.post { entry.onTap?.invoke() } }
}

// Chromium retains its JS document on reparent, but can discard its compositor surface.
// Keep the last rendered pixels until the receiving viewport has drawn the same document.
private fun ArtifactWebViewPool.Entry<WebView>.freezeForTransfer() {
    if (view.width <= 0 || view.height <= 0) return
    val scale = kotlin.math.sqrt(2_000_000.0 / (view.width.toDouble() * view.height)).coerceAtMost(1.0).toFloat()
    val image = Bitmap.createBitmap((view.width * scale).toInt().coerceAtLeast(1),
        (view.height * scale).toInt().coerceAtLeast(1), Bitmap.Config.ARGB_8888)
    Canvas(image).apply {
        scale(scale, scale)
        translate(-view.scrollX.toFloat(), -view.scrollY.toFloat())
        view.draw(this)
    }
    transferImage = image
    displayGeneration++
}

private tailrec fun Context.activity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.activity()
    else -> null
}

@Composable private fun ArtifactButton(icon: ImageVector, label: String, studio: Boolean, action: () -> Unit) {
    val c = LocalNautilusColors.current
    Box((if (studio) Modifier.size(28.dp) else Modifier.size(22.dp, 20.dp)).clip(CircleShape)
        .clickable(onClick = action), contentAlignment = Alignment.Center) {
        Icon(icon, label, Modifier.size(if (studio) 16.dp else 12.5.dp), tint = c.inkSecondary)
    }
}

@Composable
fun ArtifactSandboxView(artifact: InteractiveArtifact, clipboard: HostClipboardPort, modifier: Modifier = Modifier, immersiveMode: Boolean = false) {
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
        val host = LocalArtifactStudio.current
        val full = host.session?.entry === entry
        val reduce = reducedMotion()
        fun openStudio() {
            if (entry.bounds.width > 0 && host.session == null) {
                if (!source) entry.freezeForTransfer()
                browser.clearFocus()
                entry.inline = false
                host.session = StudioSession(entry, artifact, clipboard, source) { source = !immersiveMode && it }
            }
        }
        DisposableEffect(entry, immersiveMode, full) {
            entry.onTap = if (immersiveMode && !full) ::openStudio else null
            onDispose { entry.onTap = null }
        }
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
                browser.addJavascriptInterface(ArtifactSignals(entry), "NautilusArtifact")
                browser.loadDataWithBaseURL(null, document, "text/html", "UTF-8", null)
                entry.loaded = true
            } catch (_: IOException) { failed = true }
        }
        val height by animateDpAsState((entry.measuredHeight.takeIf { it > 0 } ?: artifact.height.coerceIn(150, 2400)).dp,
            tween(if (reduce) 0 else 180, easing = overlayEase), label = "作品高度")
        val shape = RoundedCornerShape(12.dp)
        val codeButton: @Composable (Boolean) -> Unit = { studio ->
            ArtifactButton(if (source) StudyIcons.PanelsTopLeft else StudyIcons.CodeXml,
                if (source) "渲染作品" else "作品代码", studio) { source = !source }
        }
        val copyButton: @Composable (Boolean) -> Unit = { studio ->
            ArtifactButton(if (copied) StudyIcons.Check else StudyIcons.Copy, "复制代码", studio) {
                clipboard.copyText(artifact.title, artifact.code)
                copied = true
            }
        }
        Box(modifier.fillMaxWidth().height(height).onGloballyPositioned {
            val pos = it.positionInWindow()
            entry.bounds = Rect(pos.x, pos.y, pos.x + it.size.width, pos.y + it.size.height)
        }.clip(shape).border(1.dp, c.line, shape)) {
            ArtifactPanel(artifact, entry, source, failed, attach = !full, studio = false, Modifier.fillMaxSize())
            if (!immersiveMode && !full) {
                val surface = if (c.card == Color.White) Color.White.copy(.84f) else Color(0xCC141F2E)
                Row(Modifier.align(Alignment.TopEnd).padding(top = 8.dp, end = 8.dp)
                    .height(24.dp).shadow(2.dp, CircleShape).background(surface, CircleShape)
                    .border(1.dp, c.line, CircleShape).padding(horizontal = 3.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    if (source) { copyButton(false); Spacer(Modifier.size(1.dp, 10.dp).background(c.line)) }
                    codeButton(false)
                    Spacer(Modifier.size(1.dp, 10.dp).background(c.line))
                    ArtifactButton(StudyIcons.Maximize2, "全屏", false, ::openStudio)
                }
            }
        }
    }
}

internal class StudioSession(
    val entry: ArtifactWebViewPool.Entry<WebView>, val artifact: InteractiveArtifact, val clipboard: HostClipboardPort,
    val initialSource: Boolean, val returnSource: (Boolean) -> Unit,
)

internal class ArtifactStudioHost {
    var session by mutableStateOf<StudioSession?>(null)
}
internal val LocalArtifactStudio = staticCompositionLocalOf { ArtifactStudioHost() }

@Composable
private fun ArtifactPanel(artifact: InteractiveArtifact, entry: ArtifactWebViewPool.Entry<WebView>, source: Boolean, failed: Boolean,
                          attach: Boolean, studio: Boolean, modifier: Modifier) {
    val c = LocalNautilusColors.current
    val browser = entry.view
    Box(modifier.background(c.card)) {
        if (source) SelectionContainer {
            Text(artifact.code, Modifier.fillMaxSize().verticalScroll(rememberScrollState())
                .padding(start = 12.dp, end = 12.dp, top = if (studio) 12.dp else 36.dp, bottom = 12.dp),
                fontFamily = FontFamily.Monospace)
        } else if (failed) Text("作品组件加载失败。")
        else AndroidView(factory = { FrameLayout(it) }, modifier = Modifier.fillMaxSize(), update = { frame ->
            frame.tag = if (attach) browser else null
            if (attach && browser.parent !== frame) frame.post {
                // Reparenting a focused WebView runs Android focus search. Run after
                // Compose placement so LazyColumn can safely remeasure for focus.
                if (frame.tag === browser && frame.isAttachedToWindow && browser.parent !== frame) {
                    (browser.parent as? ViewGroup)?.removeView(browser)
                    browser.settings.offscreenPreRaster = true
                    browser.setLayerType(View.LAYER_TYPE_HARDWARE, null)
                    frame.addView(browser, FrameLayout.LayoutParams(-1, -1))
                    if (entry.transferImage != null) {
                        val generation = entry.displayGeneration
                        browser.postVisualStateCallback(generation.toLong(), object : WebView.VisualStateCallback() {
                            override fun onComplete(requestId: Long) {
                                browser.postOnAnimation { browser.postOnAnimation {
                                    if (entry.displayGeneration == generation && browser.parent === frame && frame.tag === browser) {
                                        entry.paintedGeneration = generation
                                        if (!studio) entry.transferImage = null
                                    }
                                } }
                            }
                        })
                    }
                }
            }
        }, onRelease = { frame ->
            frame.tag = null
            android.os.Handler(android.os.Looper.getMainLooper()).post {
                if (browser.parent === frame) {
                    frame.removeView(browser)
                    browser.settings.offscreenPreRaster = false
                    browser.setLayerType(View.LAYER_TYPE_NONE, null)
                }
            }
        })
        if (!source && (!attach || entry.paintedGeneration != entry.displayGeneration)) {
            entry.transferImage?.let { image ->
                Image(image.asImageBitmap(), null, Modifier.matchParentSize(), contentScale = ContentScale.FillBounds)
            }
        }
    }
}

@Composable
internal fun ArtifactStudioLayer(pool: ArtifactWebViewPool<WebView>, content: @Composable () -> Unit) {
    val host = remember(pool) { ArtifactStudioHost() }
    CompositionLocalProvider(LocalArtifactPool provides pool, LocalArtifactStudio provides host) {
        Box(Modifier.fillMaxSize()) {
            Box(if (host.session == null) Modifier else Modifier.clearAndSetSemantics { }) { content() }
            ArtifactStudio(host)
        }
    }
}

@Composable
private fun ArtifactStudio(host: ArtifactStudioHost) {
    val session = host.session ?: return
    key(session) {
        val c = LocalNautilusColors.current
        val context = LocalContext.current
        val act = remember(context) { context.activity() }
        val priorOrientation = remember { act?.requestedOrientation }
        val reduce = reducedMotion()
        val morph = remember { Animatable(0f) }
        var closing by remember { mutableStateOf(false) }
        var fullSize by remember { mutableStateOf(false) }
        var source by remember { mutableStateOf(session.initialSource) }
        var copied by remember { mutableStateOf(false) }
        val density = LocalDensity.current
        var root by remember { mutableStateOf(androidx.compose.ui.geometry.Offset.Zero) }
        DisposableEffect(session) { onDispose {
            session.entry.inline = true
            if (priorOrientation != null) act?.requestedOrientation = priorOrientation
        } }
        fun close() {
            if (!source) session.entry.freezeForTransfer()
            session.entry.view.clearFocus()
            if (priorOrientation != null) act?.requestedOrientation = priorOrientation
            closing = true
        }
        BackHandler { close() }
        LaunchedEffect(closing) {
            morph.animateTo(if (closing) 0f else 1f, tween(if (reduce) 0 else 340, easing = overlayEase))
            if (closing) { session.returnSource(source); host.session = null }
            else fullSize = true
        }
        LaunchedEffect(copied) { if (copied) { delay(2000); copied = false } }
        BoxWithConstraints(Modifier.fillMaxSize().onGloballyPositioned { root = it.positionInWindow() }
            .pointerInput(Unit) { awaitCancellation() }) {
            val t = morph.value
            val target = Rect(0f, 0f, constraints.maxWidth.toFloat(), constraints.maxHeight.toFloat())
            val bounds = lerp(session.entry.bounds.translate(-root), target, t)
            Spacer(Modifier.fillMaxSize().background(Color.Black.copy(alpha = .34f * t)))
            Column(Modifier.wrapContentSize(Alignment.TopStart, unbounded = true)
                .offset { IntOffset(kotlin.math.round(bounds.left).toInt(), kotlin.math.round(bounds.top).toInt()) }
                .requiredSize(with(density) { bounds.width.toDp() }, with(density) { bounds.height.toDp() })
                .clip(RoundedCornerShape(12.dp * (1f - t))).background(c.card)) {
                val top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding()
                Box(Modifier.fillMaxWidth().height((46.dp + top) * t).clipToBounds().graphicsLayer { alpha = t }) {
                    Row(Modifier.fillMaxWidth().padding(top = top, start = 8.dp, end = 8.dp).height(46.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                        ArtifactButton(StudyIcons.Minimize2, "退出全屏", true, ::close)
                        Text(session.artifact.title, Modifier.weight(1f), color = c.ink, fontWeight = FontWeight.Bold,
                            fontSize = 13.5.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (source) ArtifactButton(if (copied) StudyIcons.Check else StudyIcons.Copy, "复制代码", true) {
                            session.clipboard.copyText(session.artifact.title, session.artifact.code); copied = true
                        }
                        ArtifactButton(if (source) StudyIcons.PanelsTopLeft else StudyIcons.CodeXml,
                            if (source) "渲染作品" else "作品代码", true) { source = !source }
                        val landscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
                        ArtifactButton(StudyIcons.RotateCw, "旋转屏幕", true) {
                            act?.requestedOrientation = if (landscape) ActivityInfo.SCREEN_ORIENTATION_PORTRAIT else ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
                        }
                    }
                }
                HorizontalDivider(color = c.line, thickness = 1.dp * t)
                ArtifactPanel(session.artifact, session.entry, source, false, fullSize && !closing, true,
                    Modifier.fillMaxSize().navigationBarsPadding())
            }
        }
    }
}
