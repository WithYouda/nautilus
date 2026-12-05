package com.nautilus.compose.home

import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.*
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.*
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.*
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.*
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.nautilus.compose.data.GatewayRuntimeClient
import com.nautilus.compose.ports.*
import com.nautilus.compose.theme.NautilusTheme

/** The root shell owns the shared dock and keeps the home subtree through initial authentication. */
@Composable
fun HomeScreen(
    gateway: GatewayRuntimeClient,
    homePort: HostHomePort,
    isNight: Boolean,
    onToggleTheme: (anchor: Offset) -> Unit,
    onOpenSettings: () -> Unit,
    onOpenPlans: (planId: String?, actionId: String?) -> Unit,
    onOpenRoom: (conversationId: String?, title: String?, scope: String, targetId: String?, newConversation: Boolean) -> Unit,
    onOpenMentor: () -> Unit,
    modifier: Modifier = Modifier,
    ready: Boolean = true,
    runtimeFailed: Boolean = false,
) {
    val scope = rememberCoroutineScope()
    val model = remember(homePort) { HomeViewModel(gateway, homePort, scope) }
    LifecycleResumeEffect(model, gateway, ready) {
        model.connect(gateway, ready)
        onPauseOrDispose { }
    }
    val contentReady = runtimeFailed || (model.stats != null || model.recordError) &&
        (model.overview != null || model.overviewError)
    if (contentReady) LaunchedEffect(homePort) { homePort.firstContentReady() }
    NautilusTheme(isNight) {
        HomeBody(model,isNight,onToggleTheme,onOpenSettings,onOpenPlans,onOpenRoom,onOpenMentor,modifier)
    }
}

@Composable
private fun HomeBody(model: HomeViewModel, night: Boolean, toggleTheme: (Offset) -> Unit, settings: () -> Unit,
    plans: (String?,String?) -> Unit, room: (String?,String?,String,String?,Boolean) -> Unit, mentor: () -> Unit, modifier: Modifier) {
    val overview = model.overview
    val cards = listOf(
        ActionCardContent("今日学习","TODAY'S STUDY","安排",overview?.summary ?: if (model.overviewError) "安排暂不可读" else "正在读取安排…",
            overview?.task ?: overview?.let { "今天还没有安排" } ?: "正在读取安排…",overview?.summary),
        ActionCardContent("继续学习","CONTINUE","继续",overview?.resumeTitle ?: if (overview == null) "正在读取上次学习…" else "从一个问题开始",
            overview?.resumeTitle ?: "从一个问题开始",overview?.room?.preview,overview?.resolved == true),
        ActionCardContent(model.teacher,"MENTOR","聊聊",model.suggestion,model.suggestion)
    )
    val actions = listOf<() -> Unit>(
        { plans(overview?.planId,overview?.actionId) },
        { model.resume { link -> room(link?.id,link?.title,link?.scope ?: "independent",link?.targetId,link == null) } }, mentor)
    var panel by remember { mutableStateOf<Int?>(null) }
    var showing by remember { mutableStateOf(false) }
    var homeTop by remember { mutableFloatStateOf(0f) }
    val slots = remember { mutableStateMapOf<Int,Float>() }
    val density = LocalDensity.current
    val reduced = reducedMotion()
    val expansion by animateFloatAsState(if (showing) 1f else 0f,if (reduced) snap() else tween(300), label = "首页展开",
        finishedListener = { if (it == 0f && !showing) panel = null })
    fun expand(id: Int) { panel = id; showing = true }
    fun close() { showing = false; if (expansion == 0f) panel = null }
    BackHandler(panel != null) { close() }
    BoxWithConstraints(modifier.fillMaxSize().background(if (night) Color(0xFF0F1722) else Color.White)
        .drawBehind {
            val grid = if (night) Color(0x2162A6E0) else Color(0x84DCE4EC)
            val step = 28.dp.toPx()
            for (i in 0..(size.width/step).toInt()) drawLine(grid, Offset(i*step,0f),Offset(i*step,size.height),.6.dp.toPx())
            for (i in 0..(size.height/step).toInt()) drawLine(grid, Offset(0f,i*step),Offset(size.width,i*step),.6.dp.toPx())
            drawPath(polygon(size.width*.73f,0f,size.width,0f,size.width,170.dp.toPx(),size.width*.56f,170.dp.toPx()),
                if (night) Color(0x243A80C2) else Color(0xD9EEF2F6))
        }.statusBarsPadding().onGloballyPositioned { homeTop = it.positionInRoot().y }) {
        val pageWidth = maxWidth.coerceAtMost(600.dp)
        val slotHeight = ((maxHeight-330.dp)/3.4f).coerceIn(83.dp,120.dp)
        Column(Modifier.width(pageWidth).align(Alignment.TopCenter)) {
            Dn1TopBar(night,toggleTheme,settings)
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp)) {
                StudyRecordCharts(model,night,false,{ expand(-1) },Modifier
                    .onGloballyPositioned { slots[-1] = it.positionInRoot().y }
                    .graphicsLayer { alpha = if (panel == -1) 0f else 1f })
                cards.forEachIndexed { index, card ->
                    HoloActionCard(card,night,false,0f,{ expand(index) },actions[index],
                        Modifier.fillMaxWidth().height(slotHeight).onGloballyPositioned { slots[index] = it.positionInRoot().y }
                            .graphicsLayer { alpha = if (panel == index) 0f else 1f })
                }
                if (model.overviewError || model.resumeError)
                    Text(if (model.resumeError) "原对话暂不可读 · 重试" else "学习安排暂不可读 · 重试",
                        Modifier.clickable { if (model.resumeError) actions[1]() else model.refresh() }.padding(8.dp))
                Spacer(Modifier.height(80.dp))
            }
        }
        panel?.let { id ->
            Spacer(Modifier.fillMaxSize().background(Color.Black.copy(alpha = expansion * if (night) .52f else .22f))
                .clickable(onClickLabel = "收起", indication = null, interactionSource = null) { close() })
            val top = with(density) { ((slots[id] ?: homeTop)-homeTop).toDp() }
            val expandedHeight = slotHeight * (186f/110f)
            val goal = if (id == -1) top.coerceIn(0.dp,(maxHeight-350.dp).coerceAtLeast(0.dp))
                else (top-if (id==2) 88.dp else 24.dp).coerceIn(0.dp,(maxHeight-expandedHeight-12.dp).coerceAtLeast(0.dp))
            val overlay = Modifier.align(Alignment.TopCenter).offset(y = top+(goal-top)*expansion)
                .width(pageWidth).padding(horizontal = 16.dp)
            if (id == -1) StudyRecordCharts(model,night,showing,{ close() },overlay)
            else HoloActionCard(cards[id],night,true,expansion,{ close() },actions[id],
                overlay.height(slotHeight+(expandedHeight-slotHeight)*expansion))
        }
    }
}
