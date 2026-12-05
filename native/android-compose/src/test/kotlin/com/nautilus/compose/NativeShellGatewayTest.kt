package com.nautilus.compose

import com.google.gson.JsonParser
import com.nautilus.compose.data.GatewayHttpException
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.ClockChange
import com.nautilus.compose.room.studyClock
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.*
import org.junit.Test

class NativeShellGatewayTest {
    private val server = MockWebServer()
    private val origin = server.url("/").toString().removeSuffix("/")
    private val host = object : HostSessionPort {
        override val session = MutableStateFlow(HostSessionSnapshot(origin, "p", "owner", 1, false, 0f, 0f))
        override fun cookieForOrigin(origin: String) = "test=1"
        override fun storeResponseCookies(origin: String, setCookies: List<String>) = Unit
        override fun requestRecovery() = Unit
    }
    private val gateway = GatewayRuntimeClient(host)

    @After fun close() = server.shutdown()

    @Test fun firstAuthenticationKeepsHomeButIdentitySwitchAndLogoutResetIt() {
        val ready = host.session.value
        val cold = ready.copy(ownerId=null,profileId=null,origin="",generation=0)
        assertFalse(resetHomeIdentity(cold, ready))
        assertFalse(resetHomeIdentity(ready, ready.copy(generation=3)))
        assertTrue(resetHomeIdentity(ready, ready.copy(ownerId="other")))
        assertTrue(resetHomeIdentity(ready, ready.copy(profileId="other")))
        assertTrue(resetHomeIdentity(ready, cold))
        assertTrue(resetHomeIdentity(cold, cold.copy(resetEpoch=1)))
    }

    @Test fun coldMountSkipsLiveReadsAndReadyMountCanRead() = runBlocking {
        try {
            shellGateway(host, false).exchange("learning/home", "overview")
            fail("Cold reads must wait for an authenticated runtime")
        } catch (_: CancellationException) {
            assertEquals(0, server.requestCount)
        }
        server.enqueue(MockResponse().setBody("{}"))
        shellGateway(host, true).exchange("learning/home", "overview")
        val request = server.takeRequest()
        assertEquals("/api/learning/home/overview", request.path)
        assertEquals("test=1", request.getHeader("Cookie"))
    }

    @Test fun mentorOpensServerSelectedRoomWithCoachIdentity() = runBlocking {
        server.enqueue(MockResponse().setBody("""{"conversation":{"id":"coach","title":"教练","context_scope":"global"}}"""))
        val room = openHomeCoach(gateway, "open1")
        assertEquals(NativeRoomRequest("coach", "教练", "global", null, false, null), room)
        val request = server.takeRequest()
        assertEquals("/api/learning/coach/conversations", request.path)
        assertEquals("POST", request.method)
        assertEquals(JsonParser.parseString("""{"request_key":"open1"}"""), JsonParser.parseString(request.body.readUtf8()))
    }

    @Test fun clockMutationsUseServerRevisionAndReuseIdenticalPayloadForUnconfirmedStart() = runBlocking {
        fun respond(revision: Int, status: String?) {
            val period = status?.let { """{"status":"$it","seconds":1.25,"duration_seconds":60}""" } ?: "null"
            server.enqueue(MockResponse().setBody("""{"revision":$revision,"period":$period}"""))
        }
        respond(4, null)
        var clock = studyClock(gateway)
        val read = server.takeRequest()
        assertEquals("GET", read.method)
        assertEquals("/api/learning/home/clock", read.path)
        val start = ClockChange("start", clock.revision, 60)
        server.enqueue(MockResponse().setResponseCode(503))
        try {
            studyClock(gateway, start)
            fail("An unconfirmed start must surface as an error")
        } catch (e: GatewayHttpException) { assertEquals(503, e.status) }
        val unconfirmed = server.takeRequest().body.readUtf8()
        for ((operation, status) in listOf("start" to "running", "pause" to "paused", "resume" to "running", "finish" to null)) {
            val previous = clock.revision
            val command = if (operation == "start") start else ClockChange(operation, previous)
            respond(previous.toInt() + 2, status)
            clock = studyClock(gateway, command)
            val request = server.takeRequest()
            assertEquals("/api/learning/home/clock", request.path)
            assertEquals("POST", request.method)
            val payload = request.body.readUtf8()
            val body = JsonParser.parseString(payload).asJsonObject
            if (command === start) {
                assertEquals(unconfirmed, payload)
                assertEquals(60, body["duration_seconds"].asInt)
            } else assertFalse(body.has("duration_seconds"))
            assertEquals(command.requestKey, body["request_key"].asString)
            assertEquals(operation, body["operation"].asString)
            assertEquals(previous, body["expected_revision"].asLong)
            assertEquals(status, clock.status)
        }
    }
}
