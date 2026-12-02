package com.nautilus.compose.branch

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

@Composable
fun BranchMergeScreen(api: BranchApi, left: BranchNode, right: BranchNode, initiatorId: String,
                      onSaved: (String) -> Unit, onCancel: () -> Unit, modifier: Modifier = Modifier,
                      kind: String = "conversation") {
    key(api, left.id, right.id, initiatorId, kind) {
        var sources by remember { mutableStateOf<List<ComparisonSource>>(emptyList()) }
        var preview by remember { mutableStateOf<ComparisonPreview?>(null) }
        var compare by remember { mutableStateOf(false) }
        var retry by remember { mutableIntStateOf(0) }
        var error by remember { mutableStateOf("") }
        var saving by remember { mutableStateOf(false) }
        var title by remember { mutableStateOf((if (left.title == right.title) left.title.take(52) + " · 合并笔记"
            else left.title + "与" + right.title).take(60)) }
        var reading by remember { mutableStateOf<Pair<String, ComparisonTurn>?>(null) }
        val choices = remember { mutableStateMapOf<String, MergeSelection>() }
        val drafts = remember { mutableStateMapOf<String, String>() }
        val scope = rememberCoroutineScope()
        val scroll = rememberLazyListState()
        val colors = LocalNautilusColors.current
        val saved by rememberUpdatedState(onSaved)
        LaunchedEffect(compare, retry) {
            error = ""
            try {
                if (!compare) sources = api.getComparisonSources(left.id, right.id, kind)
                else preview = api.previewComparison(left.id, right.id, initiatorId, kind)
            } catch (cancel: CancellationException) { throw cancel }
            catch (_: Exception) { error = if (compare) "比较未完成，请重新整理。" else "来源读取失败，请重试。" }
        }
        BackHandler { if (!saving) { if (reading != null) reading = null else onCancel() } }
        Column(modifier.fillMaxSize().background(colors.bg).padding(horizontal = 14.dp)) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(if (reading != null) "来源原文" else "合并对话", Modifier.weight(1f), fontWeight = FontWeight.Bold)
                TextButton(onCancel, enabled = !saving) { Text("取消合并") }
            }
            val original = reading
            val current = preview
            if (original != null) {
                TextButton({ reading = null }) { Text("返回比较") }
                Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(original.first, fontWeight = FontWeight.Bold)
                    Text(original.second.question, fontWeight = FontWeight.SemiBold)
                    SelectionContainerText(original.second.answer)
                }
            } else {
                if (error.isNotEmpty()) Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(error, Modifier.weight(1f))
                    if (current == null) TextButton({ retry++ }) { Text("重试") }
                }
                if (current == null) {
                    if (compare && error.isEmpty()) Text("正在比较两条对话…")
                    else if (!compare) {
                        listOf(left, right).forEachIndexed { i, node ->
                            Text("${if (i == 0) "A" else "B"} · ${node.title}", fontWeight = FontWeight.Bold)
                            sources.find { it.id == node.id }?.let { Text(it.lastQuestion, Modifier.padding(bottom = 12.dp)) }
                        }
                        Button({ compare = true }, enabled = sources.size == 2) { Text("比较来源") }
                    }
                } else {
                    LazyColumn(Modifier.weight(1f), state = scroll, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        item {
                            OutlinedTextField(title, { title = it.take(60) }, Modifier.fillMaxWidth(),
                                label = { Text("新对话标题") }, singleLine = true, enabled = !saving)
                            current.sources.forEachIndexed { i, source ->
                                val turn = source.turns.orEmpty().find { it.id == source.leafId }
                                TextButton({ if (turn != null) reading = (if (i == 0) left.title else right.title) to turn },
                                    enabled = turn != null && !saving) {
                                    Text("${if (i == 0) "A" else "B"} · ${if (i == 0) left.title else right.title}")
                                    JumpMark()
                                }
                            }
                        }
                        current.emptyReason?.let { reason -> item { Text(reason) } }
                        items(current.cards, key = { it.id }) { card ->
                            val selection = choices[card.id]
                            OutlinedCard(Modifier.fillMaxWidth()) {
                                Column(Modifier.padding(12.dp)) {
                                    Text(card.topic, fontWeight = FontWeight.Bold)
                                    if (!card.conflict) Text(card.variants.firstOrNull()?.text.orEmpty())
                                    card.variants.forEach { variant ->
                                        val index = if (variant.side == "left") 0 else 1
                                        val side = if (index == 0) "A" else "B"
                                        val turn = current.sources.getOrNull(index)?.turns.orEmpty()
                                            .find { it.id == variant.id || it.questionId == variant.id }
                                        if (card.conflict) {
                                            Text(variant.text)
                                            FilterChip(selection?.choice == variant.side, {
                                                choices[card.id] = MergeSelection(card.id, variant.side, variant.text)
                                            }, { Text("采用 $side") }, enabled = !saving)
                                        }
                                        TextButton({ if (turn != null) reading = "原文 $side" to turn }, enabled = turn != null && !saving) {
                                            Text("原文 $side"); JumpMark()
                                        }
                                    }
                                    if (card.conflict) {
                                        FilterChip(selection?.choice == "manual", {
                                            choices[card.id] = MergeSelection(card.id, "manual", drafts[card.id].orEmpty())
                                        }, { Text("手动合写") }, enabled = !saving)
                                        if (selection?.choice == "manual") OutlinedTextField(drafts[card.id].orEmpty(), {
                                            drafts[card.id] = it
                                            choices[card.id] = MergeSelection(card.id, "manual", it.trim())
                                        }, Modifier.fillMaxWidth(), label = { Text("合写结果") }, enabled = !saving)
                                    }
                                }
                            }
                        }
                    }
                    if (current.previewId != null) {
                        val selected = current.selections(choices)
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            val remaining = current.cards.count { it.conflict && choices[it.id]?.text.isNullOrBlank() }
                            Text(if (remaining > 0) "待处理 $remaining 处冲突" else "已整理 ${current.cards.size} 项", Modifier.weight(1f))
                            Button({
                                if (!saving && selected != null) {
                                    saving = true; error = ""
                                    scope.launch {
                                        try { saved(api.confirmComparison(current.previewId, title, selected)) }
                                        catch (cancel: CancellationException) { throw cancel }
                                        catch (_: Exception) { error = "未能保存合并对话。草稿已保留。" }
                                        finally { saving = false }
                                    }
                                }
                            }, enabled = selected != null && title.isNotBlank() && !saving) { Text(if (saving) "正在保存…" else "创建合并对话") }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SelectionContainerText(text: String) {
    androidx.compose.foundation.text.selection.SelectionContainer { Text(text) }
}
