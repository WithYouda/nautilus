package com.nautilus.compose.room

import com.nautilus.compose.ports.*
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

@OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
class StudyVoiceTest {
    private val host = object : HostVoicePort {
        override val available = true
        override val events = emptyFlow<VoiceEvent>()
        override fun start() {}
        override fun cancel() {}
        override fun stop() {}
        override fun openSettings() {}
    }
    @Test fun separatesLatinWordsAndJoinsEastAsianText() {
        assertEquals("one two",joinVoiceText("one  ","two"))
        assertEquals("𠀀你好",joinVoiceText("𠀀 ","你好"))
        assertEquals("one学",joinVoiceText("one","学"))
        assertEquals("「한글",joinVoiceText("「","한글"))
    }
    @Test fun finalSendsOnceAt1500msAndLateEventsCannotRestartIt() = runTest {
        var draft = ""; var sends = 0
        val voice = StudyVoice(host,backgroundScope,{ draft = it },{ sends++ })
        voice.start("学习")
        voice.receive(VoiceEvent("level",level = 1.6f))
        assertEquals(1f,voice.state.value.level)
        voice.receive(VoiceEvent("partial","第一"))
        voice.receive(VoiceEvent("final","第二"))
        voice.receive(VoiceEvent("final","第三"))
        assertEquals("学习第二",draft)
        advanceTimeBy(1499); runCurrent(); assertEquals(0,sends)
        advanceTimeBy(1); runCurrent(); assertEquals(1,sends)
        assertEquals(VoicePhase.Idle,voice.state.value.phase)
    }
    @Test fun editAndCancellationKeepTranscriptAndSuppressDelayedSend() = runTest {
        var draft = ""; var sends = 0
        val voice = StudyVoice(host,backgroundScope,{ draft = it },{ sends++ })
        voice.start("say"); voice.receive(VoiceEvent("partial","hello")); voice.receive(VoiceEvent("final",""))
        advanceTimeBy(1300); voice.cancel()
        assertEquals("say hello",draft)
        draft += "!"; advanceTimeBy(500); assertEquals(0,sends); assertEquals("say hello!",draft)
        voice.start(draft); voice.receive(VoiceEvent("error",code = "permission",message = "请允许麦克风权限"))
        assertTrue(voice.state.value.settings)
    }
}
