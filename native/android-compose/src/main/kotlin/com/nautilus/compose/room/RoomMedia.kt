package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.*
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
    val loader = remember(host,identity.generation) {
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

@Composable internal fun ZoomableImage(url: String, alt: String, modifier: Modifier) {
    var expanded by remember(url) { mutableStateOf(false) }
    RoomImage(url,alt,modifier.clickable { expanded = true })
    if (expanded) Dialog({ expanded = false }, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        var scale by remember { mutableFloatStateOf(1f) }
        var offset by remember { mutableStateOf(androidx.compose.ui.geometry.Offset.Zero) }
        Box(Modifier.fillMaxSize().background(Color.Black)) {
            RoomImage(url,alt,Modifier.fillMaxSize().pointerInput(url) {
                detectTapGestures(onDoubleTap = { scale = 1f; offset = androidx.compose.ui.geometry.Offset.Zero })
            }.transformable(rememberTransformableState { zoom, pan, _ ->
                scale = (scale * zoom).coerceIn(1f,8f)
                offset = if (scale == 1f) androidx.compose.ui.geometry.Offset.Zero else offset + pan
            }).graphicsLayer { scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y })
            IconButton({ expanded = false },Modifier.align(Alignment.TopEnd).statusBarsPadding()) {
                Icon(Icons.Default.Close,"关闭",tint = Color.White)
            }
        }
    }
}
