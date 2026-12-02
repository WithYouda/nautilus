package com.nautilus.compose.room

import androidx.compose.runtime.*
import com.nautilus.compose.ports.*
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*

internal fun joinVoiceText(draft: String, spoken: String): String {
    val base = draft.trimEnd()
    if (base.isEmpty() || spoken.isEmpty()) return base + spoken
    fun cjk(point: Int) = Character.UnicodeScript.of(point) in setOf(Character.UnicodeScript.HAN,
        Character.UnicodeScript.HANGUL,Character.UnicodeScript.HIRAGANA,Character.UnicodeScript.KATAKANA) ||
        point in 0x2e80..0x303f || point in 0xff00..0xffef
    return base + (if (cjk(base.codePointBefore(base.length)) || cjk(spoken.codePointAt(0))) "" else " ") + spoken
}

internal enum class VoicePhase { Idle, Starting, Listening, Countdown, Error }
internal data class VoiceState(val phase: VoicePhase = VoicePhase.Idle, val level: Float = 0f,
                               val message: String = "", val settings: Boolean = false)
internal class StudyVoice(private val host: HostVoicePort, private val scope: CoroutineScope,
                          private val edit: (String) -> Unit, private val send: () -> Unit) {
    private val mutable = MutableStateFlow(VoiceState())
    val state = mutable.asStateFlow()
    private var base = ""
    private var partial = ""
    private var timer: Job? = null
    private val capturing get() = mutable.value.phase in setOf(VoicePhase.Starting,VoicePhase.Listening)
    fun start(draft: String) {
        if (!host.available || capturing) return
        timer?.cancel()
        base = draft; partial = ""
        mutable.value = VoiceState(VoicePhase.Starting)
        host.start()
    }
    fun stop() = host.stop()
    fun settings() { cancel(); host.openSettings() }
    fun cancel() {
        val listening = capturing
        timer?.cancel(); timer = null
        mutable.value = VoiceState()
        if (listening) host.cancel()
    }
    fun receive(event: VoiceEvent) {
        if (event.type == "idle") { timer?.cancel(); mutable.value = VoiceState(); return }
        if (!capturing) return
        when (event.type) {
            "ready","level" -> mutable.value = VoiceState(VoicePhase.Listening,event.level.coerceIn(0f,1f))
            "partial" -> if (event.text.isNotBlank()) {
                partial = event.text.trim()
                edit(joinVoiceText(base,partial))
            }
            "final" -> finish(event.text.trim().ifEmpty { partial })
            "error" -> if (partial.isNotEmpty() && event.code != "permission") finish(partial)
                       else fail(event.message.ifBlank { "语音识别失败，点此重试" },event.code == "permission")
        }
    }
    private fun fail(message: String, settings: Boolean) {
        mutable.value = VoiceState(VoicePhase.Error,message = message,settings = settings)
        timer = scope.launch { delay(4000); mutable.value = VoiceState() }
    }
    private fun finish(spoken: String) {
        if (spoken.isBlank()) { fail("没有听清，点此重试",false); return }
        edit(joinVoiceText(base,spoken))
        mutable.value = VoiceState(VoicePhase.Countdown)
        timer = scope.launch {
            delay(1500)
            mutable.value = VoiceState()
            send()
        }
    }
}
