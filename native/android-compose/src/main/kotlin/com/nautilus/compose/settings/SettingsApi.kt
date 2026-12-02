package com.nautilus.compose.settings

import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.PickedFile
import okhttp3.HttpUrl.Companion.toHttpUrl

/** All settings traffic uses the gateway's cookie jar, origin check and session cancellation. */
internal class SettingsApi(private val gateway: GatewayRuntimeClient) {
    suspend fun get(path: String, query: Map<String, String> = emptyMap()) =
        request(path, "GET", query = query)
    suspend fun post(path: String, body: JsonObject = JsonObject()) = request(path, "POST", body)
    suspend fun put(path: String, body: JsonObject) = request(path, "PUT", body)
    suspend fun patch(path: String, body: JsonObject) = request(path, "PATCH", body)
    suspend fun delete(path: String) = request(path, "DELETE")
    suspend fun upload(path: String, file: PickedFile, headers: Map<String, String> = emptyMap()) =
        request(path, "POST", file = file, headers = headers)

    private suspend fun request(path: String, method: String, body: JsonObject? = null,
                                query: Map<String, String> = emptyMap(), file: PickedFile? = null,
                                headers: Map<String,String> = emptyMap()): JsonElement {
        require(path.startsWith("/api/"))
        // Parse escaped identifiers into individual segments. exchange encodes each segment once.
        val url = ("https://localhost" + path).toHttpUrl()
        val parts = url.pathSegments
        require(parts.size >= 2 && parts.first() == "api" && parts[1].matches(Regex("[a-zA-Z0-9_-]+")))
        val parameters = url.queryParameterNames.associateWith { url.queryParameter(it).orEmpty() } + query
        return gateway.exchange(parts[1], *parts.drop(2).toTypedArray(), method = method,
            query = parameters, json = body, file = file, headers = headers,
            readTimeoutSeconds = when {
                file != null || path.startsWith("/api/initial-import/") -> 300L
                path == "/api/personas/previews" || path.endsWith("/teaching-support/check") -> 600L
                method == "POST" && (path.endsWith("/test") || path.endsWith("/balance") || path.endsWith("/discover")) -> 120L
                else -> null
            })
    }

    suspend fun profiles() = parseProfileDirectory(get("/api/profiles").asJsonObject)
    suspend fun createProfile(name: String, switch: Boolean) = post("/api/profiles", JsonObject().apply {
        addProperty("name", name.trim())
        addProperty("switch", switch)
    }).asJsonObject
    suspend fun renameProfile(id: String, name: String) = patch("/api/profiles/$id", JsonObject().apply {
        addProperty("name", name.trim())
    })
    suspend fun switchProfile(id: String) = post("/api/profiles/$id/switch").asJsonObject
}
