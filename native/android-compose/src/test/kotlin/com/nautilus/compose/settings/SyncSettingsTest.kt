package com.nautilus.compose.settings

import com.google.gson.JsonParser
import org.junit.Assert.*
import org.junit.Test

class SyncSettingsTest {
    @Test fun pairedAndPendingDevicesRemainDistinctWhenTransportStops() {
        val state = parsePairingStatus(JsonParser.parseString("""{"available":true,"bound":true,"running":false,
            "device_name":"手机","invitation":null,"peers":[{"id":"a","connected":false}],
            "pending":[{"id":"b","pairing_id":"pending-b","local_confirmed":true}]}""").asJsonObject)
        assertTrue(state.available && state.bound)
        assertFalse(state.running)
        assertEquals("",state.invitation)
        assertEquals("手机",state.deviceName)
        assertEquals("a",state.peers.single()["id"].asString)
        assertEquals("pending-b",state.pending.single()["pairing_id"].asString)
        assertTrue(state.pending.single()["local_confirmed"].asBoolean)
        val unavailable = parsePairingStatus(JsonParser.parseString("""{"available":false}""").asJsonObject)
        assertFalse(unavailable.available)
        assertTrue(unavailable.pending.isEmpty() && unavailable.peers.isEmpty())
    }

    @Test fun scannedCodeAndPastedCodeUseTheSamePairingCommand() {
        val code = "nautilus3:eyJwcm90b2NvbCI6M30"
        val join = pairingRequest("  $code\n")
        assertEquals("join", join["action"].asString)
        assertEquals(code, join["code"].asString)
        assertThrows(IllegalArgumentException::class.java) { pairingRequest("https://example.org") }
        val peer = JsonParser.parseString("""{"id":"device-a","pairing_id":"request-b","local_confirmed":false}""").asJsonObject
        val confirm = peerCommand("confirm", peer)
        assertEquals(setOf("action", "peer_id", "pairing_id"), confirm.keySet())
        assertEquals("device-a", confirm["peer_id"].asString)
        assertEquals("request-b", confirm["pairing_id"].asString)
    }

    @Test fun conflictDifferencesIgnoreMetadataAndPreserveMissingFields() {
        val first = syncFields(JsonParser.parseString("""{"source_body":{"id":"a","value":{"teaching_mode":"stepwise","title":"共享标题"}}}"""))
        val second = syncFields(JsonParser.parseString("""{"id":"b","value":{"teaching_mode":"feynman","timezone":null,"title":"共享标题"}}"""))
        assertEquals(setOf(listOf("value","teaching_mode"), listOf("value","timezone")), syncDifferences(listOf(first, second)))
        assertTrue(first.none { "id" in it.path })
        assertEquals("未设置", second.single { it.path.last() == "timezone" }.content)
    }

    @Test fun resolutionCarriesAllOriginalHeadsAndRejectsAnUnseenSelection() {
        val preview = JsonParser.parseString("""{"kind":"conversation","object_id":"room/1","heads":["h1","h2"],"selected":"h1"}""").asJsonObject
        val body = resolveVersion(preview, "h2")
        assertEquals(preview["heads"], body["expected_heads"])
        assertEquals("room/1", body["object_id"].asString)
        assertEquals("h2", body["selected_head"].asString)
        assertThrows(IllegalArgumentException::class.java) { resolveVersion(preview, "old") }
        preview.getAsJsonArray("heads").remove(1)
        assertEquals(2, body.getAsJsonArray("expected_heads").size())
        assertThrows(IllegalArgumentException::class.java) { resolveVersion(preview, "h1") }
    }
}
