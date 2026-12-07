package com.nautilus.compose.data

import com.google.gson.JsonParser
import com.nautilus.compose.branch.BranchApi
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.*
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import okhttp3.mockwebserver.*
import org.junit.After
import org.junit.Assert.*
import org.junit.Test

class GatewayRuntimeClientTest {
    private val server = MockWebServer()
    private val origin = server.url("/").toString().removeSuffix("/")
    private val saved = mutableListOf<String>()
    private val host = object : HostSessionPort {
        override val session = MutableStateFlow(HostSessionSnapshot(origin, "a", "owner", 1, false, .22f, 9f))
        override fun cookieForOrigin(origin: String): String {
            assertEquals(session.value.origin, origin)
            return "test_session=one"
        }
        override fun storeResponseCookies(origin: String, setCookies: List<String>) {
            assertEquals(session.value.origin, origin)
            saved.addAll(setCookies)
        }
        override fun requestRecovery() = error("An auth failure must not reauthorize automatically")
    }
    private val gateway = GatewayRuntimeClient(host)
    private val message = """{"id":"m","role":"assistant","content":"答","reasoning_content":"想","status":"completed"}"""
    private val detail = """{"conversation":{"id":"c","title":"标题","context_scope":"task"},"messages":[$message],"active_run":null}"""
    private val run = """{"id":"r","status":"running"}"""

    @After fun close() = server.shutdown()

    @Test fun conversationAndMessageContracts() = runBlocking {
        server.enqueue(MockResponse().setBody(detail).addHeader("Set-Cookie","test_session=two; Path=/"))
        assertEquals("想", gateway.createConversation("task","t").messages.single().reasoningContent)
        val create = server.takeRequest()
        assertEquals("POST", create.method)
        assertEquals("/api/ai/conversations", create.path)
        assertEquals("test_session=one", create.getHeader("Cookie"))
        assertEquals(JsonParser.parseString("""{"context_scope":"task","target_id":"t"}"""),
            JsonParser.parseString(create.body.readUtf8()))
        assertEquals(listOf("test_session=two; Path=/"), saved)

        server.enqueue(MockResponse().setBody(detail))
        assertNull(gateway.getConversation("c").activeRun)
        assertEquals("/api/ai/conversations/c",server.takeRequest().path)
        for (study in listOf(true, false)) {
            server.enqueue(MockResponse().setBody("""{"run":$run,"created":true,"messages":[$message]}"""))
            val result = gateway.sendMessage("c", "hello", "retry-id", study)
            assertEquals("r", result.run.id)
            val req = server.takeRequest()
            assertEquals("/api/ai/conversations/c/messages",req.path)
            assertEquals(JsonParser.parseString("""{"content":"hello","client_message_id":"retry-id"}"""),
                JsonParser.parseString(req.body.readUtf8()))
            for (header in listOf("Questions","Charts")) assertEquals(if (study) "1" else null,
                req.getHeader("X-Nautilus-Study-$header"))
        }
        server.enqueue(MockResponse().setBody("""{"run":$run}"""))
        assertEquals("running", gateway.cancelRun("r").status)
        assertEquals("/api/ai/runs/r/cancel", server.takeRequest().path)
    }

    @Test fun editRequestIdentifiesOriginalQuestionWithoutParentOrComposerFiles() = runBlocking {
        server.enqueue(MockResponse().setBody("""{"run":$run,"created":true,"messages":[$message]}"""))
        val selection = JsonParser.parseString("""{"revision":2,"leaf_id":"a","attachment_version_ids":["draft"]}""").asJsonObject
        gateway.sendMessage("c", "edited", "token", true, selection = selection, editMessageId = "u")
        val body = JsonParser.parseString(server.takeRequest().body.readUtf8()).asJsonObject
        assertEquals("u", body["edit_message_id"].asString)
        assertFalse(body.has("parent_message_id"))
        assertFalse(body.has("attachment_version_ids"))
    }

    @Test fun purgeHeadersCannotReplaceTheBoundHostOrCookie() = runBlocking {
        server.enqueue(MockResponse().setBody("{}"))
        gateway.exchange("sync", headers = mapOf("hOsT" to "other", "cOoKiE" to "other",
            "X-Nautilus-Purge-Scope" to "confirmed"), readTimeoutSeconds = 90)
        val req = server.takeRequest()
        assertEquals("confirmed", req.getHeader("X-Nautilus-Purge-Scope"))
        assertEquals("test_session=one", req.getHeader("Cookie"))
        assertEquals(origin.substringAfter("://"), req.getHeader("Host"))
    }

    @Test fun branchRetryPreservesTheAlreadyInitializedSelection() = runBlocking {
        val inherited = """{"mode":"reference","version_ids":["version"]}"""
        val fork = detail.dropLast(1) + ""","branch_source_scope":$inherited}"""
        val initial = """{"initialized":false,"revision":0,"leaf_id":"m","paths":{},"source_scope":{},"search_override":null}"""
        val search = JsonParser.parseString("""{"mode":"auto"}""")
        val api = BranchApi(gateway)
        for (initialized in listOf(false, true)) {
            server.enqueue(MockResponse().setBody(fork))
            server.enqueue(MockResponse().setBody(initial.replace("false", initialized.toString())))
            if (!initialized) server.enqueue(MockResponse().setBody("{}"))
            assertEquals("c", api.createBranch("parent", "answer", "key", search).conversation.id)
            val create = server.takeRequest()
            assertEquals("/api/ai/conversations/parent/branches", create.path)
            assertEquals("key", JsonParser.parseString(create.body.readUtf8()).asJsonObject["request_key"].asString)
            assertEquals("GET", server.takeRequest().method)
            if (!initialized) {
                val save = server.takeRequest()
                assertEquals("PUT", save.method)
                val body = JsonParser.parseString(save.body.readUtf8()).asJsonObject
                assertEquals(JsonParser.parseString(inherited), body["source_scope"])
                assertEquals(search, body["search_override"])
                assertEquals(0, body["expected_revision"].asInt)
            }
        }
        assertEquals(5, server.requestCount)
    }

    @Test fun visualChangesKeepSessionAndColdStreamValid() = runBlocking {
        val original = host.session.value
        val frames = gateway.streamRunEvents("r")
        host.session.value = original.copy(isNight = true, composerGlassAlpha = 0f, composerGlassBlurDp = 17f)
        host.withCurrent(original) { assertTrue(true) }
        server.enqueue(MockResponse().addHeader("Content-Type", "text/event-stream")
            .setBody("event: delta\ndata: {\"kind\":\"content\",\"text\":\"答\"}\n\n"))
        assertEquals(RunEvent.Delta(RunEvent.Kind.CONTENT, "答"), frames.single())
    }

    @Test fun foreignPortNeverReceivesHttpOrStreamCookies() = runBlocking {
        MockWebServer().use { other ->
            val outside = other.url("/capture")
            for (stream in listOf(false, true)) {
                server.enqueue(MockResponse().setResponseCode(307).addHeader("Location", outside))
                val failure = runCatching {
                    if (stream) gateway.streamRunEvents("r").toList() else gateway.getConversation(outside.toString())
                }.exceptionOrNull()
                assertEquals(307, (failure as GatewayHttpException).status)
            }
            assertEquals(0, other.requestCount)
        }
    }

    @Test fun profileSwitchCancelsStalledHttpAndSseIncludingLateSubscription() = runBlocking {
        val first = "event: delta\ndata: {\"kind\":\"content\",\"text\":\"first\"}\n\n"
        val firstReceived = CompletableDeferred<Unit>()
        val seen = mutableListOf<RunEvent>()
        server.enqueue(MockResponse().addHeader("Content-Type", "text/event-stream")
            .setBody(first + first.replace("first", "late")).throttleBody(first.length.toLong(), 2, TimeUnit.SECONDS))
        val before = gateway.streamRunEvents("r")
        val stream = async(Dispatchers.Default) {
            before.collect { seen.add(it); firstReceived.complete(Unit) }
        }
        withTimeout(5000) { firstReceived.await() }
        server.takeRequest()
        server.enqueue(MockResponse().setBody(detail).addHeader("Set-Cookie", "test_session=late")
            .setHeadersDelay(2, TimeUnit.SECONDS))
        val http = async(Dispatchers.Default) { gateway.getConversation("c") }
        assertNotNull(server.takeRequest(5, TimeUnit.SECONDS))
        host.session.value = host.session.value.copy(generation = 2, profileId = "b")
        host.session.value = host.session.value.copy(generation = 3, profileId = "a")
        withTimeout(3000) { joinAll(stream, http) }
        assertTrue(http.isCancelled)
        assertTrue(stream.isCancelled)
        assertTrue(runCatching { before.toList() }.exceptionOrNull() is CancellationException)
        assertEquals(2, server.requestCount)
        assertEquals(listOf(RunEvent.Delta(RunEvent.Kind.CONTENT, "first")), seen)
        assertTrue(saved.isEmpty())
    }

    @Test fun replayAndLiveEventsUseTheBackendWireFormat() = runBlocking {
        val state = """{"status":"running","run_id":"r","message_id":"m","content":"答","reasoning_content":"想"}"""
        val frames = listOf(
            "start" to state,
            "progress" to """{"run_id":"r","message_id":"m","progress":{"phase":"waiting","timings":{}}}""",
            "delta" to """{"kind":"reasoning","text":"想"}""",
            "delta" to """{"kind":"content","text":"答"}""",
            "search" to """{"run_id":"r","message_id":"m","trace":{"status":"completed"}}""",
            "process" to """{"run_id":"r","message_id":"m","trace":{"steps":[]}}""",
            "done" to state.replace("running","succeeded"),
        )
        fun serve(frames: List<Pair<String,String>>) {
            server.enqueue(MockResponse().addHeader("Content-Type", "text/event-stream")
                .setChunkedBody(": keep-alive\r\n\r\n" + frames.joinToString("") { (event, data) ->
                    "event: $event\r\ndata: $data\r\n\r\n"
                }, 7))
        }
        serve(frames)
        val events = gateway.streamRunEvents("r").toList()
        assertEquals("/api/ai/runs/r/stream", server.takeRequest().path)
        assertEquals("答", (events[0] as RunEvent.Start).state.content)
        assertEquals("waiting", (events[1] as RunEvent.Progress).progress.get("phase").asString)
        assertEquals(RunEvent.Delta(RunEvent.Kind.REASONING,"想"),events[2])
        assertEquals(RunEvent.Delta(RunEvent.Kind.CONTENT,"答"),events[3])
        assertTrue(events[4] is RunEvent.Search && events[5] is RunEvent.Process)
        assertEquals("succeeded", (events[6] as RunEvent.Done).state.status)
        serve(listOf("error" to (state.replace("running","failed").dropLast(1) + ""","kind":null,"message":"失败"}""")))
        assertEquals("失败", (gateway.streamRunEvents("r").single() as RunEvent.Error).message)
    }

    private val tools = StudyRoomTools(gateway)
    private fun reply(json: String) = server.enqueue(MockResponse().setBody(json))
    private fun objectOf(json: String) = JsonParser.parseString(json).asJsonObject

    @Test fun modelAndReasoningWritesKeepTimeoutAndRevision() = runBlocking {
        reply("""[{"id":"p","display_name":"我的提供方","models":[]}]""")
        assertEquals("我的提供方",tools.providers().single()["display_name"].asString)
        assertEquals("/api/ai/providers",server.takeRequest().path)
        val before = objectOf("""{"revision":"rev","override":{"timeout_seconds":40,"reasoning":{"mode":"off"}}}""")
        reply("{}")
        tools.model("c","p","m",before)
        val model = server.takeRequest()
        assertEquals("/api/model-config/conversation/c",model.path)
        assertEquals("PUT",model.method)
        val changed = objectOf(model.body.readUtf8())
        assertEquals("rev",changed["expected_revision"].asString)
        val overrides = changed.getAsJsonObject("override")
        assertEquals(40,overrides["timeout_seconds"].asInt)
        assertEquals(objectOf("""{"provider_profile_id":"p","provider_model_id":"m"}"""),overrides.obj("model"))
        assertTrue(overrides["reasoning"].isJsonNull)
        reply("{}")
        tools.model("c",null,null,before)
        assertTrue(objectOf(server.takeRequest().body.readUtf8()).obj("override")!!["model"].isJsonNull)
        reply("""{"revision":"abc","override":{"timeout_seconds":40},"effective":{"provider_profile_id":"p","provider_model_id":"m"}}""")
        val config = tools.config("c")
        assertEquals("/api/model-config/conversation/c",server.takeRequest().path)
        reply("{}")
        val choice = fields("mode" to "effort","effort" to "high")
        tools.reasoning("c",config,choice,false)
        val saved = server.takeRequest()
        assertEquals("PUT",saved.method)
        val body = objectOf(saved.body.readUtf8())
        assertEquals("abc",body["expected_revision"].asString)
        assertEquals(40,body.obj("override")!!["timeout_seconds"].asInt)
        assertEquals(choice,body.obj("override")?.obj("reasoning"))
        reply("""{"revision":"support-rev","configured_profile_id":null}"""); reply("{}")
        tools.reasoning("c",config,choice,true)
        assertEquals("/api/ai/providers/p/models/m/reasoning-support",server.takeRequest().path)
        assertEquals(choice,objectOf(server.takeRequest().body.readUtf8()).obj("default_choice"))
    }

    @Test fun savingModelDefaultReleasesConversationOverrideWithFreshRevisionAndAutoOnlyClears() = runBlocking {
        val config = objectOf("""{"revision":1,"effective":{"provider_profile_id":"p","provider_model_id":"m"},
            "sources":{"reasoning":{"kind":"conversation"}},"override":{"reasoning":{"mode":"on"}}}""")
        val choice = fields("mode" to "effort", "effort" to "xhigh")
        val auto = fields("mode" to "default")
        val fresh = config.deepCopy().apply { addProperty("revision", 2) }
        reply("""{"revision":"r","configured_profile_id":"openai_gpt54"}""")
        reply("{}")
        reply(fresh.toString())
        reply("{}")
        tools.reasoning("c", config, choice, true)
        val supportPath = "/api/ai/providers/p/models/m/reasoning-support"
        val conversationPath = "/api/model-config/conversation/c"
        assertEquals(supportPath, server.takeRequest().path)
        val modelWrite = server.takeRequest()
        assertEquals(supportPath, modelWrite.path)
        assertEquals(choice, objectOf(modelWrite.body.readUtf8()).obj("default_choice"))
        assertEquals(conversationPath, server.takeRequest().path)
        val clear = server.takeRequest()
        assertEquals(conversationPath, clear.path)
        val body = objectOf(clear.body.readUtf8())
        assertEquals(2, body["expected_revision"].asInt)
        assertEquals(auto, body.obj("override")?.obj("reasoning"))

        reply("{}")
        tools.reasoning("c", fresh, auto, true)
        val only = server.takeRequest()
        assertEquals(conversationPath, only.path)
        assertEquals(auto, objectOf(only.body.readUtf8()).obj("override")?.obj("reasoning"))
        assertEquals(5, server.requestCount)
    }

    @Test fun searchAndMaterialsShareStateWithoutLosingTheBranchOrRevision() = runBlocking {
        val snapshot = objectOf("""{"leaf_id":"a","paths":{"a":"b"},"source_scope":{"mode":"reference","version_ids":["v"]},"search_override":null,"revision":8}""")
        val choice = fields("mode" to "external","service_id" to "s")
        reply(snapshot.toString())
        tools.selection("c","search_override",choice,snapshot)
        val req = server.takeRequest()
        assertEquals("/api/conversation-state/conversation/c",req.path)
        assertEquals("PUT",req.method)
        val data = objectOf(req.body.readUtf8())
        assertEquals(8,data["expected_revision"].asInt)
        assertEquals(choice,data["search_override"])
        assertEquals(snapshot["paths"],data["paths"])
        assertEquals(listOf("v","w"),materialScope(snapshot,"w",true).strings("version_ids"))
        assertEquals("unspecified",materialScope(snapshot,"v",false)["mode"].asString)
    }

    @Test fun uploadStreamsOriginalBytesAndEscapesFilename() = runBlocking {
        reply("""{"id":"v","title":"图 1.png"}""")
        val bytes = byteArrayOf(0,1,42,-1)
        assertEquals("v",tools.upload("c",PickedFile("图 1.png") { bytes.inputStream() })["id"].asString)
        val req = server.takeRequest()
        assertEquals("/api/materials/conversation/c/upload",req.path)
        assertEquals("%E5%9B%BE%201.png",req.getHeader("X-Filename"))
        assertArrayEquals(bytes,req.body.readByteArray())
    }

    @Test fun pendingQuestionAndAnswerUseScopeAndRequestIdentifiers() = runBlocking {
        reply("""{"items":[{"id":"request","run_id":"r","mode":"multiple","options":["A","B"]}]}""")
        val question = tools.questions("c").single()
        assertEquals("/api/study-questions?kind=conversation&scope_id=c",server.takeRequest().path)
        reply("""{"status":"answered"}""")
        tools.answer(question["id"].asString,listOf("B")," 补充 ")
        val answer = server.takeRequest()
        assertEquals("POST",answer.method)
        assertEquals("/api/study-questions/request/answer",answer.path)
        assertEquals(objectOf("""{"selections":["B"],"text":"补充"}"""),objectOf(answer.body.readUtf8()))
    }

    @Test fun privateImageChecksApiPathExactOriginAndRefusesRedirects() {
        MockWebServer().use { other ->
            val client = privateImageClient(host,host.session.value)
            fun request(url: okhttp3.HttpUrl) = client.newCall(okhttp3.Request.Builder().url(url).build()).execute()
            other.start()
            server.enqueue(MockResponse().setResponseCode(302).setHeader("Location",other.url("/outside")))
            request(server.url("/api/image")).use { assertEquals(302,it.code) }
            assertEquals("test_session=one",server.takeRequest().getHeader("Cookie"))
            assertThrows(java.io.IOException::class.java) { request(other.url("/api/image")).close() }
            assertThrows(java.io.IOException::class.java) { request(server.url("/untrusted")).close() }
            assertEquals(0,other.requestCount)
        }
    }

    @Test fun privateImageDiscardsLateResponseAfterSessionChange() = runBlocking {
        val client = privateImageClient(host,host.session.value)
        server.enqueue(MockResponse().setHeadersDelay(200,TimeUnit.MILLISECONDS).addHeader("Set-Cookie","late=1").setBody("old"))
        val result = async(Dispatchers.IO) {
            runCatching { client.newCall(okhttp3.Request.Builder().url(server.url("/api/image")).build()).execute().use { it.code } }
        }
        assertNotNull(server.takeRequest(2,TimeUnit.SECONDS))
        host.session.value = host.session.value.copy(generation = 2)
        assertTrue(result.await().exceptionOrNull() is java.io.IOException)
        assertTrue(saved.isEmpty())
    }
}
