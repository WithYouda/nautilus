package com.nautilus.compose.branch

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.*
import com.google.gson.JsonObject
import com.nautilus.compose.LocalClipboard
import com.nautilus.compose.data.RoomMessage
import com.nautilus.compose.room.StudyIcons
import com.nautilus.compose.room.StudyMarkdown
import com.nautilus.compose.theme.LocalNautilusColors
import com.nautilus.compose.theme.LocalStudyReadingStyle
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

@Composable
fun BranchMergeScreen(api: BranchApi, left: BranchNode, right: BranchNode, initiatorId: String,
                      onSaved: (String) -> Unit, onCancel: () -> Unit, modifier: Modifier = Modifier,
                      kind: String = "conversation", onBack: () -> Unit = onCancel) {
    key(api, left.id, right.id, initiatorId, kind) {
        val titles = listOf(left.title, right.title)
        var preview by remember { mutableStateOf<ComparisonPreview?>(null) }
        var retry by remember { mutableIntStateOf(0) }
        var error by remember { mutableStateOf("") }
        var saving by remember { mutableStateOf(false) }
        var savedId by remember { mutableStateOf<String?>(null) }
        var title by remember { mutableStateOf((if (left.title == right.title) left.title.take(53) + " · 合并笔记"
            else titles.joinToString("与")).take(60)) }
        var titleEditing by remember { mutableStateOf(false) }
        var reading by remember { mutableStateOf<Pair<Int, ComparisonTurn>?>(null) }
        val choices = remember { mutableStateMapOf<String, MergeSelection>() }
        val drafts = remember { mutableStateMapOf<String, String>() }
        var resultsOpen by remember { mutableStateOf(true) }
        val scope = rememberCoroutineScope()
        val scroll = rememberLazyListState()
        val c = LocalNautilusColors.current
        val navigate by rememberUpdatedState(onSaved)
        LaunchedEffect(retry) {
            error = ""
            try {
                val result = api.previewComparison(left.id, right.id, initiatorId, kind)
                result.cards.filterNot { it.conflict }.forEach { card ->
                    card.variants.firstOrNull()?.let { choices[card.id] = MergeSelection(card.id, "auto", it.text) }
                }
                preview = result
            } catch (cancel: CancellationException) { throw cancel }
            catch (_: Exception) { error = "比较未完成，请重新整理。" }
        }
        fun back() { if (!saving) { if (reading != null) reading = null else onBack() } }
        BackHandler { back() }
        val current = preview
        val original = reading
        val editable = !saving && savedId == null
        Column(modifier.fillMaxSize().background(c.bg)) {
            BranchHeader(if (original == null) "合并对话" else "来源原文", ::back, !saving) {
                BranchButton("取消合并", onCancel, enabled = !saving)
            }
            if (original != null) {
                ReadOriginal(original.first, titles[original.first], original.second)
            } else if (current == null) {
                Column(Modifier.padding(16.dp)) {
                    BranchText(error.ifEmpty { "正在比较两条对话…" }, 14f, color = if (error.isEmpty()) c.muted else c.red)
                    if (error.isNotEmpty()) BranchButton("重新整理", { retry++ }, outline = c.line)
                }
            } else {
                val selected = current.selections(choices, drafts.keys)
                val unresolved = current.cards.count { it.id !in choices || it.id in drafts }
                fun read(side: Int, messageId: String? = null) {
                    val source = current.sources.getOrNull(side) ?: return
                    source.original(messageId ?: source.leafId)?.let { reading = side to it }
                }
                fun choose(card: MergeCard, choice: String, text: String) {
                    choices[card.id] = MergeSelection(card.id, choice, text)
                    drafts.remove(card.id)
                }
                LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = scroll,
                    contentPadding = PaddingValues(bottom = 20.dp)) {
                    item { MergeOrigins(titles, current.sources) { side -> read(side) } }
                    if (!current.emptyReason.isNullOrBlank()) {
                        item {
                            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                BranchText("没有新增内容", 21f, weight = FontWeight.Bold, reading = true)
                                BranchText(current.emptyReason, 14f, color = c.muted)
                                BranchButton("返回选取", onBack, outline = c.line)
                            }
                        }
                    } else {
                        item {
                            Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 18.dp)) {
                                Kicker("新对话标题")
                                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    if (titleEditing) {
                                        PaperField(title, { title = it.take(60) }, "新对话标题", Modifier.weight(1f), true, editable)
                                    } else BranchText(title, 21f, Modifier.weight(1f), weight = FontWeight.Bold, reading = true, line = 29f)
                                    BranchIconButton(if (titleEditing) StudyIcons.Check else StudyIcons.Pencil,
                                        if (titleEditing) "完成编辑" else "编辑标题", { titleEditing = !titleEditing },
                                        enabled = editable && (!titleEditing || title.isNotBlank()))
                                }
                            }
                        }
                        items(current.cards.filter { it.conflict }, key = { it.id }) { card ->
                            MergeConflict(card, choices[card.id], drafts[card.id], editable,
                                choose = { v -> choose(card, v.side, v.text) },
                                read = { v -> read(if (v.side == "left") 0 else 1, v.id) },
                                edit = { drafts[card.id] = it }, cancel = { drafts.remove(card.id) },
                                apply = { choose(card, "manual", it.trim()) })
                        }
                        item {
                            val label = if (resultsOpen) "收起结果" else "查看合并结果"
                            BranchText("$label · ${choices.size} 项", 13.5f,
                                Modifier.padding(start = 16.dp, top = 14.dp).clickable(role = Role.Button) { resultsOpen = !resultsOpen }
                                    .padding(vertical = 7.dp), c.blue, FontWeight.Bold)
                        }
                        if (resultsOpen) items(current.cards.filter { it.id in choices }, key = { "result-${it.id}" }) { card ->
                            Column(Modifier.padding(horizontal = 16.dp)) {
                                HorizontalDivider(color = c.line.copy(alpha = if (c.night) .07f else .72f))
                                Spacer(Modifier.height(9.dp))
                                BranchText(choices.getValue(card.id).text, 14.5f, reading = true, line = 23.5f)
                                Row(Modifier.padding(top = 4.dp, bottom = 9.dp)) {
                                    card.variants.forEach { variant ->
                                        val side = if (variant.side == "left") 0 else 1
                                        Row(Modifier.clickable(role = Role.Button) { read(side, variant.id) }
                                            .padding(end = 9.dp, top = 3.dp, bottom = 3.dp),
                                            horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
                                            BranchText("原文 ${if (side == 0) "A" else "B"}", 12f, color = c.blue, weight = FontWeight.Medium)
                                            BranchJump()
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                if (error.isNotEmpty()) BranchText(error, 13f, Modifier.padding(horizontal = 16.dp, vertical = 6.dp), color = c.red)
                val previewId = current.previewId
                if (previewId != null) {
                    HorizontalDivider(color = c.line)
                    Row(Modifier.fillMaxWidth().background(c.card).padding(start = 16.dp, end = 16.dp, top = 10.dp, bottom = 14.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        val status = when {
                            unresolved > 0 -> "待处理 ${unresolved} 处冲突"
                            current.cards.any { it.conflict } -> "冲突已处理"
                            else -> "没有冲突"
                        }
                        BranchText(status, 12.5f, Modifier.weight(1f), c.muted)
                        BranchButton(if (saving) "正在保存…" else if (savedId != null) "打开合并对话" else "创建合并对话", {
                            if (!saving && selected != null && title.isNotBlank()) {
                                saving = true; error = ""
                                scope.launch {
                                    try {
                                        val id = savedId ?: api.confirmComparison(previewId, title, selected).also { savedId = it }
                                        navigate(id)
                                    } catch (cancel: CancellationException) { throw cancel }
                                    catch (_: Exception) { error = if (savedId == null) "未能保存合并对话。草稿已保留。" else "打开失败，请重试。" }
                                    finally { saving = false }
                                }
                            }
                        }, enabled = !saving && selected != null && title.isNotBlank(), background = c.deep, tint = c.onDeep,
                            height = 40.dp, icon = branchMergeIcon)
                    }
                }
            }
        }
    }
}

@Composable
private fun Kicker(label: String) {
    BranchText(label, 11.5f, Modifier.padding(bottom = 6.dp), LocalNautilusColors.current.blue, FontWeight.Bold)
}

@Composable
private fun MergeOrigins(titles: List<String>, sources: List<ComparisonSource>, read: (Int) -> Unit) {
    val c = LocalNautilusColors.current
    Column(Modifier.fillMaxWidth().background(c.soft).padding(start = 16.dp, end = 16.dp, top = 13.dp, bottom = 11.dp)) {
        Kicker("合并来源")
        Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min), verticalAlignment = Alignment.CenterVertically) {
            titles.forEachIndexed { i, title ->
                val source = sources.getOrNull(i)
                if (i > 0) Spacer(Modifier.fillMaxHeight().width(1.dp).background(c.line))
                Row(Modifier.weight(1f).clickable(enabled = source?.original() != null, role = Role.Button) { read(i) }
                    .padding(start = if (i == 0) 0.dp else 10.dp, end = 6.dp, top = 6.dp, bottom = 6.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                    SourceBadge(if (i == 0) "A" else "B")
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        BranchText(title, 12.5f, weight = FontWeight(650), maxLines = 1)
                        BranchText(source?.lastQuestion.orEmpty(), 11f, color = c.muted, maxLines = 1)
                    }
                    BranchJump()
                }
            }
        }
    }
    HorizontalDivider(color = c.line)
}

@Composable
private fun MergeConflict(card: MergeCard, selection: MergeSelection?, draft: String?, enabled: Boolean,
                          choose: (MergeVariant) -> Unit, read: (MergeVariant) -> Unit,
                          edit: (String) -> Unit, cancel: () -> Unit, apply: (String) -> Unit) {
    val c = LocalNautilusColors.current
    Column(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 15.dp)) {
        HorizontalDivider(color = c.line)
        Row(Modifier.padding(top = 13.dp, bottom = 9.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val resolved = selection != null && draft == null
            BranchText(if (resolved) "已解决" else "冲突", 11f, Modifier.alignByBaseline(),
                color = if (resolved) c.blue else c.red, weight = FontWeight.Bold)
            BranchText(card.topic, 14.5f, Modifier.alignByBaseline(), weight = FontWeight.Bold)
        }
        card.variants.forEach { variant ->
            val chosen = selection?.choice == variant.side
            val side = if (variant.side == "left") "A" else "B"
            Row(Modifier.fillMaxWidth().padding(bottom = 6.dp).clip(RoundedCornerShape(5.dp))
                .background(if (chosen) c.selectedBg else c.soft).drawBehind {
                    if (chosen) drawRect(c.deep, size = Size(3.dp.toPx(), size.height))
                }, verticalAlignment = Alignment.CenterVertically) {
                Row(Modifier.weight(1f).clickable(enabled, role = Role.Button) { choose(variant) }
                    .semantics { selected = chosen }.padding(start = 10.dp, end = 8.dp, top = 9.dp, bottom = 9.dp),
                    horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                    SourceBadge(if (chosen) "✓" else side, Modifier.padding(top = 2.dp), 21.dp, 11.5f,
                        if (chosen) c.deep else c.card, if (chosen) c.onDeep else c.blue)
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        BranchText("${if (chosen) "已采用" else "采用"} $side", 11f, color = c.blue, weight = FontWeight.SemiBold)
                        BranchText(variant.text, 14.5f, reading = true, line = 23f)
                    }
                }
                Box(Modifier.size(32.dp).clickable(enabled, role = Role.Button) { read(variant) }
                    .semantics { contentDescription = "查看原文 $side · ${card.topic}" }, contentAlignment = Alignment.Center) { BranchJump() }
            }
        }
        if (draft != null) {
            PaperField(draft, edit, "手动合并 · ${card.topic}", Modifier.fillMaxWidth(), false, enabled)
            Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BranchButton("采用这段", { apply(draft) }, enabled = enabled && draft.isNotBlank(), background = c.blueSoft)
                BranchButton("取消", cancel, enabled = enabled, tint = c.inkSecondary, outline = c.line)
            }
        } else {
            Row(Modifier.clickable(enabled, role = Role.Button) { edit(selection?.text.orEmpty()) }
                .padding(horizontal = 2.dp, vertical = 7.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                Icon(StudyIcons.Pencil, null, Modifier.size(13.5.dp), tint = c.blue)
                BranchText(if (selection?.choice == "manual") "修改合写结果" else "手动合并", 12.5f, color = c.blue, weight = FontWeight.SemiBold)
            }
            if (selection?.choice == "manual") BranchText(selection.text, 14.5f, reading = true, line = 23f)
        }
    }
}

@Composable
private fun PaperField(value: String, change: (String) -> Unit, label: String, modifier: Modifier, single: Boolean, enabled: Boolean) {
    val c = LocalNautilusColors.current
    val focus = remember { FocusRequester() }
    val family = LocalStudyReadingStyle.current.fontFamily
    BasicTextField(value, change, modifier.focusRequester(focus).background(c.soft).drawBehind {
        drawLine(c.blue, Offset(0f, size.height - 1.dp.toPx()), Offset(size.width, size.height - 1.dp.toPx()), 2.dp.toPx())
    }.semantics { contentDescription = label }.padding(if (single) 4.dp else 8.dp),
        textStyle = TextStyle(color = c.ink, fontFamily = family, fontSize = if (single) 19.sp else 14.5.sp,
            lineHeight = if (single) 26.sp else 23.sp, fontWeight = if (single) FontWeight.SemiBold else FontWeight.Normal),
        enabled = enabled, singleLine = single, minLines = if (single) 1 else 3, cursorBrush = SolidColor(c.blue),
        decorationBox = { field ->
            Box {
                if (!single && value.isEmpty()) BranchText("写下最终采用的结论", 14.5f, color = c.muted, reading = true)
                field()
            }
        })
    LaunchedEffect(Unit) { focus.requestFocus() }
}

@Composable
private fun ReadOriginal(side: Int, title: String, turn: ComparisonTurn) {
    val c = LocalNautilusColors.current
    val clipboard = LocalClipboard.current
    val message = remember(turn) { RoomMessage(turn.id, "assistant", turn.answer, "", "complete", JsonObject()) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 18.dp, end = 18.dp, top = 18.dp, bottom = 24.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
            SourceBadge(if (side == 0) "A" else "B")
            BranchText("来源原文", 12f, color = c.blue, weight = FontWeight.SemiBold)
        }
        BranchText(title, 21f, Modifier.padding(top = 10.dp, bottom = 18.dp), weight = FontWeight.Bold, reading = true, line = 29f)
        BranchText("原问题", 12f, Modifier.padding(bottom = 5.dp), c.muted, FontWeight.SemiBold)
        BranchText(turn.question, 15f, reading = true, line = 25.2f)
        BranchText("原回答", 12f, Modifier.padding(top = 16.dp, bottom = 5.dp), c.muted, FontWeight.SemiBold)
        StudyMarkdown(message, immediate = true) { clipboard.copyText("原回答", it) }
    }
}
