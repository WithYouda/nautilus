package com.nautilus.compose.ports

import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject
import kotlin.math.roundToInt

data class HostSessionSnapshot(
    val origin: String,
    val profileId: String?,
    val ownerId: String?,
    val generation: Long,
    val isNight: Boolean,
    val composerGlassAlpha: Float,
    val composerGlassBlurDp: Float,
    val deleteSpeed: Float = 1f,
    val composerGlow: String = "G3",
    val readingFontId: String = "editorial-serif",
    val readingFontSizeSp: Float = 16f,
    val readingTrackSp: Float = 0f,
    val readingLineHeight: Float = 1.78f,
    val immersiveMode: Boolean = false,
    val resetEpoch: Long = 0,
)

fun HostSessionSnapshot.withAppearancePreferences(values: JSONObject?): HostSessionSnapshot {
    fun value(name: String, fallback: Float, min: Float, max: Float): Float =
        values?.optDouble(name)?.toFloat()?.takeIf { it.isFinite() }?.coerceIn(min, max) ?: fallback
    return copy(
        immersiveMode = values?.optBoolean("immersiveMode", false) ?: false,
        composerGlow = values?.optString("glow")?.takeIf { it in setOf("G3", "G1", "off") } ?: "G3",
        composerGlassAlpha = (100f - value("transparency", 78f, 45f, 92f)) / 100f,
        composerGlassBlurDp = (2f + value("frost", 35f, 0f, 100f) / 5f).roundToInt().toFloat(),
        deleteSpeed = value("deleteSpeed", 1.5f, .5f, 3f)).withReadingPreferences { values?.optString(it) }
}

fun HostSessionSnapshot.withReadingPreferences(value: (String) -> String?): HostSessionSnapshot {
    fun number(key: String, default: Float, range: ClosedFloatingPointRange<Float>) =
        value(key)?.toFloatOrNull()?.takeIf { it.isFinite() }?.coerceIn(range) ?: default
    return copy(
        readingFontId = value("fontId")?.takeIf { it in setOf("editorial-serif", "lxgw-wenkai", "modern-sans", "classic-editorial") } ?: "editorial-serif",
        readingFontSizeSp = number("size", 16f, 13f..22f),
        readingTrackSp = number("track", 0f, -.4f..1.6f),
        readingLineHeight = number("leading", 1.78f, 1.4f..2.25f),
    )
}

fun HostSessionSnapshot.sameIdentity(other: HostSessionSnapshot) =
    origin == other.origin && profileId == other.profileId && ownerId == other.ownerId && generation == other.generation

interface HostSessionPort {
    val session: StateFlow<HostSessionSnapshot>
    fun cookieForOrigin(origin: String): String?
    fun storeResponseCookies(origin: String, setCookies: List<String>)
    fun requestRecovery()

    /** Implementations publish session transitions under this same monitor. */
    fun <T> withCurrent(snapshot: HostSessionSnapshot, action: () -> T): T = synchronized(this) {
        if (!session.value.sameIdentity(snapshot)) throw kotlinx.coroutines.CancellationException("Session changed")
        action()
    }
}

interface HostDraftPort {
    fun readDraft(key: String): String?
    fun writeDraft(key: String, value: String): Boolean
}

interface HostNavigationPort {
    fun closeNativeRoom(refreshWeb: Boolean)
    fun openInWebRoom(conversationId: String?, scope: String, targetId: String?, newConversation: Boolean)
}

interface HostClipboardPort {
    fun copyText(label: String, text: String)
}

data class NativeRoomRequest(
    val conversationId: String?,
    val title: String?,
    val scope: String,
    val targetId: String?,
    val newConversation: Boolean,
    val initialDraft: String?,
    val learningBrief: com.google.gson.JsonObject? = null,
)

data class VoiceEvent(val type: String, val text: String = "", val level: Float = 0f,
                      val code: String = "", val message: String = "")
interface HostVoicePort {
    val available: Boolean
    val events: kotlinx.coroutines.flow.Flow<VoiceEvent>
    fun start()
    fun stop()
    fun cancel()
    fun openSettings()
}

enum class FileKind { Camera, Photos, Document }
data class PickedFile(
    val name: String, val openStream: () -> java.io.InputStream, val sizeBytes: Long = -1L,
    val previewUri: String? = null, val isImage: Boolean = false,
) {
    constructor(name: String, openStream: () -> java.io.InputStream) : this(name, openStream, -1L)
}
interface HostFilePort {
    suspend fun select(kind: FileKind, consume: suspend (PickedFile) -> Unit)
}
interface HostBrowserPort { fun openExternal(url: String) }

interface HostExportPort {
    suspend fun saveBytes(fileName: String, mimeType: String, bytes: ByteArray): Boolean
}

interface HostHomePort {
    fun firstContentReady() {}
    suspend fun readHomeSnapshotJson(): String?
}

interface HostAppControlPort {
    fun setTheme(isNight: Boolean)
    fun switchProfile(profileId: String)
    fun restartRuntime()
    fun openSystemSettings(section: String)
    fun scanQrCode(onResult: (String?) -> Unit)
    fun pickSafDirectory(onResult: (String?) -> Unit)
    fun readNativePreference(key: String): String?
    fun writeNativePreference(key: String, value: String?)
}
