package com.nautilus.pythonprobe

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.OpenableColumns
import androidx.activity.result.contract.ActivityResultContract
import androidx.activity.result.contract.ActivityResultContracts.*
import androidx.core.content.FileProvider
import com.nautilus.compose.ports.*
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext

internal class ComposeFilePicker(private val activity: LocalAppActivity) : HostFilePort {
    private suspend fun <I,O> launch(contract: ActivityResultContract<I,O>, input: I): O =
        suspendCancellableCoroutine { pending ->
            lateinit var launcher: androidx.activity.result.ActivityResultLauncher<I>
            launcher = activity.activityResultRegistry.register(UUID.randomUUID().toString(), contract) {
                launcher.unregister()
                if (pending.isActive) pending.resume(it)
            }
            pending.invokeOnCancellation { activity.runOnUiThread { launcher.unregister() } }
            try { launcher.launch(input) } catch (e: Exception) { launcher.unregister(); throw e }
        }

    override suspend fun select(kind: FileKind, consume: suspend (PickedFile) -> Unit) {
        if (kind == FileKind.Camera) {
            if (activity.checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED &&
                !launch(RequestPermission(), Manifest.permission.CAMERA)) throw IOException("请允许相机权限")
            val dir = File(activity.cacheDir, "study-captures").apply { mkdirs() }
            val photo = File.createTempFile("photo-", ".jpg", dir)
            val uri = FileProvider.getUriForFile(activity, activity.packageName + ".study-camera", photo)
            try {
                if (launch(TakePicture(), uri)) consume(PickedFile(photo.name, photo::inputStream, photo.length(), uri.toString(), true))
            } finally { activity.revokeUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION); photo.delete() }
            return
        }
        val result = launch(StartActivityForResult(),
            FileSelection.intent(arrayOf(if (kind == FileKind.Photos) "image/*" else "*/*"), true))
        if (result.resultCode != Activity.RESULT_OK) return
        val files = FileSelection.result(result.resultCode, result.data) ?: throw IOException("无法读取文件")
        for (uri in files) {
            val resolver = activity.contentResolver
            val file = withContext(Dispatchers.IO) {
                val columns = arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
                val metadata = resolver.query(uri, columns, null, null, null)?.use { cursor ->
                    if (cursor.moveToFirst()) {
                        cursor.getString(0) to (if (cursor.isNull(1)) -1L else cursor.getLong(1))
                    } else null
                }
                val image = kind == FileKind.Photos || resolver.getType(uri)?.startsWith("image/") == true
                PickedFile(metadata?.first ?: "附件", {
                    resolver.openInputStream(uri) ?: throw IOException("无法读取文件")
                }, metadata?.second ?: -1L, uri.toString().takeIf { image }, image)
            }
            consume(file)
        }
    }
}
