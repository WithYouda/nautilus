package com.nautilus.compose

import com.google.gson.JsonParser
import com.nautilus.pythonprobe.NativeSyncInventory
import org.junit.Assert.assertEquals
import org.junit.Test

class NativeSyncInventoryTest {
    private fun check(expected: String, local: Map<String, *> = emptyMap<String, String>(),
                      session: Map<String, *> = emptyMap<String, String>()) {
        assertEquals(JsonParser.parseString(expected), JsonParser.parseString(NativeSyncInventory.fromStores(local, session)))
    }

    @Test fun nestedPathsAreSortedDeduplicatedAndContainNoValues() {
        check("""{"local_storage":{"app.key":["empty","items","items[]","items[].a","items[].a[]","items[].z"]},
            "session_storage":{"cache":["[]","[][]"]}}""",
            mapOf("app.key" to """{"items":[{"z":"secret","a":[1]},{"a":[]}],"empty":{}}"""),
            mapOf("cache" to "[[],[1,2]]"))
    }

    @Test fun scalarAndEmptyContainerRootsMatchBrowserStorage() {
        check("""{"local_storage":{"empty":[],"map":[],"null":["$"],"plain":["$"],"invalid":["$"]},"session_storage":{}}""",
            mapOf("empty" to "[]", "map" to "{}", "null" to "null", "plain" to "text", "invalid" to "{unquoted:true}"))
    }

    @Test fun ambiguousNestedKeyInvalidatesBothStores() {
        for (key in listOf("", "a.b", "x[", "]")) {
            check("""{"inventory_error":true}""", mapOf("good" to "true"), mapOf("bad" to """[{"$key":"secret"}]"""))
        }
    }

    @Test fun deeplyNestedInvalidKeyIsStillRejected() {
        val raw = "[".repeat(300) + """{"bad.path":1}""" + "]".repeat(300)
        check("""{"inventory_error":true}""", mapOf("deep" to raw))
    }

    @Test fun unsupportedNativeTypeFailsClosed() {
        check("""{"inventory_error":true}""", mapOf("set" to setOf("private")))
    }
}
