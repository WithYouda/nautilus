package com.nautilus.pythonprobe

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.provider.Settings
import android.widget.Toast
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts.CreateDocument
import androidx.activity.result.contract.ActivityResultContracts.StartActivityForResult
import android.graphics.drawable.Animatable
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.LayerDrawable
import android.view.Gravity
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.compose.ui.platform.ComposeView
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.nautilus.compose.NautilusRootApp
import com.nautilus.compose.ports.*
import com.nautilus.compose.settings.SettingsTransferHost
import java.io.IOException
import java.net.HttpCookie
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URI
import java.net.URL
import java.util.UUID
import java.util.concurrent.CompletableFuture
import kotlin.math.roundToInt
import kotlin.coroutines.resume
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import org.json.JSONArray
import org.json.JSONObject

internal class ComposeHostBridge(
    private val activity: LocalAppActivity,
    night: Boolean,
) : HostSessionPort, HostDraftPort, HostClipboardPort, HostVoicePort, HostFilePort by ComposeFilePicker(activity), HostBrowserPort, HostExportPort,
    HostHomePort, HostAppControlPort, SettingsTransferHost {
    private val preferences = activity.getSharedPreferences("nautilus-ui", Context.MODE_PRIVATE)
    private val current = MutableStateFlow(withAppearance(HostSessionSnapshot("", null, null, 0, night, .22f, 9f, 1.5f)))
    override val session = current.asStateFlow()
    private val lifecycle = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var sessionJobs = SupervisorJob(lifecycle.coroutineContext[Job])
    private var drafts: DeviceDraftStore? = null
    private var runtimeFailed by mutableStateOf(false)
    private var allowColdSnapshot = true

    // This jar is memory-only and is replaced on every binding, even for a reused loopback port.
    private val cookies = mutableMapOf<String, MutableMap<String, HttpCookie>>()
    private val inputEvents = MutableSharedFlow<VoiceEvent>(extraBufferCapacity = 32,
        onBufferOverflow = kotlinx.coroutines.channels.BufferOverflow.DROP_OLDEST)
    override val events = inputEvents.asSharedFlow()
    override val available get() = connected
    val connected get() = current.value.ownerId != null
    val generation get() = current.value.generation

    private var launchCover: FrameLayout? = null
    private var revealing = false
    @Volatile private var prefetchedSnapshot: CompletableFuture<String>? = null
    private val createdAtMs = android.os.SystemClock.elapsedRealtime()
    private var coverStartedAtMs = createdAtMs

    private fun splashMinDurationMs(): Long {
        val scale = runCatching {
            Settings.Global.getFloat(activity.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f)
        }.getOrDefault(1f)
        if (scale <= 0f) return 0L
        // Let C4 harmonic rings snap-in (755ms) + lock-in ripple (~1000ms) play completely before revealing Home.
        return (960f * scale.coerceIn(0.25f, 1.5f)).roundToInt().toLong()
    }

    @JvmOverloads
    fun mount(snapshotFuture: CompletableFuture<String>? = null) {
        prefetchedSnapshot = snapshotFuture
        val base = if (current.value.isNight) 0xff0f1722.toInt() else android.graphics.Color.WHITE
        val art = activity.resources.getIdentifier("nautilus_splash_c4", "drawable", activity.packageName)
        fun launchSurface(): android.graphics.drawable.Drawable {
            val background = ColorDrawable(base)
            if (art == 0) return background
            val emblem = activity.getDrawable(art) ?: return background
            return LayerDrawable(arrayOf(background, emblem)).apply {
                val side = (288 * activity.resources.displayMetrics.density).roundToInt()
                setLayerSize(1, side, side)
                setLayerGravity(1, Gravity.CENTER)
            }
        }

        // The window and first native frame carry the same C4 artwork as Android's splash.
        activity.window.setBackgroundDrawable(launchSurface())
        val root = FrameLayout(activity)
        val cover = FrameLayout(activity).apply {
            background = launchSurface()
            isClickable = true
            importantForAccessibility = android.view.View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        }
        launchCover = cover
        root.addView(cover, FrameLayout.LayoutParams(-1, -1))
        activity.setContentView(root)
        coverStartedAtMs = android.os.SystemClock.elapsedRealtime()
        ((cover.background as? LayerDrawable)?.getDrawable(1) as? Animatable)?.start()
        val attachHome = Runnable {
            if (activity.isDestroyed || activity.isFinishing) return@Runnable
            val compose = ComposeView(activity)
            compose.setContent {
                val identity by session.collectAsState()
                NautilusRootApp(this, this, this, this, this, this, this, this, this,
                    identity.ownerId != null, runtimeFailed)
            }
            root.addView(compose, 0, FrameLayout.LayoutParams(-1, -1))
        }
        // Attach ComposeView on the next UI message without waiting an extra frame-commit roundtrip.
        root.post(attachHome)
    }

    override fun firstContentReady() {
        val cover = launchCover ?: return
        if (revealing) return
        revealing = true
        val decor = activity.window.decorView
        val finishReveal = Runnable {
            if (launchCover !== cover) return@Runnable
            ((cover.background as? LayerDrawable)?.getDrawable(1) as? Animatable)?.stop()
            (cover.parent as? ViewGroup)?.removeView(cover)
            launchCover = null
            activity.window.setBackgroundDrawable(ColorDrawable(if (current.value.isNight) 0xff0f1722.toInt() else android.graphics.Color.WHITE))
            LocalRuntimeService.recordHostTime("home-revealed", android.os.SystemClock.elapsedRealtime() - createdAtMs)
        }
        val startReveal = Runnable {
            if (launchCover !== cover || activity.isDestroyed || activity.isFinishing) return@Runnable
            val minMs = splashMinDurationMs()
            val remaining = (coverStartedAtMs + minMs) - android.os.SystemClock.elapsedRealtime()
            val fadeOut = Runnable {
                if (launchCover !== cover || activity.isDestroyed || activity.isFinishing) return@Runnable
                cover.isClickable = false
                if (minMs == 0L) finishReveal.run()
                else cover.animate().alpha(0f).setDuration(140L).withLayer().withEndAction(finishReveal).start()
            }
            if (remaining > 0L) decor.postDelayed(fadeOut, remaining) else fadeOut.run()
        }
        if (Build.VERSION.SDK_INT >= 29 && decor.isHardwareAccelerated) {
            decor.viewTreeObserver.registerFrameCommitCallback(startReveal)
            decor.invalidate()
        } else decor.postOnAnimation { decor.postOnAnimation(startReveal) }
    }

    fun voiceEvent(e: JSONObject) {
        inputEvents.tryEmit(VoiceEvent(e.optString("type"), e.optString("text"), e.optDouble("level", 0.0).toFloat(),
            e.optString("code"), e.optString("message")))
    }
    override fun start() { if (connected) activity.studyVoice().start() }
    override fun stop() = activity.studyVoice().stop()
    override fun cancel() = activity.studyVoice().cancel()
    override fun openSettings() = activity.studyVoice().openSettings()

    @Synchronized fun invalidate() {
        allowColdSnapshot = false
        prefetchedSnapshot = null
        sessionJobs.cancel()
        sessionJobs = SupervisorJob(lifecycle.coroutineContext[Job])
        activity.studyVoice().cancel()
        cookies.clear()
        drafts = null
        runtimeFailed = false
        current.value = withAppearance(current.value.copy(origin = "", profileId = null, ownerId = null,
            resetEpoch = current.value.resetEpoch + 1, generation = generation + 1))
    }

    fun failed() { runtimeFailed = true }

    /**
     * Immediately bind to the in-process NativeGatewayServer using the verified sealed
     * fast-boot session cookie so every screen and tap works before Python finishes booting.
     */
    fun bindFastBoot(origin: String, cookie: String, profileId: String, ownerId: String) {
        val url = runCatching { URL(origin) }.getOrNull() ?: return
        if (url.protocol != "http" || url.host != "127.0.0.1" || url.port !in 1..65535 ||
            origin != "http://127.0.0.1:${url.port}") return
        val jar = mutableMapOf<String, HttpCookie>()
        acceptCookies(jar, listOf(cookie))
        if (!jar.containsKey("nautilus_session")) return
        synchronized(this) {
            if (!allowColdSnapshot || connected) return
            cookies[origin] = jar
            if (drafts == null) drafts = DeviceDraftStore(activity)
            current.value = withAppearance(current.value.copy(origin = origin, profileId = profileId,
                ownerId = ownerId, generation = generation + 1))
        }
        LocalRuntimeService.recordHostTime("ui-ready-fast", android.os.SystemClock.elapsedRealtime() - createdAtMs)
    }

    @JvmOverloads
    fun bindLaunch(origin: String, cookie: String, binderProfileId: String? = null, binderOwnerId: String? = null) {
        val url = URL(origin)
        require(url.protocol == "http" && url.host == "127.0.0.1" && url.port in 1..65535 &&
            origin == "http://127.0.0.1:${url.port}")
        val jar = mutableMapOf<String, HttpCookie>()
        acceptCookies(jar, listOf(cookie))
        require(jar.containsKey("nautilus_session"))
        val epoch = generation
        if (!binderProfileId.isNullOrBlank() && !binderOwnerId.isNullOrBlank()) {
            // Trusted private Binder reply already supplies verified identity + profile; skip extra HTTP roundtrip.
            synchronized(this) {
                if (generation != epoch) return
                cookies[origin] = jar
                activity.rememberHomeSession(header(jar))
                if (drafts == null) drafts = DeviceDraftStore(activity)
                val cur = current.value
                val sameSession = cur.origin == origin && cur.profileId == binderProfileId && cur.ownerId == binderOwnerId
                if (!sameSession) {
                    current.value = withAppearance(cur.copy(origin = origin, profileId = binderProfileId,
                        ownerId = binderOwnerId, generation = epoch + 1))
                }
            }
            LocalRuntimeService.recordHostTime("ui-ready-live", android.os.SystemClock.elapsedRealtime() - createdAtMs)
            activity.sessionReady()
            return
        }
        lifecycle.launch(sessionJobs) {
            try {
                val result = withContext(Dispatchers.IO) {
                    val conn = URL(url, "/api/auth/status").openConnection(Proxy.NO_PROXY) as HttpURLConnection
                    try {
                        conn.instanceFollowRedirects = false
                        conn.connectTimeout = 5000
                        conn.readTimeout = 5000
                        conn.setRequestProperty("Cookie", header(jar))
                        val data = conn.inputStream.bufferedReader().use { JSONObject(it.readText()) }
                        check(data.getBoolean("authenticated"))
                        acceptCookies(jar, conn.headerFields.entries.filter { it.key.equals("Set-Cookie", true) }.flatMap { it.value })
                        check(jar.containsKey("nautilus_session"))
                        val profile = HomeReadModel.activeProfileId(activity.filesDir.canonicalFile)
                        Triple(profile, data.getJSONObject("identity").getString("id"), DeviceDraftStore(activity))
                    } finally { conn.disconnect() }
                }
                synchronized(this@ComposeHostBridge) {
                    if (generation != epoch) return@launch
                    cookies[origin] = jar
                    activity.rememberHomeSession(header(jar))
                    drafts = result.third
                    val cur = current.value
                    val sameSession = cur.origin == origin && cur.profileId == result.first && cur.ownerId == result.second
                    if (!sameSession) {
                        current.value = withAppearance(cur.copy(origin = origin, profileId = result.first,
                            ownerId = result.second, generation = epoch + 1))
                    }
                }
                LocalRuntimeService.recordHostTime("ui-ready-live", android.os.SystemClock.elapsedRealtime() - createdAtMs)
                activity.sessionReady()
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { if (generation == epoch) activity.sessionFailed() }
        }
    }

    private fun acceptCookies(jar: MutableMap<String, HttpCookie>, values: List<String>) {
        for (value in values) {
            val parsed = runCatching { HttpCookie.parse(value) }.getOrNull() ?: continue
            for (cookie in parsed) {
                // Host ports have origin granularity. Never broaden a server's path, domain or TLS scope.
                if (cookie.secure || (cookie.path != null && cookie.path != "/") ||
                    (cookie.domain != null && cookie.domain != "127.0.0.1")) continue
                if (cookie.hasExpired() || cookie.value.isNullOrEmpty()) jar.remove(cookie.name)
                else if (cookie.value.none { it <= ' ' || it == ';' || it == '\u007f' }) jar[cookie.name] = cookie
            }
        }
    }

    private fun header(jar: Map<String, HttpCookie>) = jar.values.filterNot { it.hasExpired() }
        .joinToString("; ") { "${it.name}=${it.value}" }

    @Synchronized override fun cookieForOrigin(origin: String): String? =
        if (origin == current.value.origin) cookies[origin]?.let(::header)?.takeIf(String::isNotEmpty) else null

    @Synchronized override fun storeResponseCookies(origin: String, setCookies: List<String>) {
        if (origin != current.value.origin) return
        val jar = cookies[origin] ?: return
        acceptCookies(jar, setCookies)
        activity.rememberHomeSession(header(jar))
    }

    @Synchronized override fun readDraft(key: String) = drafts?.read(key)
    @Synchronized override fun writeDraft(key: String, value: String) = drafts?.write(key, value) == true

    override fun peekHomeSnapshotJson(): String? {
        val future = synchronized(this) {
            if (!allowColdSnapshot && !connected) return null
            prefetchedSnapshot
        } ?: return null
        return if (future.isDone) runCatching { future.getNow(null) }.getOrNull() else null
    }

    override suspend fun readHomeSnapshotJson(): String? {
        val (epoch, future) = synchronized(this) {
            if (!allowColdSnapshot && !connected) return null
            generation to prefetchedSnapshot
        }
        return withContext(Dispatchers.IO) {
            if (future != null) {
                val prefetched = runCatching { future.get() }.getOrNull()
                if (prefetched != null) {
                    return@withContext synchronized(this@ComposeHostBridge) {
                        prefetched.takeIf { allowColdSnapshot || generation == epoch }
                    }
                }
            }
            val home = HomeReadModel.read(activity) ?: return@withContext null
            val week = home.week
            val json = JSONObject().put("teacher", home.teacher).put("timezone", home.timezone)
                .put("todaySummary", home.todaySummary).put("todayTitle", home.todayTitle)
                .put("resumeSummary", home.resumeSummary).put("teacherSummary", home.teacherSummary)
                .put("week", JSONObject().put("first", week.first).put("last", week.last)
                    .put("seconds", week.seconds).put("days", week.days).put("bins", JSONArray(week.bins))
                    .put("segments", JSONArray(week.segments))).toString()
            synchronized(this@ComposeHostBridge) { json.takeIf { allowColdSnapshot || generation == epoch } }
        }
    }

    override fun requestRecovery() = activity.runOnUiThread { activity.recoverSession() }
    override fun copyText(label: String, text: String) {
        activity.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText(label, text))
    }

    override fun setTheme(isNight: Boolean) {
        activity.applyNativeTheme(isNight)
        synchronized(this) { current.value = current.value.copy(isNight = isNight) }
    }
    override fun switchProfile(profileId: String) = activity.switchProfile(profileId)
    override fun restartRuntime() = activity.restartRuntime()
    override fun restartForImport(token: String) = activity.restartForImport(token)

    override fun readNativePreference(key: String): String? = preferences.getString(key, null)
    override fun writeNativePreference(key: String, value: String?) {
        preferences.edit().putString(key, value).apply()
        synchronized(this) {
            if (key == appearanceKey(current.value)) current.value = withAppearance(current.value)
        }
    }
    private fun appearanceKey(snapshot: HostSessionSnapshot) = "nautilus.study-room.theme.v1:" + (snapshot.ownerId ?: "device")
    private fun withAppearance(snapshot: HostSessionSnapshot): HostSessionSnapshot {
        val values = readNativePreference(appearanceKey(snapshot))?.let { runCatching { JSONObject(it) }.getOrNull() }
        return snapshot.withAppearancePreferences(values)
    }

    override fun openExternal(url: String) {
        val uri = runCatching { URI(url) }.getOrNull() ?: return
        if (uri.scheme?.lowercase() !in setOf("http", "https") || uri.host.isNullOrBlank() || uri.userInfo != null) return
        openIntent(Intent(Intent.ACTION_VIEW, Uri.parse(uri.toASCIIString())).addCategory(Intent.CATEGORY_BROWSABLE), "没有可用的浏览器")
    }
    override fun openSystemSettings(section: String) {
        val intent = if (section == "notifications") Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(Settings.EXTRA_APP_PACKAGE, activity.packageName)
        else Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", activity.packageName, null))
        openIntent(intent, "无法打开系统设置")
    }
    private fun openIntent(intent: Intent, failure: String) {
        try { activity.startActivity(intent) }
        catch (_: android.content.ActivityNotFoundException) { Toast.makeText(activity, failure, Toast.LENGTH_SHORT).show() }
    }

    override fun scanQrCode(onResult: (String?) -> Unit) {
        pick(Intent("com.google.zxing.client.android.SCAN").putExtra("SCAN_MODE", "QR_CODE_MODE"), onResult) {
            it.getStringExtra("SCAN_RESULT")
        }
    }

    override fun pickSafDirectory(onResult: (String?) -> Unit) {
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).putExtra(Intent.EXTRA_LOCAL_ONLY, true)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
        pick(intent, onResult) { result ->
            val tree = result.data ?: return@pick null
            SafVaultAccess(activity).expectedPath(tree.toString())
            require(result.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION != 0)
            activity.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            tree.toString()
        }
    }

    private fun pick(intent: Intent, onResult: (String?) -> Unit, read: (Intent) -> String?) {
        lifecycle.launch(sessionJobs) {
            val result = try {
                suspendCancellableCoroutine<String?> { pending ->
                    lateinit var launcher: ActivityResultLauncher<Intent>
                    launcher = activity.activityResultRegistry.register(UUID.randomUUID().toString(), StartActivityForResult()) {
                        launcher.unregister()
                        val value = if (it.resultCode == Activity.RESULT_OK) it.data?.let { data -> runCatching { read(data) }.getOrNull() } else null
                        if (pending.isActive) pending.resume(value)
                    }
                    pending.invokeOnCancellation { activity.runOnUiThread { launcher.unregister() } }
                    try { launcher.launch(intent) } catch (error: Exception) { launcher.unregister(); throw error }
                }
            } catch (cancelled: CancellationException) { throw cancelled }
            catch (_: Exception) { null }
            onResult(result)
        }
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

    fun destroy() {
        invalidate()
        lifecycle.cancel()
    }
}
