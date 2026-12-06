package com.nautilus.compose.room

import androidx.activity.compose.BackHandler
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Home
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.nautilus.compose.home.reducedMotion
import com.nautilus.compose.hub.ConversationHubApi
import com.nautilus.compose.hub.HubRow
import com.nautilus.compose.ports.NativeRoomRequest
import com.nautilus.compose.theme.LocalNautilusColors
import dev.chrisbanes.haze.*
import kotlinx.coroutines.CancellationException

internal enum class RoomSection(val title: String) { Home("首页"), Plans("学习计划"), Library("学习库"), Settings("设置") }

internal fun sidebarRows(rows: List<HubRow>, current: String?) =
    rows.filter { it.collection == "inbox" || it.id == current && it.collection == "archive" }
        .sortedWith(compareByDescending<HubRow> { it.id == current }.thenByDescending { it.lastAt })

internal val roomSilk = CubicBezierEasing(.19f, 1f, .22f, 1f)

@Composable internal fun Modifier.headerGlass(haze: HazeState): Modifier {
    val c = LocalNautilusColors.current
    return clip(CircleShape).hazeEffect(haze, HazeStyle(backgroundColor = c.bg, tint = HazeTint(c.card.copy(alpha = .64f)),
        blurRadius = 14.dp, noiseFactor = 0f)).border(1.dp, c.line.copy(alpha = .6f), CircleShape)
}

@Composable internal fun SidebarGlassButton(haze: HazeState, enabled: Boolean, open: () -> Unit) {
    val c = LocalNautilusColors.current
    Box(Modifier.size(38.dp).headerGlass(haze).clickable(enabled, onClickLabel = "打开侧边栏", onClick = open)
        .semantics { contentDescription = "侧边栏" }, contentAlignment = Alignment.Center) {
        Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
            for (w in listOf(16, 12, 8)) Spacer(Modifier.size(w.dp, 1.8.dp).background(c.ink, CircleShape))
        }
    }
}

@Composable internal fun RoomSidebar(open: Boolean, current: String?, title: String, close: () -> Unit,
                                    section: (RoomSection) -> Unit, request: (NativeRoomRequest) -> Unit) {
    val c = LocalNautilusColors.current
    val reduce = reducedMotion()
    val gateway = LocalGateway.current
    val api = remember(gateway) { ConversationHubApi(gateway) }
    var rows by remember(api) { mutableStateOf(emptyList<HubRow>()) }
    var error by remember(open) { mutableStateOf(false) }
    var retry by remember { mutableIntStateOf(0) }
    var pending by remember(open) { mutableStateOf<HubRow?>(null) }
    LaunchedEffect(open, pending) {
        val row = pending ?: return@LaunchedEffect
        if (open) try {
            val target = api.destination(row)
            close()
            request(NativeRoomRequest(row.id, row.title, target.scope, target.targetId, false, null))
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) { error = true; pending = null }
    }
    LaunchedEffect(open, retry, api, current) {
        if (open) try {
            error = false
            rows = sidebarRows(api.list().items, current)
        } catch (e: CancellationException) { throw e }
        catch (_: Exception) { error = true }
    }
    BackHandler(enabled = open, onBack = close)
    AnimatedVisibility(open, enter = fadeIn(tween(if (reduce) 0 else 260)), exit = fadeOut(tween(if (reduce) 0 else 260))) {
        Spacer(Modifier.fillMaxSize().background(Color(0x570F1722)).pointerInput(Unit) { detectTapGestures { close() } })
    }
    AnimatedVisibility(open, enter = slideInHorizontally(tween(if (reduce) 0 else 360, easing = roomSilk)) { -it },
        exit = slideOutHorizontally(tween(if (reduce) 0 else 360, easing = roomSilk)) { -it }) {
        val shape = RoundedCornerShape(topEnd = 28.dp, bottomEnd = 28.dp)
        Column(Modifier.width(296.dp).fillMaxHeight().shadow(12.dp, shape).background(c.card, shape).clip(shape)
            .pointerInput(Unit) { detectTapGestures { } }.padding(horizontal = 14.dp, vertical = 20.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                Text("学海无涯", Modifier.weight(1f), fontSize = 17.sp, fontWeight = FontWeight.Bold, color = c.ink)
                Box(Modifier.size(30.dp).clip(CircleShape).background(c.red).clickable {
                    close(); request(NativeRoomRequest(null, null, "independent", null, true, null))
                }, contentAlignment = Alignment.Center) { Icon(StudyIcons.Plus, "新对话", Modifier.size(18.dp), tint = Color.White) }
            }
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                RoomSection.entries.chunked(2).forEach { pair ->
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        pair.forEach { item ->
                            Row(Modifier.weight(1f).clip(RoundedCornerShape(14.dp)).background(c.surface)
                                .clickable { close(); section(item) }.padding(horizontal = 11.dp, vertical = 9.dp),
                                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Icon(when(item) {
                                    RoomSection.Home -> Icons.Outlined.Home
                                    RoomSection.Plans -> StudyIcons.Calendar
                                    RoomSection.Library -> StudyIcons.BookOpen
                                    RoomSection.Settings -> StudyIcons.Settings
                                }, null, Modifier.size(16.dp), tint = c.blue)
                                Text(item.title, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.ink)
                            }
                        }
                    }
                }
            }
            Text("最近对话", Modifier.padding(start = 6.dp), fontSize = 12.sp, color = c.muted)
            if (error) TextButton({ retry++ }) { Text("读取失败，重试") }
            LazyColumn(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (rows.none { it.id == current }) item { SidebarRow(if (current == null) "新对话" else title, "", true, close) }
                items(rows, key = { it.key }) { row ->
                    val active = row.id == current
                    SidebarRow(if (active) title else row.title, row.lastAt.take(10).drop(5), active) {
                        if (active) close()
                        else if (pending == null) pending = row
                    }
                }
            }
        }
    }
}

@Composable private fun SidebarRow(title: String, date: String, active: Boolean, tap: () -> Unit) {
    val c = LocalNautilusColors.current
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(if (active) c.blue.copy(alpha = .09f) else Color.Transparent)
        .clickable(onClick = tap).padding(horizontal = 12.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        if (active) Spacer(Modifier.size(6.dp).background(c.blue, CircleShape))
        Text(title, Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, fontSize = 14.sp,
            color = if (active) c.blue else c.inkSecondary, fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal)
        Text(date, color = c.muted, fontSize = 11.sp)
    }
}
