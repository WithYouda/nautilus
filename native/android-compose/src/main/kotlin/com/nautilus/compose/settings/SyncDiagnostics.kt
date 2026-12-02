package com.nautilus.compose.settings

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import com.google.gson.JsonObject
import com.nautilus.compose.ports.HostAppControlPort
import com.nautilus.compose.ports.HostExportPort
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay

private const val floatingKey = "nautilus.diagnostics.floating"
private var diagnosticSettingsRevision by mutableIntStateOf(0)

@Composable
internal fun SettingsFloatingLog(api: SettingsApi, control: HostAppControlPort, open: (String) -> Unit, modifier: Modifier = Modifier) {
    val revision = diagnosticSettingsRevision
    val show = remember(control, revision) { control.readNativePreference(floatingKey) == "true" }
    if (!show) return
    val enabled by produceState(false, api, revision) {
        try { value = api.get("/api/diagnostics/settings").asJsonObject.lBool("enabled") }
        catch (ex: CancellationException) { throw ex }
        catch (_: Exception) { value = false }
    }
    if (!enabled) return
    BoxWithConstraints(modifier.fillMaxSize().padding(12.dp)) {
        var size by remember { mutableStateOf(IntSize.Zero) }
        val maxX = (constraints.maxWidth - size.width).coerceAtLeast(0).toFloat()
        val maxY = (constraints.maxHeight - size.height).coerceAtLeast(0).toFloat()
        var offset by remember { mutableStateOf(Offset.Zero) }
        OutlinedButton({ open("diagnostics/logs") }, modifier = Modifier.align(Alignment.BottomEnd)
            .offset { IntOffset(offset.x.coerceIn(-maxX, 0f).roundToInt(), offset.y.coerceIn(-maxY, 0f).roundToInt()) }
            .onSizeChanged { size = it }
            .pointerInput(maxX, maxY) {
                detectDragGestures { change, movement ->
                    change.consume()
                    offset = Offset((offset.x + movement.x).coerceIn(-maxX, 0f), (offset.y + movement.y).coerceIn(-maxY, 0f))
                }
            }) { Text("日志") }
    }
}

private val diagnosticLevels = mapOf("info" to "信息", "warning" to "警告", "error" to "错误")
private val diagnosticModules = mapOf("system" to "系统", "runtime" to "运行时", "materials" to "资料", "ai" to "AI", "provider" to "模型服务", "learning" to "学习", "search" to "搜索", "settings" to "设置")
private val diagnosticEvents = mapOf("request.finished" to "请求结束", "material.purge" to "资料清除", "service.started" to "服务启动", "service.stopped" to "服务停止",
    "runtime.error" to "运行异常", "runtime.warning" to "运行警告", "provider.retry" to "模型服务连接失败，准备重试", "provider.recovered" to "模型服务连接已恢复",
    "provider.failed" to "模型请求失败，不再重试", "ai.run_finished" to "AI 运行结束")
private val diagnosticFields = mapOf("status" to "响应状态", "duration_ms" to "用时（毫秒）", "method" to "请求方法", "route" to "路径",
    "request_seq" to "模型请求轮次", "result" to "结果", "scope_kind" to "范围", "phase" to "阶段", "provider_kind" to "模型服务", "target_host" to "目标",
    "attempt" to "尝试次数", "max_attempts" to "最多尝试", "retry_delay_ms" to "下次等待（毫秒）", "code" to "错误编号", "error_stage" to "失败阶段",
    "error_type" to "异常类型", "cause_type" to "底层异常", "errno" to "系统错误号", "source" to "来源", "line" to "位置", "cleared_count" to "已完成",
    "failed_count" to "失败", "run_id" to "运行编号", "request_id" to "请求编号")

@Composable
internal fun SyncDiagnostics(page: String, api: SettingsApi, control: HostAppControlPort, export: HostExportPort, open: (String) -> Unit) {
    val path = "/api/diagnostics"
    val load = learningLoad(api) { api.get(path).asJsonObject }
    val allLogs = page == "diagnostics/logs"
    var filter by remember { mutableStateOf("all") }
    var module by remember { mutableStateOf("all") }
    var paused by remember { mutableStateOf(false) }
    var clear by remember { mutableStateOf(false) }
    var restart by remember { mutableStateOf(false) }
    LearningStatus(load)
    val data = load.data ?: return
    val enabled = data.lBool("enabled")
    val records = data.lObjects("entries")
    val visible = records.filter { (filter == "all" || it.lString("level") == filter || filter == "abnormal" && it.lString("level") != "info")
        && (module == "all" || it.lString("module") == module) }
    if (!allLogs) LearningSection("01", "诊断日志") {
        LearningToggle("开启诊断日志", enabled, !load.busy) { next -> load.run {
            api.put("$path/settings", JsonObject().apply { addProperty("enabled", next) })
            diagnosticSettingsRevision++
            load.data = api.get(path).asJsonObject
        } }
        Text("不记录对话内容与密钥", style = MaterialTheme.typography.bodySmall)
        var floating by remember(control) { mutableStateOf(control.readNativePreference(floatingKey) == "true") }
        LearningToggle("显示悬浮日志入口", floating) { next ->
            control.writeNativePreference(floatingKey, next.toString())
            floating = next
            diagnosticSettingsRevision++
        }
    }
    LaunchedEffect(allLogs, enabled, paused, load.busy) {
        if (allLogs && enabled && !paused && !load.busy) while (true) {
            delay(2000)
            try { load.data = api.get(path).asJsonObject }
            catch (ex: CancellationException) { throw ex }
            catch (_: Exception) { load.error = "暂时无法读取日志。"; break }
        }
    }
    LearningSection(if (allLogs) "01" else "02", if (allLogs) "诊断日志（${visible.size}）" else "最近记录（${visible.size}）") {
        if (allLogs) {
            LearningChoice("级别", filter, mapOf("all" to "全部") + diagnosticLevels, true) { filter = it }
            val choices = records.map { it.lString("module") }.distinct().associateWith { diagnosticModules[it] ?: "其他" }
            LearningChoice("模块", module, mapOf("all" to "全部") + choices, true) { module = it }
            TextButton({ paused = !paused }) { Text(if (paused) "继续刷新" else "暂停刷新") }
        } else LearningChoice("日志级别", filter, mapOf("all" to "全部", "info" to "信息", "abnormal" to "异常"), true) { filter = it }
        Row {
            TextButton(load::refresh, enabled = !load.busy) { Text("刷新") }
            TextButton({ clear = true }, enabled = records.isNotEmpty() && !load.busy) { Text("清空") }
            TextButton({
                load.run {
                    val snapshot = api.get(path)
                    val written = export.saveBytes("nautilus-diagnostics.json", "application/json", snapshot.toString().toByteArray())
                    if (written) load.notice = "诊断日志已导出。"
                }
            }, enabled = !load.busy && records.isNotEmpty()) { Text("导出日志") }
        }
        if (visible.isEmpty()) Text("暂无符合条件的日志")
        val ordered = if (allLogs) visible else visible.asReversed()
        ordered.forEach { entry -> key(entry.lString("id")) {
            val summary = diagnosticEvents[entry.lString("event")] ?: "操作记录"
            val meta = listOf(diagnosticLevels[entry.lString("level")] ?: "信息",
                diagnosticModules[entry.lString("module")] ?: "其他", syncDate(entry.lString("at"))).joinToString(" · ")
            if (allLogs) LearningFold("$summary  $meta") {
                diagnosticFields.forEach { (k, label) -> entry.lString(k).takeIf { it.isNotBlank() }?.let { Text("$label  $it") } }
            } else {
                Text(meta, style = MaterialTheme.typography.labelSmall)
                Text(summary)
            }
        } }
        if (!allLogs && enabled) OutlinedButton({ open("diagnostics/logs") }) { Text("打开日志窗口") }
    }
    if (data.lBool("storage_error")) Text("日志文件暂时无法读写，请检查本机存储。", color = MaterialTheme.colorScheme.error)
    if (!allLogs) TextButton({ restart = true }) { Text("重新启动本机服务") }
    if (clear || restart) {
        val clearing = clear
        fun dismiss() { clear = false; restart = false }
        AlertDialog(onDismissRequest = ::dismiss,
            title = { Text(if (clearing) "清空本机诊断日志？" else "重新启动本机服务？") },
            text = { Text(if (clearing) "学习资料和对话会保留。" else "正在进行的请求将中断。") },
            dismissButton = { TextButton(::dismiss) { Text("取消") } },
            confirmButton = { TextButton({
                dismiss()
                if (clearing) load.run { api.delete(path); load.data = api.get(path).asJsonObject }
                else control.restartRuntime()
            }) { Text(if (clearing) "清空" else "重新启动") } })
    }
}
