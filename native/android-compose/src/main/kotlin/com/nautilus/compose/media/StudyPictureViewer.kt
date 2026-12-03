package com.nautilus.compose.media

import android.graphics.Paint
import android.os.Build
import android.view.WindowManager
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.Undo
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.*
import com.nautilus.compose.ports.*
import com.nautilus.compose.room.privateImageClient
import kotlinx.coroutines.*
import kotlin.math.roundToInt

private enum class Destination(val label: String) {
    Room("当前对话资料"), Library("个人资料库"), Device("下载到设备"), Composer("放入输入框")
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StudyPictureViewer(
    url: String, title: String, conversationId: String?, host: HostSessionPort,
    export: HostExportPort, onDismiss: () -> Unit,
    pagePreview: Boolean = false,
    onAttachAnnotated: (suspend (PickedFile) -> Unit)? = null,
) {
    val identity = remember(host, url, conversationId) { host.session.value }
    val live by host.session.collectAsState()
    if (!live.sameIdentity(identity)) {
        LaunchedEffect(identity) { onDismiss() }
        return
    }
    key(identity.generation, url, conversationId, pagePreview) {
        val http = remember { privateImageClient(host, identity) }
        val files = remember { PictureFiles(http, identity, conversationId) }
        DisposableEffect(http) { onDispose { http.dispatcher.cancelAll(); http.connectionPool.evictAll() } }
        var picture by remember { mutableStateOf<OriginalPicture?>(null) }
        var notice by remember { mutableStateOf("") }
        LaunchedEffect(files) {
            try { picture = withContext(Dispatchers.IO) { files.read(url, title, pagePreview) } }
            catch (e: CancellationException) { throw e }
            catch (_: Exception) { notice = "图片读取失败。" }
        }
        var editing by remember { mutableStateOf(false) }
        var sheet by remember { mutableStateOf(false) }
        var busy by remember { mutableStateOf(false) }
        val pose = remember { PicturePose() }
        val marks = remember { mutableStateListOf<PictureMark>() }
        var tool by remember { mutableStateOf(InkTool.Brush) }
        var color by remember { mutableIntStateOf(0xffc64430.toInt()) }
        var thick by remember { mutableStateOf(false) }
        var stamp by remember { mutableStateOf<Pair<Offset, Float>?>(null) }
        val scope = rememberCoroutineScope()
        Dialog(onDismiss, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
            val window = (LocalView.current.parent as? DialogWindowProvider)?.window
            DisposableEffect(window) {
                window?.let { it.attributes = it.attributes.apply { preferredRefreshRate = 120f } }
                if (window != null && Build.VERSION.SDK_INT >= 31) {
                    window.addFlags(WindowManager.LayoutParams.FLAG_BLUR_BEHIND)
                    window.attributes = window.attributes.apply { blurBehindRadius = 32 }
                }
                onDispose {}
            }
            Column(Modifier.fillMaxSize().background(Color(0xFF283949).copy(alpha = if (Build.VERSION.SDK_INT >= 31) .62f else .95f))
                .safeDrawingPadding().imePadding(), horizontalAlignment = Alignment.CenterHorizontally) {
                Surface(color = MaterialTheme.colorScheme.surface.copy(alpha = .94f)) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                        IconButton(onDismiss) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回对话") }
                        Text(title, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        IconButton({ sheet = true }, enabled = picture != null && !busy) { Icon(Icons.Default.FileDownload, "下载或保存图片") }
                        IconToggleButton(editing, { editing = it }, enabled = picture != null && !busy) { Icon(Icons.Default.Edit, "编辑图片") }
                    }
                }
                val loaded = picture
                if (loaded != null) PictureAnnotationCanvas(loaded, pose, editing, tool, color, thick, marks,
                    Modifier.weight(1f).fillMaxWidth(), { point, width -> stamp = point to width }, { sheet = true })
                else Box(Modifier.weight(1f), contentAlignment = Alignment.Center) {
                    if (notice.isEmpty()) CircularProgressIndicator()
                }
                if (notice.isNotEmpty()) Text(notice, color = Color.White)
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                Surface(color = MaterialTheme.colorScheme.surface.copy(alpha = .94f)) {
                    if (editing) Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                        Row(Modifier.horizontalScroll(rememberScrollState())) {
                            InkTool.entries.forEach { choice ->
                                FilterChip(tool == choice, { tool = choice }, { Text(choice.label) })
                            }
                        }
                        Row(Modifier.horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically) {
                            listOf("朱红" to Color(0xffc64430), "钢蓝" to Color(0xff275c80), "白色" to Color.White,
                                "墨色" to Color(0xff172b36)).forEach { (label, value) ->
                                IconToggleButton(color == value.toArgb(), { color = value.toArgb() }, Modifier.size(36.dp)) {
                                    Box(Modifier.size(22.dp).background(value, CircleShape)
                                        .border(if (color == value.toArgb()) 3.dp else 1.dp, MaterialTheme.colorScheme.outline, CircleShape)
                                        .semantics { contentDescription = label })
                                }
                            }
                            TextButton({ thick = !thick }) { Text(if (thick) "粗线" else "细线") }
                            IconButton({ marks.removeAt(marks.lastIndex) }, enabled = marks.isNotEmpty()) { Icon(Icons.AutoMirrored.Filled.Undo, "撤销") }
                            IconButton({ marks.clear() }, enabled = marks.isNotEmpty()) { Icon(Icons.Default.DeleteOutline, "清空") }
                            TextButton({ sheet = true }, enabled = !busy) { Text("完成") }
                        }
                    } else Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
                        IconButton({ pose.transform(1 / 1.5f) }) { Icon(Icons.Default.Remove, "缩小") }
                        ZoomPercent(pose)
                        IconButton({ pose.transform(1.5f) }) { Icon(Icons.Default.Add, "放大") }
                    }
                }
            }
            stamp?.let { (point, width) ->
                var text by remember { mutableStateOf("") }
                AlertDialog(onDismissRequest = { stamp = null }, title = { Text("文字标注") },
                    text = { OutlinedTextField(text, { text = it }, singleLine = true) },
                    confirmButton = { TextButton({
                        marks.add(PictureMark(InkTool.Text, color, width, point, text.trim()))
                        stamp = null
                    }, enabled = text.isNotBlank()) { Text("添加") } },
                    dismissButton = { TextButton({ stamp = null }) { Text("取消") } })
            }
            if (sheet) ModalBottomSheet(onDismissRequest = { sheet = false }) {
                Text("保存图片", Modifier.padding(horizontal = 20.dp), style = MaterialTheme.typography.titleMedium)
                Destination.entries.filter {
                    when (it) {
                        Destination.Room, Destination.Library -> conversationId != null
                        Destination.Composer -> marks.isNotEmpty() && onAttachAnnotated != null
                        Destination.Device -> true
                    }
                }.forEach { dest ->
                    TextButton(modifier = Modifier.fillMaxWidth(), enabled = !busy, onClick = {
                        val loaded = picture ?: return@TextButton
                        if (busy) return@TextButton
                        val snapshot = marks.toList()
                        sheet = false
                        busy = true
                        notice = ""
                        scope.launch {
                            try {
                                val file = withContext(Dispatchers.Default) { loaded.output(snapshot, forMaterials = dest != Destination.Device) }
                                host.withCurrent(identity) {}
                                when (dest) {
                                    Destination.Device -> if (export.saveBytes(file.name, file.mime, file.bytes)) notice = "图片已下载。"
                                    Destination.Room, Destination.Library -> {
                                        withContext(Dispatchers.IO) { files.save(file, dest == Destination.Library) }
                                        notice = "已保存到${dest.label}。"
                                    }
                                    Destination.Composer -> {
                                        requireNotNull(onAttachAnnotated)(PickedFile(file.name) { file.bytes.inputStream() })
                                        onDismiss()
                                    }
                                }
                            } catch (e: CancellationException) { throw e }
                            catch (_: Exception) { notice = "图片保存失败，请重试。" }
                            finally { busy = false }
                        }
                    }) { Text(dest.label) }
                }
            }
        }
    }
}

@Composable
private fun ZoomPercent(pose: PicturePose) {
    val color = LocalContentColor.current.toArgb()
    val fontSize = with(LocalDensity.current) { MaterialTheme.typography.bodyMedium.fontSize.toPx() }
    val paint = remember(color, fontSize) {
        Paint(Paint.ANTI_ALIAS_FLAG).apply {
            this.color = color
            textSize = fontSize
            textAlign = Paint.Align.CENTER
        }
    }
    Canvas(Modifier.size(60.dp, 44.dp).semantics { contentDescription = "${(pose.zoom * 100).roundToInt()}%" }) {
        val baseline = center.y - (paint.ascent() + paint.descent()) / 2
        drawContext.canvas.nativeCanvas.drawText("${(pose.zoom * 100).roundToInt()}%", center.x, baseline, paint)
    }
}
