package com.nautilus.compose.room

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.data.RoomMessage
import org.junit.Assert.*
import org.junit.Test

class PublishedArtifactTest {
    @Test fun onlyThePublishedCompletedAnswerRenders() {
        val code = """{"version":2,"initialHeight":200,"html":"<p>hello</p>","css":"","jsFunctions":"","jsExpressions":[]}"""
        val definition = JsonObject().apply {
            addProperty("code", code)
            add("spec", JsonParser.parseString(code))
        }
        val message = RoomMessage("id", "assistant", "", "", "complete", JsonObject().apply {
            add("interactive", JsonArray().apply { add(definition) })
        })
        fun artifact(m: RoomMessage) = publishedArtifact(m, "nautilus-ui", code)
        assertNotNull(artifact(message))
        assertNull(artifact(message.copy(status = "streaming")))
        assertNull(artifact(message.copy(role = "user")))
        assertNull(artifact(message.copy(fields = JsonObject())))
        assertNull(publishedArtifact(message, "nautilus-ui", code.replace("hello", "another")))
        definition.remove("spec")
        assertNull(artifact(message))
    }
}
