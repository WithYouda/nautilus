package com.nautilus.compose.room

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.*
import androidx.compose.ui.geometry.*
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.draw.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.font.FontWeight
import kotlin.math.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.semantics.*
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.*
import com.google.gson.*
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun FloatingStudySheet(close: () -> Unit, fixedHeight: Boolean = false,
    halfScreen: Boolean = false, content: @Composable ColumnScope.() -> Unit) {
    val c = LocalNautilusColors.current
    ModalBottomSheet(onDismissRequest = close, dragHandle = null, containerColor = Color.Transparent,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        BoxWithConstraints(Modifier.fillMaxWidth()) {
            val panelHeight = when {
                halfScreen -> Modifier.heightIn(min = maxHeight * .42f, max = maxHeight * .62f)
                fixedHeight -> Modifier.height(minOf(maxHeight * .75f, 720.dp))
                else -> Modifier
            }
            Column(Modifier.fillMaxWidth().padding(start = 8.dp, end = 8.dp, bottom = 8.dp).then(panelHeight)
                .clip(RoundedCornerShape(22.dp, 22.dp, 32.dp, 32.dp)).background(c.card)
                .padding(horizontal = 15.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Spacer(Modifier.align(Alignment.CenterHorizontally).size(34.dp, 4.dp).background(c.line, CircleShape))
                Column(if (fixedHeight) Modifier.fillMaxSize() else Modifier.fillMaxWidth().verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    LocalToolError.current?.let { Text(it, color = c.red) }
                    content()
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun ReasoningSheet(config: JsonObject?,busy: Boolean,close: () -> Unit,select: (JsonObject,Boolean) -> Unit) {
    val c = LocalNautilusColors.current
    val cap = config?.obj("reasoning_capability")
    val choices = remember(cap) { buildList {
        if (cap?.stringOrNull("state") == "available") {
            if (cap.stringOrNull("supports_off") == "true") add(fields("mode" to "off"))
            add(fields("mode" to "default"))
            if (cap.strings("efforts").isEmpty() && cap.stringOrNull("supports_on") == "true") add(fields("mode" to "on"))
            for (effort in cap.strings("efforts")) add(fields("mode" to "effort","effort" to effort))
        }
    } }
    var index by remember(config?.stringOrNull("provider_model_id"), choices) { mutableFloatStateOf(choices.indexOf(config?.obj("reasoning")).takeIf { it >= 0 }?.toFloat()
        ?: choices.indexOfFirst { it.stringOrNull("mode") == "default" }.coerceAtLeast(0).toFloat()) }
    var asDefault by remember { mutableStateOf(false) }
    val enabled = !busy && config?.stringOrNull("provider_model_id") != null
    FloatingStudySheet(close) {
        if (choices.isNotEmpty()) {
            val nearest = choices[index.roundToInt()]
            val lower = index.toInt()
            val fraction = index - lower
            val progress = (reasoningLevel(choices[lower])*(1-fraction) + reasoningLevel(choices[ceil(index).toInt()])*fraction)/6f
            fun label(item: JsonObject) = if (item.stringOrNull("mode") == "default") "自动" else reasoningLabel(item)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("思考强度", fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = c.ink)
                    Text(label(nearest),fontSize = 31.sp,fontWeight = FontWeight.Bold,color = c.ink)
                }
                ReasoningRoute(progress)
            }
            if (choices.size > 1) Slider(index,{ index = it },enabled = enabled,valueRange = 0f..choices.lastIndex.toFloat(),
                onValueChangeFinished = { index = index.roundToInt().toFloat(); select(choices[index.toInt()],asDefault) },
                thumb = { Spacer(Modifier.size(22.dp).background(Color.White,CircleShape).border(2.dp,routeColor(progress),CircleShape)) },
                track = { Box(Modifier.fillMaxWidth().height(5.dp).background(c.line,CircleShape)) {
                    Spacer(Modifier.fillMaxWidth(index/choices.lastIndex).fillMaxHeight().background(routeColor(progress),CircleShape))
                } })
            Row(Modifier.fillMaxWidth(),horizontalArrangement = Arrangement.SpaceBetween) {
                choices.forEachIndexed { i,item ->
                    Text(label(item),Modifier.clickable(enabled) { index = i.toFloat(); select(item,asDefault) }.padding(vertical = 5.dp),
                        fontSize = 12.sp,color = if (item == nearest) c.red else c.muted)
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("设为此模型默认值",Modifier.weight(1f),fontSize = 13.sp)
                Switch(asDefault,{ asDefault = it },enabled = enabled)
            }
        } else Text("当前模型没有可调思考强度。",color = c.muted)
        cap?.obj("budget")?.let { budget ->
            var amount by remember { mutableStateOf(config.obj("reasoning")?.stringOrNull("budget_tokens") ?: budget["min"].asString) }
            OutlinedTextField(amount,{ amount = it },label = { Text("自定义预算（Token）") },singleLine = true)
            val n = amount.toIntOrNull(); val max = budget.stringOrNull("max")?.toIntOrNull() ?: Int.MAX_VALUE
            TextButton({ select(fields("mode" to "budget").apply { addProperty("budget_tokens",n) },asDefault) },
                enabled = enabled && n != null && n in budget["min"].asInt..max) { Text("应用预算") }
        }
    }
}

@Composable internal fun PickerRow(label: String,selected: Boolean,enabled: Boolean = true,click: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(enabled,onClick = click).padding(vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text(label,Modifier.weight(1f),color = if (enabled) LocalNautilusColors.current.ink else LocalNautilusColors.current.muted)
        if (selected) Icon(StudyIcons.Check,"已选",Modifier.size(18.dp))
    }
}
internal fun searchLabel(mode: String?) = when (mode) { "native" -> "模型内置"; "external" -> "外部搜索"; else -> "关闭" }

private class SearchColors(night: Boolean) {
    val blue = if (night) Color(0xFF8FC6EB) else Color(0xFF397CB7)
    val blend = if (night) Color(0xFFD290A0) else Color(0xFF7A617D)
    val mark = if (night) blue else Color(0xFF638EB8)
    val track = if (night) Color(0xFF121C2A) else Color(0xFFF3F6FA)
    val trackBorder = if (night) Color.White.copy(alpha = .09f) else Color(0xFFEDF1F7)
    val cardBorder = if (night) Color.White.copy(alpha = .11f) else Color(0xFFE1E9F3)
    val selectedBorder = if (night) blue.copy(alpha = .36f) else Color(0xFFD7CDDD)
    val heroBorder = if (night) blue.copy(alpha = .22f) else Color(0xFFDCE3F1)
    val selected = searchGradient(110, .85f,
        if (night) Color(0xFFD73520).copy(alpha = .14f) else Color(0xFFFFF8F5),
        if (night) Color(0xFF66A3D2).copy(alpha = .16f) else Color(0xFFF6F7FD))
    val hero = searchGradient(108, 1f,
        if (night) Color(0xFF285675).copy(alpha = .28f) else Color(0xFFEEF4FF),
        if (night) Color(0xFF72486C).copy(alpha = .24f) else Color(0xFFF0EDFA))
}

private fun searchGradient(degrees: Int, endStop: Float, from: Color, to: Color): Brush =
    object : ShaderBrush() {
        override fun createShader(size: Size): Shader {
            val angle = Math.toRadians(degrees.toDouble())
            val direction = Offset(sin(angle).toFloat(), -cos(angle).toFloat())
            val span = abs(direction.x) * size.width + abs(direction.y) * size.height
            val start = size.center - direction * (span / 2f)
            return LinearGradientShader(start, start + direction * (span * endStop), listOf(from, to))
        }
    }

private val searchModes = listOf("off" to "关闭", "native" to "模型内置", "external" to "外部服务")

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun SearchModeSheet(
    api: StudyRoomTools, chosen: JsonObject?, effective: JsonObject?, busy: Boolean, overridden: Boolean,
    close: () -> Unit, openSettings: () -> Unit, reset: () -> Unit, select: (JsonObject) -> Unit,
) {
    val c = LocalNautilusColors.current
    val colors = remember(c) { SearchColors(c.card.luminance() < .5f) }
    var settings by remember(api) { mutableStateOf<JsonObject?>(null) }
    var catalog by remember(api) { mutableStateOf(emptyList<JsonObject>()) }
    val providerId = effective?.stringOrNull("provider_profile_id")
    var provider by remember(api, providerId) { mutableStateOf<JsonObject?>(null) }
    var providerLoaded by remember(api, providerId) { mutableStateOf(false) }
    var error by remember { mutableStateOf(false) }
    var version by remember { mutableIntStateOf(0) }
    LaunchedEffect(api, providerId, version) {
        try {
            coroutineScope {
                val config = async { api.gateway.exchange("search", "settings").asJsonObject }
                val definitions = async { api.gateway.exchange("search", "catalog").asJsonArray.map { it.asJsonObject } }
                val profiles = async { api.providers() }
                settings = config.await()
                catalog = definitions.await()
                provider = profiles.await().firstOrNull { it.stringOrNull("id") == providerId }
                providerLoaded = true
            }
            error = false
        } catch (e: CancellationException) { throw e } catch (_: Exception) { error = true }
    }

    val protocol = effective?.stringOrNull("provider_kind")
    val modelId = effective?.stringOrNull("model_id")
    val native = if (provider?.stringOrNull("base_url")?.let { runCatching { java.net.URI(it).host }.getOrNull() } == "api.deepseek.com")
        modelId == "deepseek-flash" || (protocol == "openai_responses" && modelId == "deepseek-v4-pro")
        else protocol in setOf("google","anthropic","openai_responses")

    val savedMode = chosen?.stringOrNull("mode") ?: "off"
    // A conversation override needs a real service ID. Let the user browse when no default exists.
    var browsingServices by remember(chosen) { mutableStateOf(false) }
    val mode = if (browsingServices) "external" else savedMode
    val services = settings?.rows("services").orEmpty()
    val defaultId = settings?.stringOrNull("selected_service_id")
    val selectedId = chosen?.stringOrNull("service_id") ?: defaultId
    val service = services.firstOrNull { it.stringOrNull("id") == selectedId }
    val definition = catalog.firstOrNull { it.stringOrNull("kind") == service?.stringOrNull("kind") }
    val properties = definition?.obj("search_parameters")?.obj("properties")?.entrySet().orEmpty()
        .filter { it.key !in setOf("query", "url", "urls") && it.value.isJsonObject }
    var lastExternal by remember { mutableStateOf<JsonObject?>(null) }
    var expanded by remember(mode, selectedId) { mutableStateOf(false) }
    val savedParameters = chosen?.obj("parameters") ?: JsonObject()
    var parameters by remember(chosen, selectedId, overridden) { mutableStateOf(savedParameters) }
    var dirty by remember(chosen, selectedId, overridden) { mutableStateOf(false) }
    val saveError = LocalToolError.current
    var openSettingsAfterSave by remember { mutableStateOf(false) }
    LaunchedEffect(busy, saveError) {
        if (!busy && saveError != null && parameters != savedParameters) dirty = true
    }
    LaunchedEffect(openSettingsAfterSave, busy, chosen, saveError) {
        if (openSettingsAfterSave && !busy) {
            if (saveError != null) openSettingsAfterSave = false
            else if (parameters == savedParameters) {
                openSettingsAfterSave = false
                openSettings()
            }
        }
    }
    fun external(id: String) = fields("mode" to "external", "service_id" to id).apply {
        if (parameters.size() > 0) add("parameters", parameters)
    }
    fun flush() {
        if (dirty && mode == "external" && selectedId != null && !busy) {
            dirty = false
            select(external(selectedId))
        }
    }
    val dismiss = { flush(); close() }
    val shape = RoundedCornerShape(22.dp, 22.dp, 28.dp, 28.dp)
    ModalBottomSheet(onDismissRequest = dismiss, dragHandle = null, containerColor = Color.Transparent,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(start = 8.dp, end = 8.dp, bottom = 8.dp)
            .shadow(8.dp, shape).background(c.card, shape).border(1.dp, c.line, shape)
            .clip(shape).semantics { paneTitle = "联网搜索选择" }) {
            Spacer(Modifier.align(Alignment.CenterHorizontally).padding(top = 9.dp, bottom = 6.dp)
                .size(34.dp, 4.dp).background(c.line, CircleShape))
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState())
                .padding(start = 14.dp, end = 14.dp, bottom = 22.dp)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    SearchIconButton(StudyIcons.ArrowLeft, "返回", colors.blue, click = dismiss)
                    Text("联网搜索", Modifier.weight(1f), fontSize = 19.sp, lineHeight = 26.sp,
                        letterSpacing = (-.3).sp, fontWeight = FontWeight.SemiBold, color = c.ink)
                    SearchIconButton(StudyIcons.RotateCcw, "恢复默认联网方式", colors.blue, !busy && overridden, 19.dp) {
                        dirty = false
                        browsingServices = false
                        lastExternal = null
                        reset()
                    }
                    SearchIconButton(StudyIcons.Settings, "搜索设置", colors.blend, !busy) {
                        if (dirty) {
                            openSettingsAfterSave = true
                            flush()
                        } else openSettings()
                    }
                }
                Column(Modifier.fillMaxWidth().padding(start = 6.dp, end = 6.dp, top = 10.dp)) {
                    saveError?.let { Text(it, color = c.red, fontSize = 13.sp) }
                    if (error) TextButton({ version++ }) { Text("读取失败，重试") }
                    if (mode == "native" && providerLoaded && !native)
                        Text("当前模型不支持内置搜索，请选择其他联网方式或关闭。", color = c.red, fontSize = 13.sp)
                    Row(Modifier.fillMaxWidth().background(colors.track, RoundedCornerShape(17.dp))
                        .border(1.dp, colors.trackBorder, RoundedCornerShape(17.dp)).padding(5.dp).selectableGroup(),
                        horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        searchModes.forEach { (option, label) ->
                            val active = mode == option
                            val enabled = !busy && (option != "native" || (providerLoaded && native))
                            val pill = RoundedCornerShape(12.dp)
                            Box(Modifier.weight(1f).heightIn(min = 44.dp).clip(pill)
                                .then(if (active) Modifier.background(colors.selected).border(1.dp, colors.selectedBorder, pill) else Modifier)
                                .selectable(active, enabled, Role.Tab) {
                                    if (mode == "external" && selectedId != null) lastExternal = external(selectedId)
                                    browsingServices = false
                                    if (option == "external") {
                                        val restored = lastExternal?.takeIf { prior ->
                                            services.any { it.stringOrNull("id") == prior.stringOrNull("service_id") }
                                        }
                                        when {
                                            restored != null -> select(restored)
                                            defaultId != null -> select(fields("mode" to option, "service_id" to defaultId))
                                            else -> browsingServices = true
                                        }
                                    } else select(fields("mode" to option))
                                }, contentAlignment = Alignment.Center) {
                                Text(label, fontSize = 13.5.sp, fontWeight = if (active) FontWeight.Bold else FontWeight.Medium,
                                    color = c.ink.copy(alpha = if (enabled) 1f else .35f))
                            }
                        }
                    }
                    Spacer(Modifier.height(12.dp))
                    val heroShape = RoundedCornerShape(12.dp)
                    Row(Modifier.fillMaxWidth().heightIn(min = 100.dp).background(colors.hero, heroShape)
                        .border(1.dp, colors.heroBorder, heroShape).padding(horizontal = 18.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                        Text(if (mode == "off") "关闭联网" else if (mode == "native") "模型内置" else "外部服务",
                            Modifier.weight(1f), fontSize = 23.sp, lineHeight = 31.sp, letterSpacing = (-.6).sp,
                            fontWeight = FontWeight.Bold, color = c.ink)
                        if (mode == "native") StaticBrandIcon(modelId, Modifier.padding(horizontal = 14.dp).size(58.dp))
                        else SearchModeArt(mode)
                    }
                    Spacer(Modifier.height(16.dp))
                    if (mode == "external") {
                        Text("搜索服务", color = c.ink, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                        Spacer(Modifier.height(11.dp))
                        if (settings != null && chosen?.stringOrNull("service_id") != null && service == null)
                            Text("所选服务已不存在，请重新选择。", color = c.red, fontSize = 13.sp)
                        if (settings != null && services.isEmpty())
                            Text("还没有配置搜索服务。请打开搜索设置添加。", color = c.muted, fontSize = 13.sp)
                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            services.chunked(3).forEach { row ->
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                    row.forEach { item ->
                                        val id = item["id"].asString
                                        val kind = item.stringOrNull("kind").orEmpty()
                                        val fallback = catalog.find { it.stringOrNull("kind") == kind }?.stringOrNull("label") ?: kind
                                        SearchServiceCard(item["name"].asString, kind, fallback, id == selectedId, !busy,
                                            colors, Modifier.weight(1f)) {
                                            val choice = if (id == selectedId) external(id) else fields("mode" to "external", "service_id" to id)
                                            lastExternal = choice
                                            select(choice)
                                        }
                                    }
                                    repeat(3 - row.size) { Spacer(Modifier.weight(1f)) }
                                }
                            }
                        }
                        if (properties.isNotEmpty()) {
                            Spacer(Modifier.height(16.dp))
                            HorizontalDivider(color = c.line.copy(alpha = c.line.alpha * .75f))
                            Row(Modifier.fillMaxWidth().clickable(role = Role.Button) {
                                if (expanded) flush()
                                expanded = !expanded
                            }.padding(horizontal = 2.dp, vertical = 14.dp), verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                Icon(StudyIcons.Settings2, null, Modifier.size(18.dp), tint = colors.blend)
                                Text("高级参数", Modifier.weight(1f), fontSize = 13.5.sp, color = c.ink, fontWeight = FontWeight.SemiBold)
                                val rotation = animateFloatAsState(if (expanded) 180f else 0f, tween(200), label = "高级参数")
                                Icon(StudyIcons.ChevronDown, if (expanded) "收起" else "展开",
                                    Modifier.size(16.dp).graphicsLayer { rotationZ = rotation.value }, tint = c.muted)
                            }
                            if (expanded) Column(Modifier.padding(start = 2.dp, end = 2.dp, bottom = 10.dp),
                                verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                for ((name, rule) in properties) key(selectedId, overridden, name) {
                                    SearchParameterField(name, rule.asJsonObject, parameters[name], savedParameters[name], !busy, ::flush) { next, commit ->
                                        parameters = parameters.deepCopy().apply { if (next == null) remove(name) else add(name, next) }
                                        dirty = parameters != savedParameters
                                        if (commit) flush()
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable private fun SearchIconButton(icon: ImageVector, label: String, tint: Color,
    enabled: Boolean = true, size: Dp = 20.dp, click: () -> Unit) {
    Box(Modifier.size(38.dp).clip(RoundedCornerShape(12.dp)).clickable(enabled = enabled, role = Role.Button, onClick = click),
        contentAlignment = Alignment.Center) {
        Icon(icon, label, Modifier.size(size), tint = tint.copy(alpha = if (enabled) 1f else .35f))
    }
}

@Composable private fun SearchServiceCard(name: String, kind: String, fallback: String, active: Boolean,
    enabled: Boolean, colors: SearchColors, modifier: Modifier, click: () -> Unit) {
    val c = LocalNautilusColors.current
    val shape = RoundedCornerShape(13.dp)
    Box(modifier.heightIn(min = 55.dp).clip(shape)
        .then(if (active) Modifier.background(colors.selected) else Modifier.background(c.card))
        .border(1.dp, if (active) colors.selectedBorder else colors.cardBorder, shape)
        .selectable(active, enabled, Role.RadioButton, onClick = click), contentAlignment = Alignment.Center) {
        Row(Modifier.padding(horizontal = 6.dp, vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(7.dp),
            verticalAlignment = Alignment.CenterVertically) {
            when (kind) {
                "bing", "custom_js" -> Icon(if (kind == "bing") StudyIcons.Globe2 else StudyIcons.Code2,
                    null, Modifier.size(19.dp), tint = colors.mark)
                else -> Text(when (kind) { "tavily" -> "t"; "exa" -> "e"; else -> fallback.take(1) },
                    Modifier.clearAndSetSemantics {}, color = colors.mark, fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.SemiBold, fontSize = 20.sp)
            }
            Text(name, fontSize = 13.sp, color = c.ink, fontWeight = FontWeight.Medium, maxLines = 1,
                overflow = TextOverflow.Ellipsis)
        }
        if (active) Icon(StudyIcons.Check, null, Modifier.align(Alignment.TopEnd).padding(5.dp).size(12.dp), tint = colors.blue)
    }
}

/** The paths and paint order are shared with the web's 80 × 72 SearchModeArt viewBox. */
@Composable private fun SearchModeArt(mode: String) {
    val plug = remember { PathParser().parsePathString("M21 26h13v20H21q-5 0-5-6v-8q0-6 5-6Z").toPath() }
    val socket = remember { PathParser().parsePathString("M55 24h8q5 0 5 6v12q0 6-5 6h-8Z").toPath() }
    val arrow = remember { PathParser().parsePathString("m48 38 19-19m-13 0h13v13").toPath() }
    Canvas(Modifier.size(92.dp, 80.dp)) {
        val factor = minOf(size.width / 80f, size.height / 72f)
        withTransform({
            translate((size.width - 80f * factor) / 2, (size.height - 72f * factor) / 2)
            scale(factor, factor, Offset.Zero)
        }) {
            if (mode == "off") {
                val ink = Color(0xFF3B526F)
                val outline = Stroke(2.4f, cap = StrokeCap.Round, join = StrokeJoin.Round)
                rotate(-34f, Offset(41f, 35f)) {
                    drawLine(ink, Offset(8f,36f), Offset(20f,36f), 3f, StrokeCap.Round)
                    drawPath(plug, Color(0xFFD9E4F2))
                    drawPath(plug, ink, style = outline)
                    drawLine(ink, Offset(34f,30f), Offset(42f,30f), 3.3f, StrokeCap.Round)
                    drawLine(ink, Offset(34f,40f), Offset(42f,40f), 3.3f, StrokeCap.Round)
                    drawPath(socket, Color(0xFFEFE2E9))
                    drawPath(socket, ink, style = outline)
                    drawLine(ink, Offset(68f,36f), Offset(75f,36f), 3f, StrokeCap.Round)
                }
                drawLine(Color(0xFFBE5368), Offset(46f,17f), Offset(47f,11f), 2.6f, StrokeCap.Round)
                drawLine(Color(0xFFBE5368), Offset(56f,22f), Offset(61f,19f), 2.6f, StrokeCap.Round)
            } else {
                val corners = CornerRadius(4f)
                val back = Offset(12f,25f)
                val front = Offset(19f,17f)
                drawRoundRect(Color(0xFFCCD8EF), back, Size(41f,30f), corners)
                drawRoundRect(Color(0xFF506A98), back, Size(41f,30f), corners, style = Stroke(2.3f))
                drawRoundRect(Color(0xFFF8FAFF), front, Size(43f,30f), corners)
                drawRoundRect(Color(0xFF455E8E), front, Size(43f,30f), corners, style = Stroke(2.3f))
                drawLine(Color(0xFF778CB5), Offset(20f,25f), Offset(60f,25f), 1.9f)
                drawCircle(Color(0xFFA3637E), 1.3f, Offset(25f,21f))
                drawCircle(Color(0xFF8999B8), 1.3f, Offset(30f,21f))
                drawLine(Color(0xFF8496B7), Offset(32f,38f), Offset(41f,38f), 2f, StrokeCap.Round)
                drawPath(arrow, Color(0xFFF5F7FD), style = Stroke(7.5f, cap = StrokeCap.Round, join = StrokeJoin.Round))
                drawPath(arrow, Color(0xFFB04E6B), style = Stroke(3.3f, cap = StrokeCap.Round, join = StrokeJoin.Round))
            }
        }
    }
}

private fun searchParameterType(rule: JsonObject) =
    rule.stringOrNull("type") ?: rule.strings("type").firstOrNull { it != "null" }

/** Blank input clears the override. Invalid input stays in the field until corrected. */
internal fun parseSearchParameter(rule: JsonObject, input: String): JsonElement? {
    if (input.isBlank()) return JsonNull.INSTANCE
    return when (searchParameterType(rule)) {
        "integer", "number" -> {
            val number: Number = if (searchParameterType(rule) == "integer") input.toLongOrNull() ?: return null
                else input.toDoubleOrNull()?.takeIf { it.isFinite() } ?: return null
            val value = number.toDouble()
            if (value < (rule["minimum"]?.asDouble ?: Double.NEGATIVE_INFINITY) ||
                value > (rule["maximum"]?.asDouble ?: Double.POSITIVE_INFINITY)) null else JsonPrimitive(number)
        }
        "array" -> {
            val entries = input.split('\n', ',').map(String::trim).filter(String::isNotEmpty)
            val allowed = rule.obj("items")?.strings("enum").orEmpty()
            if (allowed.isNotEmpty() && entries.any { it !in allowed }) null else entries.jsonArray()
        }
        else -> JsonPrimitive(input)
    }
}

@Composable private fun SearchParameterField(
    name: String, rule: JsonObject, value: JsonElement?, savedValue: JsonElement?, enabled: Boolean,
    finish: () -> Unit, change: (JsonElement?, Boolean) -> Unit,
) {
    val c = LocalNautilusColors.current
    val label = rule.stringOrNull("title") ?: name
    val type = searchParameterType(rule)
    val raw = value ?: rule["default"]
    val options = rule["enum"]?.takeIf { it.isJsonArray }?.asJsonArray?.toList()
        ?: if (type == "boolean") listOf(JsonPrimitive(true), JsonPrimitive(false)) else null
    val shape = RoundedCornerShape(10.dp)
    var invalid by remember { mutableStateOf(false) }
    val input = Modifier.fillMaxWidth().heightIn(min = 38.dp).clip(shape).background(c.surface)
        .border(1.dp, if (invalid) c.red else c.line, shape)
    Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
        Text(label, fontSize = 12.sp, color = c.muted, fontWeight = FontWeight.Medium)
        if (options != null) {
            fun optionLabel(option: JsonElement?) = when {
                option == null || option.isJsonNull -> "使用默认值"
                type == "boolean" -> if (option.asBoolean) "是" else "否"
                else -> option.asString
            }
            var open by remember { mutableStateOf(false) }
            var width by remember { mutableIntStateOf(0) }
            Box {
                Row(input.onSizeChanged { width = it.width }.clickable(enabled, role = Role.DropdownList) { open = true }
                    .padding(horizontal = 10.dp, vertical = 7.dp).semantics { contentDescription = label },
                    verticalAlignment = Alignment.CenterVertically) {
                    Text(optionLabel(raw), Modifier.weight(1f), fontSize = 12.5.sp, color = c.ink)
                    Icon(StudyIcons.ChevronDown, null, Modifier.size(15.dp), tint = c.muted)
                }
                DropdownMenu(open, { open = false }, modifier = Modifier.width(with(LocalDensity.current) { width.toDp() }),
                    containerColor = c.card, shape = shape) {
                    for (option in listOf(null) + options) DropdownMenuItem(
                        text = { Text(optionLabel(option), fontSize = 13.sp, color = c.ink) },
                        trailingIcon = { if (option == value) Icon(StudyIcons.Check, null, Modifier.size(15.dp), tint = c.blue) },
                        onClick = { open = false; change(option, true) })
                }
            }
        } else {
            val display = when {
                raw == null || raw.isJsonNull -> ""
                raw.isJsonArray -> raw.asJsonArray.joinToString("\n") { it.asString }
                else -> raw.asString
            }
            var text by remember { mutableStateOf(display) }
            var focused by remember { mutableStateOf(false) }
            LaunchedEffect(display, focused) { if (!focused && !invalid) text = display }
            val focusManager = LocalFocusManager.current
            val numeric = type == "integer" || type == "number"
            Box(input.padding(horizontal = 10.dp, vertical = 7.dp), contentAlignment = Alignment.CenterStart) {
                if (type == "array" && text.isEmpty()) Text("每行一个值", fontSize = 12.5.sp, color = c.muted)
                BasicTextField(text, { next ->
                    text = next
                    val parsed = parseSearchParameter(rule, next)
                    invalid = parsed == null
                    change(if (parsed == null) savedValue else parsed.takeUnless { it.isJsonNull }, false)
                }, Modifier.fillMaxWidth().onFocusChanged {
                    val leaving = focused && !it.isFocused
                    focused = it.isFocused
                    if (leaving && !invalid) finish()
                }.semantics { contentDescription = label }, enabled = enabled,
                    singleLine = type != "array", minLines = if (type == "array") 3 else 1,
                    textStyle = TextStyle(color = c.ink, fontSize = 12.5.sp),
                    cursorBrush = SolidColor(c.blue),
                    keyboardOptions = KeyboardOptions(keyboardType = if (numeric) KeyboardType.Number else KeyboardType.Text,
                        imeAction = if (type == "array") ImeAction.Default else ImeAction.Done),
                    keyboardActions = KeyboardActions(onDone = { if (!invalid) focusManager.clearFocus() }))
            }
        }
        rule.stringOrNull("description")?.takeIf(String::isNotBlank)?.let {
            Text(it, color = if (invalid) c.red else c.muted, fontSize = 11.sp, lineHeight = 15.sp)
        }
    }
}

internal fun latestUploadedVersions(versions: List<JsonObject>): List<JsonObject> {
    val uploaded = versions.filter { version ->
        if (version.obj("original") == null) return@filter false
        val origin = version.obj("attachment")?.stringOrNull("origin")
        if (origin == "uploaded" || origin == "ocr") return@filter true
        val provenance = version.obj("provenance") ?: version.stringOrNull("provenance_json")?.let {
            runCatching { JsonParser.parseString(it).asJsonObject }.getOrNull()
        }
        provenance?.stringOrNull("kind") == "user_text"
    }
    return uploaded.groupBy { it.stringOrNull("material_id") ?: it["id"].asString }.values
        .map { group -> group.maxBy { it.stringOrNull("version")?.toIntOrNull() ?: 0 } }
        .sortedByDescending { it.stringOrNull("created_at") }
}

private fun materialKind(version: JsonObject): String {
    val metadata = version.obj("attachment")?.stringOrNull("kind")
    if (metadata != null) return metadata
    val media = version.obj("original")?.stringOrNull("media_type")
    return when {
        media?.startsWith("image/") == true -> "image"
        media == "application/pdf" -> "pdf"
        else -> "text"
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable internal fun ConversationMaterialsSheet(
    title: String,conversationId: String?,versions: List<JsonObject>?,selected: List<String>,busy: Boolean,
    close: () -> Unit,toggle: (JsonObject,Boolean) -> Unit,
) {
    val c = LocalNautilusColors.current
    val showFilters = versions.orEmpty().size > 1
    var filter by remember(conversationId,title,showFilters) { mutableStateOf("全部") }
    val filtered = remember(versions,filter) {
        versions.orEmpty().filter { filter == "全部" || (filter == "图片") == (materialKind(it) == "image") }
    }
    ModalBottomSheet(onDismissRequest = close,containerColor = c.card,contentColor = c.ink,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().padding(start = 18.dp,end = 18.dp,bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title,fontWeight = FontWeight.Bold,fontSize = 19.sp,color = c.ink)
            LocalToolError.current?.let { Text(it,color = c.red) }
            if (showFilters) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (label in listOf("全部","图片","文件")) {
                    val active = label == filter
                    Text(label,Modifier.clip(CircleShape).background(if (active) c.blue else c.surface)
                        .selectable(active,role = Role.Tab) { filter = label }.padding(horizontal = 12.dp,vertical = 5.dp),
                        color = if (active) Color.White else c.ink,fontSize = 13.sp)
                }
            }
            if (filtered.isEmpty() && LocalToolError.current == null) {
                Text(when {
                    versions == null -> "正在读取…"
                    versions.isNotEmpty() -> "没有匹配的资料"
                    title == "已上传附件" -> "还没有已上传的附件"
                    else -> "暂无资料"
                },color = c.muted)
            }
            LazyColumn(Modifier.fillMaxWidth().weight(1f,fill = false)) {
                items(filtered,key = { it["id"].asString }) { item ->
                    val id = item["id"].asString
                    val name = item.stringOrNull("title") ?: item.obj("original")?.stringOrNull("filename") ?: "资料"
                    val kind = materialKind(item)
                    val checked = id in selected
                    Row(Modifier.fillMaxWidth().toggleable(checked,enabled = !busy,role = Role.Checkbox) { toggle(item,it) }
                        .heightIn(min = 64.dp).padding(vertical = 6.dp),verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        val thumb = Modifier.size(52.dp).clip(RoundedCornerShape(8.dp))
                        if (conversationId != null && (kind == "image" || kind == "pdf")) {
                            ZoomableImage(materialPreviewUrl(conversationId,id),name,thumb,crop = true,pagePreview = kind == "pdf", materialThumbnail = true)
                        } else Box(thumb.background(c.surface),contentAlignment = Alignment.Center) {
                            Icon(StudyIcons.FileText,null,Modifier.size(20.dp),tint = c.blue)
                        }
                        Column(Modifier.weight(1f)) {
                            Text(name,color = c.ink,fontSize = 15.sp,maxLines = 2,overflow = TextOverflow.Ellipsis)
                            Text(when (kind) { "image" -> "图片"; "pdf" -> "PDF"; else -> "文档" },
                                color = c.muted,fontSize = 12.sp)
                        }
                        Box(Modifier.size(22.dp).then(if (checked) Modifier.background(c.blue,CircleShape)
                            else Modifier.border(1.5.dp,c.line,CircleShape)),contentAlignment = Alignment.Center) {
                            if (checked) Icon(StudyIcons.Check,null,Modifier.size(14.dp),tint = Color.White)
                        }
                    }
                }
            }
        }
    }
}
