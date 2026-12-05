package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import com.nautilus.compose.LocalExport
import com.nautilus.compose.media.StudyPictureViewer
import coil3.ImageLoader
import coil3.compose.AsyncImage
import coil3.network.okhttp.OkHttpNetworkFetcherFactory
import coil3.request.*
import com.nautilus.compose.ports.*
import okhttp3.OkHttpClient
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.io.IOException

internal val LocalHost = staticCompositionLocalOf<HostSessionPort> { error("Missing host") }
internal val LocalBrowser = staticCompositionLocalOf<HostBrowserPort> { error("Missing browser") }
internal val LocalGateway = staticCompositionLocalOf<com.nautilus.compose.data.GatewayRuntimeClient> { error("Missing gateway") }
internal val LocalVoice = staticCompositionLocalOf<HostVoicePort> { error("Missing microphone") }
internal val LocalFiles = staticCompositionLocalOf<HostFilePort> { error("Missing picker") }
internal val LocalPrivateLoader = staticCompositionLocalOf<ImageLoader> { error("Missing image loader") }

internal fun privateImageClient(host: HostSessionPort, identity: HostSessionSnapshot): OkHttpClient {
    val origin = identity.origin.toHttpUrlOrNull()
    return OkHttpClient.Builder().proxy(java.net.Proxy.NO_PROXY).followRedirects(false).followSslRedirects(false)
        .addInterceptor { chain ->
            val url = chain.request().url
            if (origin == null || url.scheme != origin.scheme || url.host != origin.host || url.port != origin.port ||
                !url.encodedPath.startsWith("/api/") || url.username.isNotEmpty() || url.password.isNotEmpty())
                throw IOException("Invalid image origin")
            val cookie = synchronized(host) {
                if (!host.session.value.sameIdentity(identity)) throw IOException("Session changed")
                host.cookieForOrigin(identity.origin) ?: throw IOException("No active session")
            }
            val response = chain.proceed(chain.request().newBuilder().header("Cookie",cookie).build())
            synchronized(host) {
                if (!host.session.value.sameIdentity(identity)) {
                    response.close()
                    throw IOException("Session changed")
                }
                val cookies = response.headers.values("Set-Cookie")
                if (cookies.isNotEmpty()) host.storeResponseCookies(identity.origin,cookies)
            }
            response
        }.build()
}

@Composable internal fun privateLoader(host: HostSessionPort, identity: HostSessionSnapshot): ImageLoader {
    val ctx = LocalContext.current.applicationContext
    val loader = remember(host,identity.generation,identity.ownerId,identity.profileId,identity.origin) {
        val client = privateImageClient(host,identity)
        ImageLoader.Builder(ctx).components { add(OkHttpNetworkFetcherFactory(callFactory = { client })) }
            .diskCachePolicy(CachePolicy.DISABLED).build()
    }
    DisposableEffect(loader) { onDispose { loader.shutdown() } }
    return loader
}

@Composable internal fun RoomImage(url: String, alt: String, modifier: Modifier, crop: Boolean = false) {
    val origin = LocalHost.current.session.value.origin
    val local = url.startsWith("/api/") || url.startsWith("$origin/api/")
    val target = if (url.startsWith("/api/")) origin + url else url
    if (target.toHttpUrlOrNull() == null) return
    val scale = if (crop) ContentScale.Crop else ContentScale.Fit
    if (local) AsyncImage(target,alt,modifier = modifier,imageLoader = LocalPrivateLoader.current,contentScale = scale)
    else AsyncImage(target,alt,modifier,contentScale = scale)
}

internal fun materialPreviewUrl(convId: String, id: String): String {
    fun segment(value: String) = java.net.URLEncoder.encode(value, "UTF-8").replace("+", "%20")
    return "/api/materials/conversation/${segment(convId)}/versions/${segment(id)}/preview/1"
}

@Composable internal fun ZoomableImage(
    url: String, alt: String, modifier: Modifier, crop: Boolean = false, pagePreview: Boolean = false,
    materialThumbnail: Boolean = false,
) {
    var expanded by remember(url) { mutableStateOf(false) }
    RoomImage(if (materialThumbnail) "$url?max_edge=320" else url, alt, modifier.clickable { expanded = true }, crop = crop)
    if (expanded) {
        val model = LocalPictureRoom.current
        val room by model.state.collectAsState()
        val gateway = LocalGateway.current
        StudyPictureViewer(url, alt.ifBlank { "图片" }, room.id, LocalHost.current, LocalExport.current,
            onDismiss = { expanded = false },
            pagePreview = pagePreview,
            onAttachAnnotated = if (!room.ready || room.busy || room.error != null) null else { file ->
                val id = model.ensureId()
                val api = StudyRoomTools(gateway)
                val version = api.upload(id, file)
                val versionId = version["id"].asString
                val title = version.stringOrNull("title") ?: file.name
                model.attachment(versionId, title, pending = true)
                val state = model.state.value.selectionState ?: gateway.getSelection(id)
                model.selected(api.selection(id, "source_scope", materialScope(state, versionId, true), state))
                model.attachment(versionId, title)
            })
    }
}

internal val LocalPictureRoom = staticCompositionLocalOf<StudyRoomViewModel> { error("Missing active room") }
