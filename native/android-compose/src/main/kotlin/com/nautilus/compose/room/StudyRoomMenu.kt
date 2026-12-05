package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.*
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.ConversationDetail
import com.nautilus.compose.settings.learningMethods
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException

internal val teachingChoices = mapOf("default" to "沿用设置") + learningMethods

internal fun RoomState.displayTeachingChoice(): String {
    teachingMode?.let { return it }
    val record = messages.lastOrNull { it.role == "assistant" && it.fields.obj("teaching") != null }?.fields?.obj("teaching")
    val checkpoint = record?.obj(if (record.stringOrNull("status") == "applied") "current" else "before")
    return when {
        checkpoint == null || checkpoint.stringOrNull("mode_source") == "default" -> "default"
        checkpoint.stringOrNull("policy") == "adaptive" -> "adaptive"
        else -> checkpoint.stringOrNull("mode").orEmpty()
    }
}

internal fun roomFacts(state: RoomState, detail: ConversationDetail?) = buildList {
    add("消息数" to "${state.messages.size} 条")
    val context = detail?.fields?.obj("context")
    if (context != null) {
        context.stringOrNull("goal_title")?.let { add("关联计划" to it) }
        context.stringOrNull("task_title")?.let { add("关联任务" to it) }
        context.stringOrNull("due_date")?.let { add("截止" to it) }
        context.stringOrNull("progress")?.let { add("进度" to "$it%") }
        context.obj("plan_counts")?.stringOrNull("total")?.let { add("计划数" to it) }
    }
    val materials = state.selectionState?.obj("source_scope")?.getAsJsonArray("version_ids")?.size() ?: 0
    if (materials > 0) add("关联资料" to "$materials 份")
}

@Composable
internal fun StudyRoomMenu(state: RoomState, detail: ConversationDetail?, model: StudyRoomViewModel,
                           immersive: Boolean, toggle: (Boolean) -> Unit, onExit: () -> Unit, dismiss: () -> Unit, showMap: () -> Unit) {
    val c = LocalNautilusColors.current
    var page by remember { mutableStateOf("") }
    val shape = RoundedCornerShape(14.dp)
    DropdownMenu(true, dismiss, Modifier.width(248.dp), offset = DpOffset((-8).dp, 0.dp),
        shape = shape, containerColor = c.card, border = BorderStroke(1.dp, c.line)) {
        if (page.isEmpty()) {
            MenuRow("沉浸简洁模式", StudyIcons.Minimize2, { toggle(!immersive) }, modifier = Modifier.semantics {
                role = Role.Switch
                toggleableState = ToggleableState(immersive)
            }) {
                Box(Modifier.size(38.dp,22.dp).background(if (immersive) c.blue else c.line,CircleShape).padding(2.5.dp)) {
                    Spacer(Modifier.align(if (immersive) Alignment.CenterEnd else Alignment.CenterStart)
                        .size(17.dp).background(Color.White,CircleShape))
                }
            }
            HorizontalDivider(Modifier.padding(horizontal = 12.dp, vertical = 4.dp), color = c.line)
            MenuRow("学习方式", StudyIcons.BookOpen, { page = "学习方式" })
            if (state.id != null) MenuRow("分支图", StudyIcons.GitBranch, showMap)
            if (state.messages.any { it.content.isNotBlank() }) MenuRow("对话详情", StudyIcons.FileText, { page = "对话详情" })
        } else {
            Row(Modifier.fillMaxWidth().padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton({ page = "" }, Modifier.size(32.dp)) {
                    Icon(StudyIcons.ArrowLeft, "返回对话操作", Modifier.size(17.dp), tint = c.ink)
                }
                Text(page, color = c.ink, fontSize = 14.sp, fontWeight = FontWeight.Bold)
            }
            HorizontalDivider(Modifier.padding(vertical = 5.dp), color = c.line)
            if (page == "学习方式") {
                var defaultMode by remember { mutableStateOf<String?>(null) }
                LaunchedEffect(model) {
                    try { defaultMode = model.defaultTeachingMode() }
                    catch (cancelled: CancellationException) { throw cancelled }
                    catch (_: Exception) { }
                }
                val gateway = LocalGateway.current
                var brief by remember(model, state.id) { mutableStateOf(model.learningBrief) }
                LaunchedEffect(model, state.id) {
                    val id = state.id ?: return@LaunchedEffect
                    if (brief == null) try {
                        brief = gateway.exchange("learning/home", "resume", id).asJsonObject.obj("brief")
                    } catch (cancelled: CancellationException) { throw cancelled }
                    catch (_: Exception) { }
                }
                Column(Modifier.padding(horizontal = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("讲解方式", color = c.muted, fontSize = 12.sp)
                    for (pair in teachingChoices.entries.chunked(2)) {
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            for ((id,label) in pair) {
                                val selected = id == state.displayTeachingChoice()
                                val chip = RoundedCornerShape(8.dp)
                                Box(Modifier.weight(1f).clip(chip).background(if (selected) c.blue.copy(alpha=.1f) else c.surface)
                                    .border(1.dp, if (selected) c.blue else c.line, chip)
                                    .clickable(!state.busy && state.ready) { model.chooseTeaching(id) }.padding(vertical=8.dp),
                                    contentAlignment = Alignment.Center) {
                                    Text(if (id == "default" && defaultMode in learningMethods) "沿用 · ${learningMethods[defaultMode]}" else label,
                                        color = if (selected) c.blue else c.inkSecondary, fontSize=12.sp)
                                }
                            }
                            if (pair.size == 1) Spacer(Modifier.weight(1f))
                        }
                    }
                    brief?.let { TaskRoomLearningControls(it, state.busy || !state.ready) { dismiss(); onExit() } }
                }
            } else {
                Column(Modifier.padding(horizontal = 10.dp, vertical=4.dp).fillMaxWidth()
                    .background(c.surface,RoundedCornerShape(9.dp)).padding(10.dp)) {
                    roomFacts(state, detail).forEach { (key,value) ->
                        Row(Modifier.fillMaxWidth().padding(vertical=3.dp)) {
                            Text(key,Modifier.weight(1f),color=c.muted,fontSize=12.sp)
                            Text(value, color=c.ink,fontSize=12.sp,fontWeight=FontWeight.SemiBold)
                        }
                    }
                }
                MenuRow(if (state.titleBusy) "标题生成中…" else "重新生成标题", StudyIcons.Sparkles, model::regenerateTitle,
                    enabled = !state.titleBusy && state.messages.any { it.status == "complete" }) {}
                if (state.titleFailed) Text("上次标题生成失败，可重新生成。",Modifier.padding(horizontal=12.dp),color=c.red,fontSize=12.sp)
            }
        }
    }
}

@Composable
private fun MenuRow(label: String, icon: ImageVector, click: () -> Unit, modifier: Modifier = Modifier,
                    enabled: Boolean = true, trailing: @Composable () -> Unit = {
                        Icon(StudyIcons.ChevronRight,null,Modifier.size(15.dp),tint=LocalNautilusColors.current.muted)
                    }) {
    val c = LocalNautilusColors.current
    Row(modifier.fillMaxWidth().clickable(enabled=enabled,onClick=click).padding(horizontal=16.dp,vertical=10.dp),
        horizontalArrangement=Arrangement.spacedBy(10.dp),verticalAlignment=Alignment.CenterVertically) {
        Icon(icon,null,Modifier.size(17.dp),tint=c.blue)
        Text(label,Modifier.weight(1f),color=if (enabled) c.ink else c.muted,fontSize=14.sp)
        trailing()
    }
}
