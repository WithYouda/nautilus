package com.nautilus.pythonprobe

import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.view.View
import android.webkit.CookieManager
import android.webkit.WebView
import android.widget.FrameLayout
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts.CreateDocument
import androidx.compose.ui.platform.ComposeView
import com.nautilus.compose.NativeRoomPanel
import com.nautilus.compose.ports.*
import java.io.IOException
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URL
import java.util.UUID
import kotlin.coroutines.resume
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import org.json.JSONObject

internal class ComposeHostBridge(
    private val activity: LocalAppActivity,
    private val root: FrameLayout,
    night: Boolean,
) : HostSessionPort, HostDraftPort, HostNavigationPort, HostClipboardPort, HostVoicePort, HostBrowserPort, HostExportPort {
    private val files = ComposeFilePicker(activity)
    private val inputEvents = MutableSharedFlow<VoiceEvent>(extraBufferCapacity = 32,
        onBufferOverflow = kotlinx.coroutines.channels.BufferOverflow.DROP_OLDEST)
    override val events = inputEvents.asSharedFlow()
    override val available get() = visible
    fun voiceEvent(e: JSONObject) {
        inputEvents.tryEmit(VoiceEvent(e.optString("type"), e.optString("text"), e.optDouble("level", 0.0).toFloat(),
            e.optString("code"), e.optString("message")))
    }
    override fun start() { if (visible) activity.studyVoice().start() }
    override fun stop() { if (visible) activity.studyVoice().stop() }
    override fun cancel() { if (visible) activity.studyVoice().cancel() }
    override fun openSettings() { if (visible) activity.studyVoice().openSettings() }
    override fun openExternal(url: String) {
        val uri = runCatching { java.net.URI(url) }.getOrNull() ?: return
        if (uri.scheme?.lowercase() !in setOf("http", "https") || uri.host.isNullOrBlank() || uri.userInfo != null) return
        try {
            activity.startActivity(android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse(uri.toASCIIString()))
                .addCategory(android.content.Intent.CATEGORY_BROWSABLE))
        } catch (_: android.content.ActivityNotFoundException) {
            android.widget.Toast.makeText(activity, "没有可用的浏览器", android.widget.Toast.LENGTH_SHORT).show()
        }
    }
    private val current = MutableStateFlow(HostSessionSnapshot("", null, null, 0, night, .22f, 9f))
    override val session = current.asStateFlow()
    private val lifecycle = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var binding: Job? = null
    private var drafts: DeviceDraftStore? = null
    private var overlay: ComposeView? = null
    private var page: WebView? = null
    val visible get() = overlay != null
    var bindingEpoch = 0L
        private set

    @Synchronized fun invalidate() {
        bindingEpoch++
        binding?.cancel()
        drafts = null
        current.value = current.value.copy(origin = "", profileId = null, ownerId = null,
            generation = current.value.generation + 1, composerGlassAlpha = .22f, composerGlassBlurDp = 9f)
        closeNativeRoom(false)
    }

    @Synchronized fun theme(night: Boolean) {
        if (current.value.isNight != night) current.value = current.value.copy(
            isNight = night)
    }

    // Bind only after WebView's cookie acknowledgement. The service may have rolled
    // a rejected switch back to a different profile than the one which was requested.
    fun ready(origin: String) {
        invalidate()
        val epoch = bindingEpoch
        val url = URL(origin)
        require(url.protocol == "http" && url.host == "127.0.0.1" && url.port in 1..65535 &&
            url.userInfo == null && url.file.isEmpty() && url.ref == null)
        binding = lifecycle.launch {
            val identity = withContext(Dispatchers.IO) {
                runCatching {
                    val cookie = CookieManager.getInstance().getCookie(origin) ?: return@runCatching null
                    val conn = URL(url, "/api/auth/status").openConnection(Proxy.NO_PROXY) as HttpURLConnection
                    try {
                        conn.instanceFollowRedirects = false
                        conn.connectTimeout = 5000
                        conn.readTimeout = 5000
                        conn.setRequestProperty("Cookie", cookie)
                        val data = conn.inputStream.bufferedReader().use { JSONObject(it.readText()) }
                        if (!data.getBoolean("authenticated")) return@runCatching null
                        val profile = HomeReadModel.activeProfileId(activity.filesDir.canonicalFile)
                        Triple(profile, data.getJSONObject("identity").getString("id"), cookie)
                    } finally { conn.disconnect() }
                }.getOrNull()
            } ?: return@launch
            synchronized(this@ComposeHostBridge) {
                if (bindingEpoch != epoch || CookieManager.getInstance().getCookie(origin) != identity.third) return@launch
                drafts = DeviceDraftStore(activity)
                current.value = current.value.copy(origin = origin, profileId = identity.first,
                    ownerId = identity.second, generation = current.value.generation + 1)
            }
        }
    }

    @Synchronized override fun cookieForOrigin(origin: String): String? =
        if (origin.isNotEmpty() && origin == current.value.origin) CookieManager.getInstance().getCookie(origin) else null

    @Synchronized override fun storeResponseCookies(origin: String, setCookies: List<String>) {
        if (origin.isEmpty() || origin != current.value.origin) return
        for (cookie in setCookies) CookieManager.getInstance().setCookie(origin, cookie)
        CookieManager.getInstance().flush()
    }

    @Synchronized override fun readDraft(key: String) = drafts?.read(key)
    @Synchronized override fun writeDraft(key: String, value: String) = drafts?.write(key, value) == true

    override fun requestRecovery() = activity.runOnUiThread { activity.recoverNativeRoom() }
    override fun copyText(label: String, text: String) {
        activity.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText(label, text))
    }

    private suspend fun chooseExport(name: String, mime: String): Uri? = withContext(Dispatchers.Main.immediate) {
        suspendCancellableCoroutine { pending ->
            lateinit var launcher: ActivityResultLauncher<String>
            launcher = activity.activityResultRegistry.register(UUID.randomUUID().toString(), CreateDocument(mime)) { uri ->
                launcher.unregister()
                if (pending.isActive) pending.resume(uri)
            }
            pending.invokeOnCancellation { activity.runOnUiThread { launcher.unregister() } }
            try { launcher.launch(name) } catch (e: Exception) { launcher.unregister(); throw e }
        }
    }

    override suspend fun saveBytes(fileName: String, mimeType: String, bytes: ByteArray): Boolean {
        val name = fileName.map { if (it.isISOControl() || it in "/\\:*?\"<>|") '_' else it }
            .joinToString("").trim().take(180).ifBlank { "Nautilus-export" }
        val resolver = activity.contentResolver
        val legacyUri = if (Build.VERSION.SDK_INT < 29) chooseExport(name, mimeType) ?: return false else null
        return withContext(Dispatchers.IO) {
            val uri = if (Build.VERSION.SDK_INT >= 29) {
                val values = ContentValues().apply {
                    put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                    put(MediaStore.MediaColumns.MIME_TYPE, mimeType)
                    put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
                    put(MediaStore.MediaColumns.IS_PENDING, 1)
                }
                resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) ?: throw IOException("下载目录不可用")
            } else requireNotNull(legacyUri)
            try {
                val stream = resolver.openOutputStream(uri, "wt") ?: throw IOException("无法写入文件")
                stream.use { it.write(bytes) }
                if (Build.VERSION.SDK_INT >= 29) {
                    val ready = ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }
                    if (resolver.update(uri, ready, null, null) != 1) throw IOException("文件保存失败")
                }
                true
            } catch (e: Exception) {
                runCatching {
                    if (legacyUri != null) DocumentsContract.deleteDocument(resolver, uri)
                    else resolver.delete(uri, null, null)
                }
                throw e
            }
        }
    }

    fun open(web: WebView, json: String, alpha: Float, blur: Float) {
        if (visible || session.value.ownerId == null) return
        val obj = runCatching { JSONObject(json) }.getOrNull() ?: return
        fun optional(key: String) = if (obj.isNull(key)) null else obj.getString(key)
        val request = NativeRoomRequest(optional("conversationId"), optional("title"), obj.optString("scope", "independent"),
            optional("targetId"), obj.optBoolean("newConversation"), optional("initialDraft"))
        if (request.scope !in setOf("independent", "global", "plan", "task")) return
        synchronized(this) {
            current.value = current.value.copy(composerGlassAlpha = alpha.takeIf { it.isFinite() }?.coerceIn(0f,1f) ?: .22f,
                composerGlassBlurDp = blur.takeIf { it.isFinite() }?.coerceIn(2f,22f) ?: 9f)
        }
        val view = ComposeView(activity)
        activity.studyVoice().cancel()
        overlay = view
        page = web
        view.setContent { NativeRoomPanel(request, this, this, this, this, this, files, this, this) }
        web.visibility = View.INVISIBLE
        root.setPadding(0, 0, 0, 0)
        root.addView(view, FrameLayout.LayoutParams(-1, -1))
        root.requestApplyInsets()
    }

    override fun closeNativeRoom(refreshWeb: Boolean) {
        val view = overlay ?: return
        activity.studyVoice().cancel()
        overlay = null
        root.removeView(view)
        view.disposeComposition()
        page?.let {
            it.visibility = View.VISIBLE
            if (refreshWeb) it.evaluateJavascript("window.dispatchEvent(new Event('nautilus:sync-refresh'))", null)
        }
        page = null
        activity.restoreWebInsets()
    }

    override fun openInWebRoom(conversationId: String?, scope: String, targetId: String?, newConversation: Boolean) {
        val web = page ?: return
        closeNativeRoom(false)
        val target = JSONObject().put("conversationId", conversationId).put("scope", scope)
            .put("targetId", targetId ?: JSONObject.NULL).put("newConversation", newConversation)
        web.evaluateJavascript("window.dispatchEvent(new CustomEvent('nautilus:open-web-room',{detail:$target}))", null)
    }

    fun destroy() {
        invalidate()
        lifecycle.cancel()
    }
}
