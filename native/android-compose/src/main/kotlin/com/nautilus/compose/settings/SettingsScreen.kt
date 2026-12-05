package com.nautilus.compose.settings

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material.icons.outlined.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.*
import com.nautilus.compose.theme.*

private val sectionIcons = mapOf(
    "appearance" to Icons.Outlined.LightMode, "roomTheme" to Icons.Outlined.Layers,
    "general" to Icons.Outlined.MenuBook, "persona" to Icons.Outlined.PersonOutline,
    "adaptive" to Icons.Outlined.Tune, "display" to Icons.Outlined.ChatBubbleOutline,
    "materials" to Icons.Outlined.Description, "statistics" to Icons.Outlined.BarChart,
    "provider" to Icons.Outlined.Hub, "models" to Icons.Outlined.AccountTree,
    "tools" to Icons.Outlined.Handyman, "search" to Icons.Outlined.Language,
    "images" to Icons.Outlined.Photo, "generative" to Icons.Outlined.AutoAwesome,
    "python" to Icons.Outlined.Code, "obsidian" to Icons.Outlined.MenuBook,
    "reminders" to Icons.Outlined.Alarm, "coach" to Icons.Outlined.Explore,
    "sync" to Icons.Outlined.Devices, "diagnostics" to Icons.Outlined.Tune
)
private val sectionTitles = settingGroups.flatMap { it.sections.entries }.associate { it.toPair() }
private fun family(page:String) = page.substringBefore('/')
private fun pageTitle(page:String):String = when {
    page == "index" -> "设置"
    page == "profiles" -> "切换用户"
    page == "import" -> "从电脑导入数据"
    page == "provider/import" -> "导入提供方"
    page == "provider/new" -> "添加提供方"
    page.endsWith("/model") && page.startsWith("provider/") -> "添加模型"
    page.contains("/model/") && page.startsWith("provider/") -> "编辑模型"
    page.startsWith("provider/") -> "提供方设置"
    page == "sync/conflicts" -> "内容版本冲突"
    page.startsWith("sync/conflict/") -> "选择内容版本"
    page == "diagnostics/logs" -> "诊断日志"
    page == "search/services" -> "搜索服务与高级设置"
    page == "search/services/add" -> "添加搜索服务"
    page.startsWith("search/services/") -> "编辑搜索服务"
    else -> sectionTitles[family(page)] ?: "设置"
}

private val LocalSettingsDirty = compositionLocalOf { mutableStateMapOf<Any,Boolean>() }
@Composable
internal fun SettingsDirtyGuard(dirty: Boolean) {
    val guards = LocalSettingsDirty.current
    val id = remember { Any() }
    SideEffect { if (dirty) guards[id] = true else guards.remove(id) }
    DisposableEffect(guards) { onDispose { guards.remove(id) } }
}

@Composable
fun SettingsScreen(
    gateway: GatewayRuntimeClient,
    session: HostSessionSnapshot,
    appControl: HostAppControlPort,
    files: HostFilePort,
    export: HostExportPort,
    onClose: () -> Unit,
    onToggleTheme: (anchor: Offset) -> Unit,
    initialSection: String = "index",
    modifier: Modifier = Modifier,
) {
    key(session.origin, session.ownerId, session.profileId, session.generation, initialSection) {
        val api = remember(gateway) { SettingsApi(gateway) }
        var stack by rememberSaveable { mutableStateOf(initialSettingsStack(initialSection)) }
        val page = stack.last()
        val dirty = remember { mutableStateMapOf<Any,Boolean>() }
        var pendingLeave by remember { mutableStateOf<(() -> Unit)?>(null) }
        val holder = rememberSaveableStateHolder()
        fun slot(route:String) = if (family(route) == "search") "search" else route
        fun back() {
            if (stack.size == 1) onClose() else {
                val previous = stack.dropLast(1)
                if (slot(page) != slot(previous.last())) holder.removeState(slot(page))
                stack = ArrayList(previous)
            }
        }
        fun requestBack() { if (dirty.isEmpty()) back() else pendingLeave = ::back }
        val open: (String)->Unit = { next ->
            if (next != page) {
                val forward = { stack = ArrayList(stack + next) }
                if (dirty.isNotEmpty() && slot(next) != slot(page)) pendingLeave = forward else forward()
            }
        }
        BackHandler { requestBack() }
        NautilusTheme(session.isNight) {
            // DN2 labels remain legible on the page and its raised surfaces in both themes.
            val scheme = MaterialTheme.colorScheme
            MaterialTheme(colorScheme = scheme.copy(
                outline = if(session.isNight) Color(0xFF8194A5) else Color(0xFF536979),
                error = if(session.isNight) Color(0xFFFFA393) else Color(0xFFA02318)
            )) {
                val c = LocalNautilusColors.current
                CompositionLocalProvider(LocalNautilusColors provides c.copy(muted = c.inkSecondary)) {
                    Box(modifier.fillMaxSize().background(scheme.background)
                        .windowInsetsPadding(WindowInsets.safeDrawing).imePadding()) {
                        Column(Modifier.fillMaxSize()) {
                            Row(Modifier.fillMaxWidth().height(56.dp), verticalAlignment = Alignment.CenterVertically) {
                                IconButton(onClick = { requestBack() }) {
                                    Icon(Icons.AutoMirrored.Outlined.ArrowBack, if (page == "index") "关闭设置" else "返回上一级")
                                }
                                Text("／", color = LocalNautilusColors.current.red, fontSize = 22.sp)
                                Text(pageTitle(page), Modifier.padding(start = 6.dp), fontSize = 20.sp, fontWeight = FontWeight.Bold)
                            }
                            HorizontalDivider(color = LocalNautilusColors.current.line)
                            CompositionLocalProvider(LocalSettingsDirty provides dirty) {
                                holder.SaveableStateProvider(slot(page)) {
                                    if (page == "index") {
                                        SettingsIndex(api, session, open)
                                    } else {
                                        val scroll = key(page) { rememberScrollState() }
                                        Column(Modifier.fillMaxWidth().verticalScroll(scroll).padding(16.dp),
                                            verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                            when (family(page)) {
                                                "profiles" -> ProfileManager(api, appControl, open)
                                                "appearance" -> DisplayAppearance(session, appControl, onToggleTheme)
                                                "roomTheme" -> RoomAppearance(session, appControl)
                                                "provider" -> ProviderSettingsScreen(page, api, open, ::back, files, appControl)
                                                "models","tools","search","images","generative","python","obsidian" ->
                                                    DefaultModelsAndToolsScreens(page, api, appControl, open, ::back, session.deleteSpeed)
                                                else -> LearningAndSyncScreens(page, api, appControl, files, export, open, ::back)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        if (page != "diagnostics/logs") SettingsFloatingLog(api, appControl, open)
                    }
                }
                pendingLeave?.let { leave -> AlertDialog(onDismissRequest = { pendingLeave = null },
                    title = { Text("放弃未保存的修改？") },
                    confirmButton = { TextButton({ pendingLeave = null; leave() }) { Text("放弃修改") } },
                    dismissButton = { TextButton({ pendingLeave = null }) { Text("继续编辑") } }) }
            }
        }
    }
}

internal fun initialSettingsStack(initial: String): ArrayList<String> {
    val stack = arrayListOf<String>()
    val root = family(initial)
    if (root !in sectionTitles && root !in listOf("profiles", "import")) return arrayListOf("index")
    if (root == "import") stack.add("sync")
    stack.add(root)
    if (initial != root) {
        val parts = initial.split('/')
        if (root == "provider" && parts.size > 2) stack.add(parts.take(2).joinToString("/"))
        if (root == "search" && parts.size > 2) stack.add("search/services")
        if (initial.startsWith("sync/conflict/")) stack.add("sync/conflicts")
        stack.add(initial)
    }
    return stack
}

@Composable
internal fun SettingsRow(title: String, icon: ImageVector? = null, value: String = "", click: () -> Unit) {
    val c = LocalNautilusColors.current
    Row(Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = click)
        .heightIn(min = 50.dp).padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically) {
        if (icon != null) { Icon(icon, null, Modifier.size(19.dp), tint = c.inkSecondary); Spacer(Modifier.width(13.dp)) }
        Text(title, Modifier.weight(1f), color = c.ink, fontSize = 15.sp)
        if (value.isNotEmpty()) Text(value, color = c.inkSecondary, fontSize = 13.sp)
        Icon(Icons.Outlined.ChevronRight,null,Modifier.size(18.dp), tint = c.inkSecondary)
    }
}

@Composable
internal fun SectionRows(session: HostSessionSnapshot, open: (String)->Unit) {
    val c = LocalNautilusColors.current
    settingGroups.forEach { group ->
        Text(group.title, Modifier.padding(top = 20.dp, bottom = 7.dp), fontSize = 14.sp,
            fontWeight = FontWeight.Bold, color = c.inkSecondary)
        Column(Modifier.background(c.surface)) {
            group.sections.entries.forEachIndexed { i, (key, label) ->
                if (i != 0) HorizontalDivider(Modifier.padding(start = 44.dp), color = c.line)
                SettingsRow(label, sectionIcons[key], if (key == "appearance") {
                    if (session.isNight) "黑夜模式" else "白天模式"
                } else "") { open(key) }
            }
        }
    }
}
