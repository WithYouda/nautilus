package com.nautilus.compose.media

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import com.google.gson.JsonObject
import com.nautilus.compose.ports.HostSessionSnapshot
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.URLDecoder
import java.net.URLEncoder

internal data class PictureFile(val name: String, val mime: String, val bytes: ByteArray)

internal class OriginalPicture(
    val file: PictureFile, val width: Int, val height: Int, val preview: Bitmap,
    private val orientation: Int,
) {
    fun output(marks: List<PictureMark>, forMaterials: Boolean): PictureFile {
        val supported = file.mime in setOf("image/png", "image/jpeg", "image/gif", "image/webp", "image/avif")
        if (marks.isEmpty() && (!forMaterials || supported)) return file
        val copy = decode(file.bytes, orientation, 1)
        try {
            val canvas = android.graphics.Canvas(copy)
            marks.forEach { it.draw(canvas) }
            val bytes = ByteArrayOutputStream().use {
                check(copy.compress(Bitmap.CompressFormat.PNG, 100, it))
                it.toByteArray()
            }
            val suffix = if (marks.isEmpty()) ".png" else "（标注）.png"
            return PictureFile(file.name.substringBeforeLast('.').removeSuffix("（标注）") + suffix, "image/png", bytes)
        } finally { copy.recycle() }
    }
}

private fun decode(bytes: ByteArray, orientation: Int, sample: Int): Bitmap {
    val bitmap = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply {
        inMutable = true
        inPreferredConfig = Bitmap.Config.ARGB_8888
        inSampleSize = sample
    }) ?: throw IOException("图片读取失败。")
    val matrix = Matrix()
    when (orientation) {
        2 -> matrix.setScale(-1f, 1f)
        3 -> matrix.setRotate(180f)
        4 -> matrix.setScale(1f, -1f)
        5, 7 -> {
            matrix.setRotate(if (orientation == 5) 90f else -90f)
            matrix.postScale(-1f, 1f)
        }
        6 -> matrix.setRotate(90f)
        8 -> matrix.setRotate(-90f)
        else -> return bitmap
    }
    return Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, matrix, true).also { bitmap.recycle() }
}

internal class PictureFiles(private val http: OkHttpClient, session: HostSessionSnapshot, private val room: String?) {
    private val origin = session.origin.toHttpUrl()

    private fun endpoint(action: String) = origin.newBuilder().addPathSegments("api/materials/conversation")
        .addPathSegment(requireNotNull(room).also { require(it.isNotBlank() && it != "." && it != "..") })
        .addPathSegment(action).build()

    fun read(source: String, title: String, pagePreview: Boolean = false): OriginalPicture {
        val url = requireNotNull(origin.resolve(source))
        val request = if (url.scheme == origin.scheme && url.host == origin.host && url.port == origin.port) {
            val path = url.encodedPath
            val original = if (!pagePreview && Regex("/api/materials/(conversation|discussion)/[^/]+/versions/[^/]+/preview/1").matches(path))
                url.newBuilder().encodedPath(path.removeSuffix("preview/1") + "original").build() else url
            Request.Builder().url(original).build()
        } else {
            val payload = JsonObject().apply { addProperty("url", source) }
            Request.Builder().url(endpoint("answer-image")).post(payload.toString().toRequestBody("application/json".toMediaType())).build()
        }
        val (bytes, filename) = http.newCall(request).execute().use { response ->
            if (!response.isSuccessful) throw IOException("图片读取失败。")
            val body = checkNotNull(response.body)
            val limit = 32L * 1024 * 1024
            require(body.contentLength() <= limit && !body.source().request(limit + 1)) { "图片过大。" }
            val encoded = response.header("Content-Disposition")?.substringAfter("filename*=UTF-8''", "")?.substringBefore(';')
            val name = encoded?.takeIf { it.isNotBlank() }?.let { URLDecoder.decode(it.replace("+", "%2B"), "UTF-8") }
            body.bytes() to (name ?: title)
        }
        val info = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, info)
        val w = info.outWidth
        val h = info.outHeight
        require(w > 0 && h > 0 && w.toLong() * h <= 32_000_000)
        val orientation = try {
            bytes.inputStream().use { ExifInterface(it).getAttributeInt(ExifInterface.TAG_ORIENTATION, 1) }
        } catch (_: IOException) { 1 }
        val mime = requireNotNull(info.outMimeType)
        val extension = if (mime == "image/jpeg") "jpg" else mime.substringAfterLast('/')
        val stem = filename.replace(Regex("""[\\/:*?"<>|\p{Cc}]"""), "_").trim().take(170)
            .replace(Regex("""\.(png|jpe?g|webp|gif|avif|bmp)$""", RegexOption.IGNORE_CASE), "").ifBlank { "图片" }
        val file = PictureFile("$stem.$extension", mime, bytes)
        var sample = 1
        while (maxOf(w, h) / sample > 3072) sample *= 2
        val rotated = orientation in 5..8
        return OriginalPicture(file, if (rotated) h else w, if (rotated) w else h, decode(bytes, orientation, sample), orientation)
    }

    fun save(file: PictureFile, library: Boolean) {
        val url = endpoint("save-image").newBuilder().addQueryParameter("destination", if (library) "library" else "room").build()
        val request = Request.Builder().url(url)
            .header("X-Filename", URLEncoder.encode(file.name, "UTF-8").replace("+", "%20"))
            .post(file.bytes.toRequestBody("application/octet-stream".toMediaType())).build()
        http.newCall(request).execute().use { if (!it.isSuccessful) throw IOException("图片保存失败。") }
    }
}
