package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.shape.*
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.google.gson.*
import com.nautilus.compose.ports.HostAppControlPort
import com.nautilus.compose.settings.providerModelType
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.*

internal val LocalAppControl = staticCompositionLocalOf<HostAppControlPort> { error("Missing preferences") }
private const val favoritesKey = "nautilus.room.model_favorites"

internal data class ModelRow(val provider: JsonObject,val model: JsonObject,val options: JsonObject?,val spec: JsonObject?) {
    val providerId = provider["id"].asString
    val id = model["id"].asString
    val upstream = model["model_id"].asString
    val name = options?.stringOrNull("name") ?: model.stringOrNull("display_name") ?: upstream
    val providerName = provider["display_name"].asString
    val key = "$providerId:$id"
}

internal fun modelPickerGroups(rows: List<ModelRow>, filter: String) =
    rows.filter { row ->
        listOf(row.providerName, row.name, row.upstream).any { it.contains(filter, ignoreCase = true) }
    }.groupBy { it.providerId }

internal fun balanceText(snapshot: JsonElement?): String? {
    val balance = snapshot?.takeIf { it.isJsonObject }?.asJsonObject ?: return null
    val amount = balance.stringOrNull("amount")?.takeIf { it.isNotBlank() } ?: return null
    return when (val currency = balance.stringOrNull("currency").orEmpty()) {
        "CNY" -> "¥$amount"
        "USD" -> "$" + amount
        else -> "$amount $currency".trimEnd()
    }
}

internal class RoomModelCatalog(private val api: StudyRoomTools) {
    var rows by mutableStateOf<List<ModelRow>?>(null)
        private set
    var failed by mutableStateOf(false)
        private set
    val balances = mutableStateMapOf<String, String>()
    private var loading = false

    suspend fun refresh() {
        if (loading) return
        loading = true
        try {
            coroutineScope {
                val specs = async { api.gateway.exchange("ai","model-ability-specs").asJsonObject }
                val providers = api.providers().filter { it.stringOrNull("enabled") == "true" }
                providers.forEach { provider ->
                    launch {
                        val id = provider["id"].asString
                        val balance = try { balanceText(api.gateway.exchange("ai", "providers", id, "balance-last")) }
                        catch (e: CancellationException) { throw e }
                        catch (_: Exception) { null }
                        if (balance == null) balances.remove(id) else balances[id] = balance
                    }
                }
                rows = providers.map { provider ->
                    async {
                        val options = api.gateway.exchange("ai","providers",provider["id"].asString,"connection")
                            .asJsonObject.obj("model_options")
                        val abilities = specs.await()
                        provider.rows("models").filter { it.stringOrNull("enabled") == "true" }.map { model ->
                            val id = model["model_id"].asString
                            ModelRow(provider,model,options?.obj(id),abilities.obj(id))
                        }
                    }
                }.awaitAll().flatten()
            }
            failed = false
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            failed = true
        } finally {
            loading = false
        }
    }
}

@Composable internal fun RoomModelPicker(catalog: RoomModelCatalog,config: JsonObject?,busy: Boolean,close: () -> Unit,
    openProviders: () -> Unit, select: (String?,String?) -> Unit,
    selectReasoning: (String, String, JsonObject, Boolean) -> Unit, modelChanging: Boolean = false,
    completedWrites: Int = 0) {
    val control = LocalAppControl.current
    val c = LocalNautilusColors.current
    val scope = rememberCoroutineScope()
    var favorites by remember(control) { mutableStateOf(runCatching {
        JsonParser.parseString(control.readNativePreference(favoritesKey) ?: "[]").asJsonArray.map { it.asString }.toSet()
    }.getOrDefault(emptySet())) }
    var filter by remember { mutableStateOf("") }
    val effective = config?.obj("effective")
    val groups = remember(catalog.rows,filter) {
        modelPickerGroups(catalog.rows.orEmpty(), filter)
    }
    val pinned = remember(groups,favorites) { groups.values.flatten().filter { it.key in favorites } }
    fun choose(row: ModelRow) {
        if (effective?.stringOrNull("provider_profile_id") != row.providerId ||
            effective.stringOrNull("provider_model_id") != row.id) select(row.providerId, row.id)
    }
    RoomModelSheet(close) {
        val searchBox = RoundedCornerShape(12.dp)
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.weight(1f).height(38.dp).background(c.surface, searchBox)
                .border(1.dp, c.line, searchBox).padding(horizontal = 10.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(7.dp)) {
                Icon(StudyIcons.Search, null, Modifier.size(16.dp), tint = c.muted)
                BasicTextField(filter, { filter = it }, Modifier.weight(1f), singleLine = true,
                    textStyle = TextStyle(color = c.ink, fontSize = 14.sp),
                    decorationBox = { field -> Box {
                        if (filter.isEmpty()) Text("搜索模型或提供方", fontSize = 14.sp, color = c.muted)
                        field()
                    } })
            }
            Box(Modifier.size(38.dp).clip(searchBox).border(1.dp, c.line, searchBox)
                .clickable(!busy, onClick = openProviders), contentAlignment = Alignment.Center) {
                Icon(StudyIcons.Settings, "模型提供方", Modifier.size(19.dp), tint = c.blue)
            }
        }
        LazyColumn(Modifier.fillMaxWidth().weight(1f), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 14.dp)) {
            if (catalog.failed && catalog.rows.isNullOrEmpty()) item {
                TextButton({ scope.launch { catalog.refresh() } }) { Text("读取失败，重试") }
            }
            if (pinned.isNotEmpty()) item {
                LazyRow(Modifier.padding(vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    item { Text("常用", fontSize = 11.sp, color = c.muted) }
                    items(pinned, key = { it.key }) { item ->
                        val active = effective?.stringOrNull("provider_profile_id") == item.providerId &&
                            effective.stringOrNull("provider_model_id") == item.id
                        Row(Modifier.clip(CircleShape).background(if (active) c.red.copy(.06f) else Color.Transparent)
                            .border(1.dp, if (active) c.red.copy(.25f) else c.line, CircleShape)
                            .clickable(!busy) { choose(item) }.padding(horizontal = 9.dp, vertical = 4.dp),
                            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                            StaticBrandIcon(item.upstream, Modifier.size(15.dp), displayName = item.name, providerName = item.providerName,
                                baseUrl = item.provider.stringOrNull("base_url"), apiProtocol = item.provider.stringOrNull("api_protocol"))
                            Text(item.name, fontSize = 12.sp, color = if (active) c.red else c.ink, maxLines = 1)
                        }
                    }
                }
            }
            for ((groupIndex, entry) in groups.entries.withIndex()) {
                val (providerId, group) = entry
                item(key = "provider:$providerId") {
                    val balance = catalog.balances[providerId]
                    Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 4.dp,
                        top = if (groupIndex == 0) 7.dp else 14.dp, bottom = 5.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(group.first().providerName, Modifier.weight(1f), fontSize = 12.5.sp, color = c.blue,
                            fontWeight = FontWeight.Bold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        if (balance != null) Text(balance, fontSize = 12.sp, color = c.red,
                            fontWeight = FontWeight.SemiBold, style = TextStyle(fontFeatureSettings = "tnum"))
                    }
                }
                items(group, key = { it.key }) { item ->
                    val active = effective?.stringOrNull("provider_profile_id") == item.providerId && effective.stringOrNull("provider_model_id") == item.id
                    val brush = Brush.horizontalGradient(listOf(c.red.copy(.08f), c.blue.copy(.06f), Color.Transparent))
                    Row(Modifier.fillMaxWidth().then(if (active) Modifier.background(brush).drawBehind {
                        drawRoundRect(c.red, topLeft = androidx.compose.ui.geometry.Offset(0f, 4.dp.toPx()),
                            size = androidx.compose.ui.geometry.Size(3.dp.toPx(), size.height - 8.dp.toPx()),
                            cornerRadius = androidx.compose.ui.geometry.CornerRadius(1.5.dp.toPx()))
                    } else Modifier).clickable(!busy) { choose(item) }.padding(horizontal = 9.dp,vertical = 7.dp),
                        verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Box(Modifier.size(32.dp),contentAlignment = Alignment.Center) {
                            StaticBrandIcon(item.upstream, Modifier.size(24.dp), displayName = item.name, providerName = item.providerName,
                                baseUrl = item.provider.stringOrNull("base_url"), apiProtocol = item.provider.stringOrNull("api_protocol"))
                        }
                        Column(Modifier.weight(1f),verticalArrangement = Arrangement.spacedBy(3.dp)) {
                            Text(item.name,maxLines = 1,overflow = TextOverflow.Ellipsis, color = if (active) c.red else c.ink,
                                fontWeight = if (active) FontWeight.Bold else FontWeight.Medium, fontSize = 14.5.sp)
                            ModelTags(item)
                        }
                        val pinnedItem = item.key in favorites
                        Box(Modifier.size(30.dp).clickable(!busy) {
                            val next = if (pinnedItem) favorites - item.key else favorites + item.key
                            control.writeNativePreference(favoritesKey,next.jsonArray().toString())
                            favorites = next
                        },contentAlignment = Alignment.Center) {
                            Icon(if (pinnedItem) StudyIcons.StarFilled else StudyIcons.Star,
                                if (pinnedItem) "取消常用" else "设为常用",Modifier.size(15.dp),tint = if (pinnedItem) c.red else c.muted)
                        }
                        if (active) Icon(StudyIcons.Check,"当前模型",Modifier.size(16.dp),tint = c.red)
                    }
                }
            }
        }
        val providerId = effective?.stringOrNull("provider_profile_id")
        val modelId = effective?.stringOrNull("provider_model_id")
        key(providerId, modelId) {
            ModelReasoningDock(effective, saving = busy, modelChanging = modelChanging, completedWrites = completedWrites) { choice, asDefault ->
                if (providerId != null && modelId != null) selectReasoning(providerId, modelId, choice, asDefault)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable private fun RoomModelSheet(close: () -> Unit, content: @Composable ColumnScope.() -> Unit) {
    val c = LocalNautilusColors.current
    ModalBottomSheet(onDismissRequest = close, dragHandle = null, containerColor = c.card,
        scrimColor = Color(0xFF0F1722).copy(alpha = .36f), shape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp),
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        BoxWithConstraints(Modifier.fillMaxWidth()) {
            Column(Modifier.fillMaxWidth().height(minOf(maxHeight * .78f, 720.dp))) {
                Spacer(Modifier.align(Alignment.CenterHorizontally).padding(top = 9.dp, bottom = 8.dp)
                    .size(36.dp, 4.dp).background(c.line, CircleShape))
                LocalToolError.current?.let { Text(it, Modifier.padding(horizontal = 16.dp), color = c.red) }
                content()
            }
        }
    }
}

@Composable private fun ModelTags(row: ModelRow) {
    val c = LocalNautilusColors.current
    val opts = row.options
    val caps = row.model.obj("capabilities")
    val type = opts?.stringOrNull("type") ?: providerModelType(row.upstream)
    val inputs = opts?.strings("inputs") ?: caps?.strings("input_modalities").orEmpty().ifEmpty { listOf("text") }
    val outputs = opts?.strings("outputs") ?: caps?.strings("output_modalities").orEmpty().ifEmpty { listOf(if (type == "image") "image" else "text") }
    val protocol = opts?.obj("route")?.stringOrNull("protocol") ?: row.provider.stringOrNull("api_protocol") ?: "openai_compatible"
    fun ability(name: String): Boolean {
        opts?.obj("ability_overrides")?.stringOrNull(name)?.let { return it == "true" }
        if (opts != null && opts.obj("ability_overrides") == null) return name in opts.strings("abilities")
        if (opts == null && name == "reasoning") caps?.stringOrNull("supports_reasoning")?.let { return it == "true" }
        return protocol in row.spec?.strings("protocols").orEmpty() && row.spec?.stringOrNull(name) == "true"
    }
    fun modality(key: String) = when (key) {
        "image" -> StudyIcons.Image
        "audio" -> StudyIcons.AudioLines
        "video" -> StudyIcons.Video
        "text" -> StudyIcons.Type
        else -> StudyIcons.FileText
    }
    @Composable fun chip(icon: ImageVector,label: String,color: Color) {
        Icon(icon,label,Modifier.size(11.5.dp),tint = color)
    }
    Row(horizontalArrangement = Arrangement.spacedBy(2.dp),verticalAlignment = Alignment.CenterVertically) {
        chip(when(type) { "image" -> StudyIcons.Image; "embedding" -> StudyIcons.Layers; else -> StudyIcons.MessageCircle },type,c.red)
        Spacer(Modifier.size(2.5.dp).background(c.muted, CircleShape))
        Icon(StudyIcons.ArrowDownToLine,"输入",Modifier.size(10.dp),tint = c.blue)
        inputs.forEach { chip(modality(it),it,c.blue) }
        Icon(StudyIcons.ArrowUpFromLine,"输出",Modifier.size(10.dp),tint = c.red)
        outputs.forEach { chip(modality(it),it,c.blue) }
        if (ability("tools") || ability("reasoning")) Spacer(Modifier.size(2.5.dp).background(c.muted, CircleShape))
        if (ability("tools")) chip(StudyIcons.Wrench,"工具",c.blue)
        if (ability("reasoning")) chip(StudyIcons.Brain,"思考",c.blue)
    }
}
