package com.nautilus.compose.room

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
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
import kotlinx.coroutines.CancellationException

internal val LocalAppControl = staticCompositionLocalOf<HostAppControlPort> { error("Missing preferences") }
private const val favoritesKey = "nautilus.room.model_favorites"

private data class ModelRow(val provider: JsonObject,val model: JsonObject,val options: JsonObject?,val spec: JsonObject?) {
    val providerId = provider["id"].asString
    val id = model["id"].asString
    val upstream = model["model_id"].asString
    val name = options?.stringOrNull("name") ?: model.stringOrNull("display_name") ?: upstream
    val providerName = provider["display_name"].asString
    val key = "$providerId:$id"
}

@Composable internal fun RoomModelPicker(api: StudyRoomTools,config: JsonObject?,busy: Boolean,close: () -> Unit,
    openProviders: () -> Unit,select: (String?,String?) -> Unit) {
    val control = LocalAppControl.current
    val c = LocalNautilusColors.current
    var favorites by remember(control) { mutableStateOf(runCatching {
        JsonParser.parseString(control.readNativePreference(favoritesKey) ?: "[]").asJsonArray.map { it.asString }.toSet()
    }.getOrDefault(emptySet())) }
    var rows by remember { mutableStateOf(emptyList<ModelRow>()) }
    var error by remember { mutableStateOf(false) }
    var attempt by remember { mutableIntStateOf(0) }
    var filter by remember { mutableStateOf("") }
    val effective = config?.obj("effective")
    LaunchedEffect(api,attempt) {
        try {
            val providers = api.providers().filter { it.stringOrNull("enabled") == "true" }
            val specs = api.gateway.exchange("ai","model-ability-specs").asJsonObject
            rows = providers.flatMap { p ->
                val options = api.gateway.exchange("ai","providers",p["id"].asString,"connection").asJsonObject.obj("model_options")
                p.rows("models").filter { it.stringOrNull("enabled") == "true" }.map { m ->
                    val id = m["model_id"].asString
                    ModelRow(p,m,options?.obj(id),specs.obj(id))
                }
            }
            error = false
        } catch (e: CancellationException) { throw e } catch (_: Exception) { error = true }
    }
    val filtered = rows.filter { listOf(it.providerName,it.name,it.upstream).any { s -> s.contains(filter,ignoreCase = true) } }
    fun choose(row: ModelRow) { select(row.providerId,row.id) }
    FloatingStudySheet(close) {
        Row(Modifier.fillMaxWidth(),verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Spacer(Modifier.size(4.5.dp,17.dp).rotate(16f).background(Color(0xFFEF442D)))
            Text("选择模型",Modifier.weight(1f),fontSize = 17.5.sp,fontWeight = FontWeight.Bold)
            Box(Modifier.size(36.dp).clip(RoundedCornerShape(10.dp)).border(1.dp,c.line,RoundedCornerShape(10.dp)).clickable(!busy,onClick = openProviders),
                contentAlignment = Alignment.Center) { Icon(StudyIcons.Settings,"模型提供方",Modifier.size(19.dp),tint = c.blue) }
        }
        val searchBox = RoundedCornerShape(10.dp)
        Row(Modifier.fillMaxWidth().height(38.dp).background(c.surface,searchBox).border(1.dp,c.line,searchBox).padding(horizontal = 10.dp),
            verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(7.dp)) {
            Icon(StudyIcons.Search,null,Modifier.size(16.dp),tint = c.muted)
            BasicTextField(filter,{ filter = it },Modifier.fillMaxWidth(),singleLine = true,textStyle = TextStyle(color = c.ink,fontSize = 14.sp),
                decorationBox = { field -> Box { if (filter.isEmpty()) Text("搜索模型或提供方",fontSize = 14.sp,color = c.muted); field() } })
        }
        if (error) TextButton({ attempt++ }) { Text("读取失败，重试") }
        val pinned = filtered.filter { it.key in favorites }
        if (pinned.isNotEmpty()) {
            Text("常用模型",fontSize = 12.sp,color = c.muted)
            for (pair in pinned.chunked(2)) Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                for (item in pair) Row(Modifier.weight(1f).clip(RoundedCornerShape(8.dp)).background(c.surface)
                    .clickable(!busy) { choose(item) }.padding(8.dp),verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    StaticBrandIcon(item.upstream,Modifier.size(18.dp)); Text(item.name,maxLines = 1,overflow = TextOverflow.Ellipsis,fontSize = 13.sp)
                }
                if (pair.size == 1) Spacer(Modifier.weight(1f))
            }
        }
        for (group in filtered.groupBy { it.providerId }.values) {
            Text(group.first().providerName,fontSize = 12.sp,color = c.muted)
            val shape = RoundedCornerShape(9.dp)
            Column(Modifier.fillMaxWidth().clip(shape).border(1.dp,c.line,shape)) {
                for (item in group) {
                    val active = effective?.stringOrNull("provider_profile_id") == item.providerId && effective.stringOrNull("provider_model_id") == item.id
                    val brush = Brush.horizontalGradient(listOf(c.red.copy(alpha = .08f),c.blue.copy(alpha = .06f)))
                    Row(Modifier.fillMaxWidth().then(if (active) Modifier.background(brush).drawBehind {
                        drawRect(c.red,size = androidx.compose.ui.geometry.Size(3.dp.toPx(),size.height))
                    } else Modifier).clickable(!busy) { if (active) close() else choose(item) }.padding(horizontal = 9.dp,vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        val slot = CutCornerShape(topStart = 5.dp,bottomEnd = 5.dp)
                        Box(Modifier.size(34.dp).background(c.surface,slot).border(1.dp,c.line,slot),contentAlignment = Alignment.Center) {
                            StaticBrandIcon(item.upstream,Modifier.size(21.dp))
                        }
                        Column(Modifier.weight(1f),verticalArrangement = Arrangement.spacedBy(3.dp)) {
                            Text(item.name,maxLines = 1,overflow = TextOverflow.Ellipsis,fontWeight = FontWeight.Bold,fontSize = 14.sp)
                            ModelTags(item)
                        }
                        if (active) Icon(StudyIcons.Check,"当前模型",Modifier.size(17.dp),tint = c.red)
                        val pinnedItem = item.key in favorites
                        Box(Modifier.size(30.dp).clickable(!busy) {
                            val next = if (pinnedItem) favorites - item.key else favorites + item.key
                            control.writeNativePreference(favoritesKey,next.jsonArray().toString())
                            favorites = next
                        },contentAlignment = Alignment.Center) {
                            Icon(if (pinnedItem) StudyIcons.StarFilled else StudyIcons.Star,
                                if (pinnedItem) "取消常用" else "设为常用",Modifier.size(15.dp),tint = if (pinnedItem) c.red else c.muted)
                        }
                    }
                }
                HorizontalDivider(thickness = 1.5.dp,color = c.blue.copy(alpha = .35f))
            }
        }
        Row(Modifier.fillMaxWidth(),horizontalArrangement = Arrangement.SpaceBetween) {
            if (config?.obj("override")?.obj("model") != null) TextButton({ select(null,null) },enabled = !busy) { Text("沿用上级设置") }
            TextButton(openProviders,enabled = !busy) { Text("对话配置") }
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
        Icon(icon,label,Modifier.background(color.copy(alpha = .09f),RoundedCornerShape(3.dp)).padding(2.dp).size(11.dp),tint = color)
    }
    Row(horizontalArrangement = Arrangement.spacedBy(2.dp),verticalAlignment = Alignment.CenterVertically) {
        chip(when(type) { "image" -> StudyIcons.Image; "embedding" -> StudyIcons.Layers; else -> StudyIcons.MessageCircle },type,c.red)
        Icon(StudyIcons.ArrowDownToLine,"输入",Modifier.size(10.dp),tint = c.blue)
        inputs.forEach { chip(modality(it),it,c.blue) }
        Icon(StudyIcons.ArrowUpFromLine,"输出",Modifier.size(10.dp),tint = c.red)
        outputs.forEach { chip(modality(it),it,c.blue) }
        if (ability("tools")) chip(StudyIcons.Wrench,"工具",c.blue)
        if (ability("reasoning")) chip(StudyIcons.Brain,"思考",c.blue)
    }
}
