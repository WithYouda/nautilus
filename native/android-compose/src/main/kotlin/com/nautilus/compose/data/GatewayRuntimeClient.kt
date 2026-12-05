package com.nautilus.compose.data

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.ports.*
import okio.source
import java.io.IOException
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.channels.trySendBlocking
import kotlinx.coroutines.flow.*
import okhttp3.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.sse.*

class GatewayHttpException(val status: Int) : IOException("Gateway returned HTTP $status")

class GatewayRuntimeClient(private val host: HostSessionPort) : RoomGateway {
    // Redirects, including same-host redirects to another local port, never inherit credentials.
    private val http = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .proxy(java.net.Proxy.NO_PROXY).retryOnConnectionFailure(false)
        .addNetworkInterceptor { chain ->
            val request = chain.request()
            val snapshot = checkNotNull(request.tag(HostSessionSnapshot::class.java))
            val authorised = synchronized(host) {
                if (!host.session.value.sameIdentity(snapshot)) throw IOException("Gateway session changed")
                val cookie = host.cookieForOrigin(snapshot.origin) ?: throw IOException("No active gateway session")
                request.newBuilder().header("Cookie", cookie).build()
            }
            chain.proceed(authorised)
        }.build()
    private val events = EventSources.createFactory(http.newBuilder()
        .readTimeout(0, java.util.concurrent.TimeUnit.MILLISECONDS).build())

    override suspend fun getConversation(id: String) = request("conversations", id).detail()

    override suspend fun titleRun(id: String, start: Boolean): JsonObject? {
        val response = if (start) request("conversations", id, "title", "regenerate", body = JsonObject())
            else request("conversations", id, "title-run")
        return response.get("title_run")?.takeIf { it.isJsonObject }?.asJsonObject
    }

    override suspend fun defaultTeachingMode() = request(api = "preferences").get("teaching_mode").asString

    override suspend fun defaultSearch() = request(api = "preferences").getAsJsonObject("search")

    override suspend fun getSelection(id: String) =
        request("conversation", id, api = "conversation-state")

    override suspend fun createConversation(scope: String, targetId: String?) =
        request("conversations", body = JsonObject().apply {
            addProperty("context_scope", scope)
            if (targetId != null) addProperty("target_id", targetId)
        }).detail()

    override suspend fun sendMessage(conversationId: String, content: String, clientMessageId: String, withStudyHeaders: Boolean, regenerateMessageId: String?, selection: JsonObject?, editMessageId: String?) =
        request("conversations", conversationId, "messages", study = withStudyHeaders, body = JsonObject().apply {
            selection?.let {
                add("current_state_revision", it["revision"])
                if (regenerateMessageId == null && editMessageId == null) {
                    add("parent_message_id", it["leaf_id"])
                    it["attachment_version_ids"]?.let { ids -> add("attachment_version_ids", ids) }
                }
                it["teaching_mode"]?.let { mode -> add("teaching_mode", mode) }
                add("source_scope", it["source_scope"])
                it["search_override"]?.takeUnless { search -> search.isJsonNull || search.asJsonObject["mode"].asString == "off" }
                    ?.let { search -> add("search", search.deepCopy().asJsonObject.apply { if (get("mode").asString == "external") addProperty("ui_locale", "zh-CN") }) }
            }
            if (editMessageId != null) addProperty("edit_message_id", editMessageId)
            if (regenerateMessageId != null) addProperty("regenerate_message_id", regenerateMessageId)
            addProperty("content", content)
            addProperty("client_message_id", clientMessageId)
        }).sent()

    override suspend fun cancelRun(runId: String) = request("runs", runId, "cancel", body = JsonObject())
        .getAsJsonObject("run").run()

    private fun builder(snapshot: HostSessionSnapshot, segments: Array<out String>, api: String = "ai"): Request.Builder {
        val origin = snapshot.origin.toHttpUrl()
        require(origin.encodedPath == "/" && origin.query == null && origin.fragment == null &&
            origin.username.isEmpty() && origin.password.isEmpty())
        val path = origin.newBuilder().addPathSegments("api/$api")
        segments.forEach {
            require(it.isNotBlank() && it != "." && it != "..")
            path.addPathSegment(it)
        }
        val url = path.build()
        require(url.scheme == origin.scheme && url.host == origin.host && url.port == origin.port)
        return Request.Builder().url(url).tag(HostSessionSnapshot::class.java, snapshot)
    }

    private fun accept(snapshot: HostSessionSnapshot, response: Response) = host.withCurrent(snapshot) {
        val cookies = response.headers.values("Set-Cookie")
        if (cookies.isNotEmpty()) host.storeResponseCookies(snapshot.origin, cookies)
        if (!response.isSuccessful) throw GatewayHttpException(response.code)
    }

    // Register the observer before starting I/O. StateFlow's first value also catches a
    // switch between creating a cold stream and collecting it, including A -> B -> A.
    private suspend fun <T> bound(snapshot: HostSessionSnapshot, block: suspend () -> T): T = coroutineScope {
        val operation = this
        val observer = launch(start = CoroutineStart.UNDISPATCHED) {
            host.session.first { !it.sameIdentity(snapshot) }
            operation.cancel("Gateway session changed")
        }
        try {
            ensureActive()
            val result = block()
            host.withCurrent(snapshot) { result }
        } finally { observer.cancel() }
    }

    private suspend fun request(vararg segments: String, api: String = "ai", study: Boolean = false, body: JsonObject? = null): JsonObject {
        return exchange(api, *segments, method = if (body == null) "GET" else "POST", json = body, study = study).asJsonObject
    }

    internal suspend fun exchange(api: String, vararg segments: String, method: String = "GET",
                                  query: Map<String, String> = emptyMap(), json: JsonObject? = null,
                                  file: PickedFile? = null, study: Boolean = false,
                                  headers: Map<String, String> = emptyMap(), readTimeoutSeconds: Long? = null): com.google.gson.JsonElement {
        val snapshot = host.session.value
        return bound(snapshot) {
            val request = builder(snapshot, segments, api).apply {
                val url = build().url.newBuilder()
                query.forEach { (key, value) -> url.addQueryParameter(key, value) }
                url(url.build())
                headers.forEach { (name, value) ->
                    if (!name.equals("Cookie", true) && !name.equals("Host", true)) header(name, value)
                }
                val payload = if (file == null) json?.toString()?.toRequestBody("application/json".toMediaType())
                    else object : RequestBody() {
                        override fun contentType() = "application/octet-stream".toMediaType()
                        override fun contentLength() = file.sizeBytes
                        override fun writeTo(sink: okio.BufferedSink) {
                            file.openStream().source().use { sink.writeAll(it) }
                        }
                    }
                if (file != null) header("X-Filename", java.net.URLEncoder.encode(file.name, "UTF-8").replace("+", "%20"))
                method(method, payload)
                if (study) {
                    header("X-Nautilus-Study-Questions", "1")
                    header("X-Nautilus-Study-Charts", "1")
                }
            }.build()
            suspendCancellableCoroutine { continuation ->
                val client = readTimeoutSeconds?.let { http.newBuilder().readTimeout(it, java.util.concurrent.TimeUnit.SECONDS).build() } ?: http
                val call = client.newCall(request)
                continuation.invokeOnCancellation { call.cancel() }
                call.enqueue(object : Callback {
                    override fun onFailure(call: Call, e: IOException) { continuation.resumeWithException(e) }
                    override fun onResponse(call: Call, response: Response) {
                        try {
                            val data = response.use {
                                accept(snapshot, it)
                                JsonParser.parseReader(checkNotNull(it.body).charStream())
                            }
                            host.withCurrent(snapshot) { continuation.resume(data) }
                        } catch (e: Exception) { continuation.resumeWithException(e) }
                    }
                })
            }
        }
    }

    override fun streamRunEvents(runId: String): Flow<RunEvent> {
        val snapshot = host.session.value
        return flow {
            bound(snapshot) {
                eventSource(snapshot, runId).collect { event ->
                    host.withCurrent(snapshot) { }
                    emit(event)
                }
            }
        }
    }

    private fun eventSource(snapshot: HostSessionSnapshot, runId: String): Flow<RunEvent> = callbackFlow {
        val request = builder(snapshot, arrayOf("runs", runId, "stream")).header("Accept", "text/event-stream").build()
        val source = events.newEventSource(request, object : EventSourceListener() {
            override fun onOpen(eventSource: EventSource, response: Response) {
                try { accept(snapshot, response) } catch (e: Exception) { close(e) }
            }
            override fun onEvent(eventSource: EventSource, id: String?, type: String?, data: String) {
                try {
                    val event = host.withCurrent(snapshot) { parseEvent(type, data) }
                    if (event != null) trySendBlocking(event)
                } catch (e: Exception) { close(e) }
            }
            override fun onClosed(eventSource: EventSource) { close() }
            override fun onFailure(eventSource: EventSource, t: Throwable?, response: Response?) {
                close(response?.takeUnless { it.isSuccessful }?.let { GatewayHttpException(it.code) }
                    ?: t ?: IOException("Gateway stream failed"))
            }
        })
        awaitClose { source.cancel() }
    }
}
