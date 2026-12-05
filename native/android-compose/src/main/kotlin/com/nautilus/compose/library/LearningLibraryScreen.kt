package com.nautilus.compose.library

import android.net.Uri
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.selection.selectable
import androidx.compose.ui.Alignment
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.draw.clip
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.AccountTree
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.google.gson.JsonObject
import com.nautilus.compose.LocalClipboard
import com.nautilus.compose.LocalExport
import com.nautilus.compose.data.*
import com.nautilus.compose.media.StudyPictureViewer
import com.nautilus.compose.plans.*
import com.nautilus.compose.room.*
import com.nautilus.compose.ports.*
import org.commonmark.node.AbstractVisitor
import org.commonmark.node.Image
import org.commonmark.parser.IncludeSourceSpans
import org.commonmark.parser.Parser
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException

/** Supplies the same session-bound image loader and host actions as the native study room. */
@Composable
fun LibraryMediaHost(host: HostSessionPort, browser: HostBrowserPort, clipboard: HostClipboardPort,
    export: HostExportPort, content: @Composable () -> Unit) {
    val identity by host.session.collectAsState()
    key(host, identity.origin, identity.ownerId, identity.profileId, identity.generation) {
        CompositionLocalProvider(LocalHost provides host, LocalBrowser provides browser, LocalClipboard provides clipboard,
            LocalExport provides export, LocalPrivateLoader provides privateLoader(host, identity), content = content)
    }
}

@Composable
fun LearningLibraryScreen(
    gateway: GatewayRuntimeClient,
    initialDelegationId: String? = null,
    onOpenRoom: (conversationId: String?, title: String?, scope: String, targetId: String?, newConversation: Boolean) -> Unit,
    modifier: Modifier = Modifier,
    onOpenSession: (String, String?, JsonObject?) -> Unit = { id, title, _ ->
        onOpenRoom(id, title, "independent", null, false)
    },
) {
    val api = remember(gateway) { LibraryApi(gateway) }
    var record by rememberSaveable(initialDelegationId) { mutableStateOf(initialDelegationId) }
    var graph by rememberSaveable { mutableStateOf(false) }
    var materialsTab by rememberSaveable { mutableStateOf(false) }
    var filter by rememberSaveable { mutableStateOf("全部") }
    var type by rememberSaveable { mutableStateOf("全部") }
    var query by rememberSaveable { mutableStateOf("") }
    var records by remember(api) { mutableStateOf<Records?>(null) }
    var materials by remember(api) { mutableStateOf<JsonObject?>(null) }
    var recordError by remember { mutableStateOf("") }
    var materialError by remember { mutableStateOf("") }
    var recordsRevision by remember { mutableIntStateOf(0) }
    var materialsRevision by remember { mutableIntStateOf(0) }
    LaunchedEffect(api,recordsRevision) {
        recordError = ""
        try { records = api.records() } catch (e: CancellationException) { throw e } catch (e: Exception) { recordError = failure(e) }
    }
    LaunchedEffect(api,materialsRevision) {
        materialError = ""
        try { materials = api.materials() } catch (e: CancellationException) { throw e } catch (e: Exception) { materialError = failure(e) }
    }
    val recordScroll = rememberLazyListState()
    val materialScroll = rememberLazyListState()
    val c = LocalNautilusColors.current
    val holder = androidx.compose.runtime.saveable.rememberSaveableStateHolder()
    Column(modifier.fillMaxSize().background(c.bg).padding(horizontal = 16.dp)) {
        val id = record
        if (id != null) {
            RecordDetailScreen(api, id, records?.let { list -> list.items.find { it.id == id }?.let(list::label) },
                onOpenSession, { record = null; recordsRevision++ })
        } else if (graph) holder.SaveableStateProvider("graph") { OutcomeGraphScreen(api, { graph = false }, { record = it }) }
        else {
            PageHeading("学习库") { FilledTonalButton({ graph = true }, colors = ButtonDefaults.filledTonalButtonColors(
                containerColor = c.surface, contentColor = c.blue)) {
                Icon(Icons.Outlined.AccountTree, null, Modifier.size(17.dp))
                Spacer(Modifier.width(5.dp))
                Text("成果图")
            } }
            val versions = materials?.rows("versions")
            Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(c.surface).padding(3.dp)) {
                listOf("成果与记录" to records?.items?.size, "资料" to versions?.size).forEachIndexed { i, (label, count) ->
                    val active = materialsTab == (i == 1)
                    Box(Modifier.weight(1f).clip(RoundedCornerShape(8.dp))
                        .background(if (active) c.card else c.surface)
                        .selectable(active, role = Role.Tab) { materialsTab = i == 1 }) {
                        Row(Modifier.align(Alignment.Center).padding(vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                            Text(label, color = c.ink, fontWeight = if (active) FontWeight.Bold else FontWeight.Normal)
                            Spacer(Modifier.width(5.dp))
                            Badge(count?.toString() ?: "–")
                        }
                        if (active) Spacer(Modifier.align(Alignment.BottomCenter).fillMaxWidth().height(2.dp).background(c.red))
                    }
                }
            }
            if (materialsTab) {
                OutlinedTextField(query,{ query = it },Modifier.fillMaxWidth(), singleLine = true, label = { Text("搜索资料标题或内容") },
                    trailingIcon = { if (query.isNotEmpty()) TextButton({ query = "" }) { Text("清空") } })
                Choices(materialFilters,type) { type = it }
            } else Choices(recordFilters,filter) { filter = it }
            val error = if (materialsTab) materialError else recordError
            if (error.isNotEmpty()) {
                Text(error)
                TextButton({ if (materialsTab) materialsRevision++ else recordsRevision++ }) { Text("重试") }
            } else if ((materialsTab && versions == null) || (!materialsTab && records == null)) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (materialsTab && versions != null) {
                val visible = remember(versions,query,type) { filterMaterials(versions,query,type) }
                LazyColumn(state = materialScroll, verticalArrangement = Arrangement.spacedBy(10.dp), contentPadding = PaddingValues(vertical = 10.dp)) {
                    if (visible.isEmpty()) item { Text(if (versions.isEmpty()) "还没有保存的资料。" else "没有匹配的资料。") }
                    items(visible,key = { it.id }) { material -> MaterialCard(api,material) { materialsRevision++ } }
                    items(materials?.strings("purge_retry_ids").orEmpty(),key = { "purge/$it" }) { materialId ->
                        var retry by remember { mutableStateOf(false) }
                        TextButton({ retry = true }) { Text("重试清除资料副本") }
                        if (retry) MaterialConfirmation(api,materialId,true,{ retry = false }) { retry = false; materialsRevision++ }
                    }
                }
            } else if (!materialsTab) records?.let { list ->
                val visible = list.filtered(filter)
                LazyColumn(state = recordScroll, verticalArrangement = Arrangement.spacedBy(10.dp), contentPadding = PaddingValues(vertical = 10.dp)) {
                    if (visible.isEmpty()) item {
                        Paper(Modifier.fillMaxWidth()) {
                            Text(if (list.items.isEmpty()) "还没有学习记录。创建计划并开始学习后，记录会出现在这里。" else "这个状态下还没有记录。",
                                Modifier.padding(8.dp), color = c.inkSecondary)
                        }
                    }
                    items(visible,key = { it.id }) { item ->
                        Paper(Modifier.fillMaxWidth().clickable { record = item.id }) {
                            Badge(list.label(item))
                            Text(item.text("title"), style = MaterialTheme.typography.titleMedium,fontWeight = FontWeight.Bold)
                            Text(listOf(item.text("goal_title").ifBlank { "独立学习" },item.text("plan_title")).filter { it.isNotBlank() }.joinToString(" · "))
                            Text("${item.text("verification_count")} 次验证", color = c.inkSecondary)
                        }
                    }
                }
            }
        }
    }
}

@Composable private fun MaterialCard(api: LibraryApi, m: JsonObject, refresh: () -> Unit) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    var picture by rememberSaveable { mutableStateOf(false) }
    var operation by remember { mutableStateOf<Boolean?>(null) }
    val title = m.text("title").ifBlank { "未命名资料" }
    val type = materialType(m)
    val content = m.text("content")
    val url = "/api/materials/library/versions/${Uri.encode(m.id)}/image"
    Paper(Modifier.fillMaxWidth()) {
        Column(Modifier.fillMaxWidth().clickable { expanded = !expanded }.padding(vertical = 5.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium,fontWeight = FontWeight.Bold)
            Text(type + if (expanded) " ▴" else " ▾")
        }
        if (type == "图片") RoomImage(url,title,Modifier.fillMaxWidth().height(176.dp).clickable { picture = true }, crop = true)
        if (expanded) {
            if (content.isNotBlank()) {
                LibraryNote(m.id, title, content)
            }
            Row {
                TextButton({ operation = false }) { Text("从库中移除") }
                TextButton({ operation = true }) { Text("彻底清除") }
            }
        } else if (type != "图片") Text(content.take(400),maxLines = 3,overflow = TextOverflow.Ellipsis)
    }
    if (picture) StudyPictureViewer(url,title,null,LocalHost.current,LocalExport.current,{ picture = false })
    operation?.let { purge -> MaterialConfirmation(api, m.text("material_id"),purge,{ operation = null }) { operation = null; refresh() } }
}

@Composable private fun MaterialConfirmation(api: LibraryApi, id: String, purge: Boolean, close: () -> Unit, done: () -> Unit) {
    val action = rememberAction()
    FormDialog(if (purge) "彻底清除这份资料？" else "从资料库移除？",close,action) {
        Text(if (purge) "所有版本和原件将被永久清除，引用资料的对话及相关回答也可能受影响。此操作无法撤销。" else "已有对话中的引用和回答会保留。")
        Loaded(id,purge,load = { if (purge) api.purgeScope(id) else JsonObject() }) { scope ->
            if (scope["enabled"]?.asBoolean == true) Text("将清除 ${scope.strings("target_devices").size} 台设备的受管理副本。")
            Button({ action.run { api.remove(id,purge,scope.stringOrNull("digest")); done() } }, enabled = !action.busy) {
                Text(if (purge) "确认清除" else "确认移除")
            }
        }
    }
}

// A library note has no active conversation to receive annotated attachments.
// Keep Markdown structure and route embedded images to the library viewer.
private val noteParser = Parser.builder().includeSourceSpans(IncludeSourceSpans.BLOCKS_AND_INLINES).build()
private data class NoteLink(val start: Int, val end: Int, val url: String)
private fun noteImages(source: String): Pair<String,Map<String,String>> {
    if ('!' !in source) return source to emptyMap()
    val links = mutableListOf<NoteLink>()
    noteParser.parse(source).accept(object : AbstractVisitor() {
        override fun visit(image: Image) {
            val first = image.sourceSpans.firstOrNull() ?: return
            val last = image.sourceSpans.last()
            links += NoteLink(first.inputIndex,last.inputIndex + last.length,image.destination)
        }
    })
    val body = StringBuilder(source)
    val targets = mutableMapOf<String,String>()
    for (image in links.asReversed()) {
        val key = "nautilus-note-image-" + image.start
        targets[key] = image.url
        body.replace(image.start,image.end,"[查看图片]($key)")
    }
    return body.toString() to targets
}

@Composable private fun LibraryNote(id: String, title: String, source: String) {
    val clipboard = LocalClipboard.current
    val browser = LocalBrowser.current
    val (body, images) = remember(source) { noteImages(source) }
    var picture by remember { mutableStateOf<String?>(null) }
    val links = remember(browser, images) {
        object : HostBrowserPort {
            override fun openExternal(url: String) {
                val image = images[url]
                if (image?.startsWith("/api/") == true) picture = image else browser.openExternal(image ?: url)
            }
        }
    }
    CompositionLocalProvider(LocalBrowser provides links) {
        StudyMarkdown(RoomMessage(id,"user",body,"","complete",JsonObject())) { clipboard.copyText(title,it) }
    }
    picture?.let { StudyPictureViewer(it,title,null,LocalHost.current,LocalExport.current,{ picture = null }) }
}
