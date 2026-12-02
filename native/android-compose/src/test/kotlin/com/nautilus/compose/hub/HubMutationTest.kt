package com.nautilus.compose.hub

import com.google.gson.JsonParser
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.HostSessionPort
import com.nautilus.compose.ports.HostSessionSnapshot
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class HubMutationTest {
    @Test fun failedMoveKeepsRowAndSuccessfulMoveWaitsForExitBeforeOfferingUndo() = runTest {
        MockWebServer().use { server ->
            val origin = server.url("/").toString().removeSuffix("/")
            val host = object : HostSessionPort {
                override val session = MutableStateFlow(HostSessionSnapshot(origin, "p", "owner", 1, false, 0f, 0f))
                override fun cookieForOrigin(origin: String) = "test=1"
                override fun storeResponseCookies(origin: String, setCookies: List<String>) = Unit
                override fun requestRecovery() = Unit
            }
            val model = ConversationHubViewModel(ConversationHubApi(GatewayRuntimeClient(host)), this)
            server.enqueue(MockResponse().setBody("""{"items":[{"source":"discussion","id":"d","title":"题目",
                "collection":"archive","status":"archived","kind":"discussion","created_at":"2026-01-01T00:00:00Z",
                "last_at":"2026-01-01T00:00:00Z","pinned":false,"rank":null}],"filters":null,"categories":[]}"""))
            model.refresh()
            val row = model.data!!.items.single()
            server.takeRequest()
            suspend fun move(response: Int, action: String) {
                server.enqueue(MockResponse().setResponseCode(response).setBody("null"))
                requireNotNull(model.move(row, action)).join()
                val request = server.takeRequest()
                assertEquals("/api/learning/home/conversation-hub/discussion/d/move", request.path)
                assertEquals(action, JsonParser.parseString(request.body.readUtf8()).asJsonObject["action"].asString)
            }
            move(409, "trash")
            assertNull(model.exiting)
            assertNull(model.undo)
            assertEquals("archive", model.data!!.items.single().collection)
            move(200, "trash")
            assertEquals(row, model.exiting)
            assertEquals("archive", model.data!!.items.single().collection)
            model.finishExit()
            assertEquals(row, model.undo)
            assertEquals("trash", model.data!!.items.single().collection)
            move(200, "restore")
            assertEquals("archive", model.data!!.items.single().collection)
            assertNull(model.undo)
        }
    }
}
