package com.nautilus.compose.room

import android.os.SystemClock
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.text.font.FontWeight
import com.nautilus.compose.home.reducedMotion
import dev.chrisbanes.haze.HazeState
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.foundation.gestures.snapping.rememberSnapFlingBehavior
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.*
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.*
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.*
import androidx.compose.ui.window.*
import com.google.gson.JsonObject
import com.nautilus.compose.data.*
import com.nautilus.compose.theme.LocalNautilusColors
import kotlinx.coroutines.*
import java.util.*
import kotlin.math.ceil

internal data class ClockChange(
    val operation: String,
    val revision: Long,
    val durationSeconds: Int? = null,
    val requestKey: String = UUID.randomUUID().toString(),
)

internal data class ClockReading(val revision: Long, val status: String?, val seconds: Double, val durationSeconds: Int?)

internal suspend fun studyClock(gateway: GatewayRuntimeClient, change: ClockChange? = null): ClockReading {
    val result = if (change == null) gateway.exchange("learning/home", "clock")
    else gateway.exchange("learning/home", "clock", method = "POST", json = JsonObject().apply {
        addProperty("operation", change.operation)
        addProperty("expected_revision", change.revision)
        addProperty("request_key", change.requestKey)
        change.durationSeconds?.let { addProperty("duration_seconds", it) }
    })
    val state = result.asJsonObject
    val period = state.obj("period")
    return ClockReading(state["revision"].asLong, period?.stringOrNull("status"),
        period?.get("seconds")?.asDouble ?: 0.0, period?.stringOrNull("duration_seconds")?.toInt())
}

internal class RoomClock(
    val reading: ClockReading?, val seconds: Long, val enabled: Boolean, val error: String?,
    val retry: () -> Unit, val change: (String, Int?) -> Unit,
)

@Composable internal fun rememberRoomClock(gateway: GatewayRuntimeClient, onStarted: () -> Unit, onError: () -> Unit): RoomClock {
    val started by rememberUpdatedState(onStarted)
    val failed by rememberUpdatedState(onError)
    var reading by remember { mutableStateOf<ClockReading?>(null) }
    var receivedAt by remember { mutableLongStateOf(0L) }
    var tick by remember { mutableLongStateOf(0L) }
    var busy by remember { mutableStateOf(true) }
    var pending by remember { mutableStateOf<ClockChange?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var attempt by remember { mutableIntStateOf(0) }

    fun retry() { busy = true; attempt++ }
    fun accept(result: ClockReading) {
        receivedAt = SystemClock.elapsedRealtime()
        tick = receivedAt
        reading = result
    }
    LaunchedEffect(gateway, attempt) {
        error = null
        try {
            accept(studyClock(gateway, pending))
            if (pending?.operation in setOf("start","restart")) started()
            pending = null
        } catch (e: CancellationException) { throw e }
        catch (e: Exception) {
            if (pending != null) failed()
            if (e is GatewayHttpException && e.status == 409) {
                pending = null
                reading = null
                try {
                    accept(studyClock(gateway))
                    error = "计时状态已更新，请重新选择。"
                } catch (cancelled: CancellationException) { throw cancelled }
                catch (_: Exception) { error = "暂时无法读取计时。" }
            } else if (pending == null) {
                reading = null
                error = "暂时无法读取计时。"
            } else error = "操作尚未确认，请重试。"
        } finally { busy = false }
    }
    val state = reading
    LaunchedEffect(state, receivedAt, busy, pending) {
        if (state?.status != "running" || busy || pending != null) return@LaunchedEffect
        while (true) {
            tick = SystemClock.elapsedRealtime()
            val duration = state.durationSeconds
            if (duration != null && state.seconds + (tick - receivedAt) / 1000.0 >= duration) {
                // Only the server closes a countdown and records the completed interval.
                retry()
                return@LaunchedEffect
            }
            delay(1000)
        }
    }
    fun change(operation: String, duration: Int? = null) {
        if (state == null || busy || pending != null) return
        pending = ClockChange(operation, state.revision, duration)
        retry()
    }
    val elapsed = (state?.seconds ?: 0.0) + if (state?.status == "running") (tick - receivedAt) / 1000.0 else 0.0
    val seconds = state?.durationSeconds?.let { ceil(it - elapsed) } ?: elapsed
    return RoomClock(state,seconds.toLong().coerceAtLeast(0),state != null && !busy && pending == null,error,::retry,::change)
}

internal fun showRoomTimer(status: String?, hidden: Boolean) = !hidden && (status == "running" || status == "paused")

@Composable internal fun TopRoomTimer(clock: RoomClock, haze: HazeState, expanded: Boolean,
                                     visible: Boolean, toggle: () -> Unit, modifier: Modifier = Modifier) {
    val c = LocalNautilusColors.current
    val reduce = reducedMotion()
    val paused = clock.reading?.status == "paused"
    val pulse = if (!paused && visible && !reduce) rememberInfiniteTransition(label = "计时指示").animateFloat(
        0f, 1f, infiniteRepeatable(tween(1050, easing = FastOutSlowInEasing), RepeatMode.Reverse), label = "呼吸") else null
    val s = clock.seconds
    val time = if (s < 3600) "%02d:%02d".format(Locale.ROOT, s/60, s%60)
        else "%02d:%02d:%02d".format(Locale.ROOT, s/3600, s/60%60, s%60)
    Box(modifier.height(32.dp).headerGlass(haze)) {
        Row(Modifier.fillMaxHeight().clickable(enabled = visible, onClickLabel = "计时控制", onClick = toggle)
            .padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(7.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Spacer(Modifier.size(7.dp).graphicsLayer {
                val t = pulse?.value ?: 0f
                scaleX = 1f + .24f*t
                scaleY = scaleX
                alpha = 1f - .3f*t
            }.background(if (paused) c.muted else c.blue, CircleShape))
            Text(time, color = c.blue, fontSize = 13.5.sp, fontWeight = FontWeight.Bold,
                style = TextStyle(fontFeatureSettings = "tnum"))
            AnimatedVisibility(expanded, enter = expandHorizontally(tween(if (reduce) 0 else 360, easing = roomSilk)) + fadeIn(),
                exit = shrinkHorizontally(tween(if (reduce) 0 else 360, easing = roomSilk)) + fadeOut()) {
                Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                    Box(Modifier.size(22.dp).clip(CircleShape).background(c.blue.copy(alpha = .10f))
                        .clickable(clock.enabled && visible) { clock.change(if (paused) "resume" else "pause", null) },
                        contentAlignment = Alignment.Center) {
                        Icon(if (paused) StudyIcons.Play else StudyIcons.Pause, if (paused) "继续计时" else "暂停计时",
                            Modifier.size(12.dp), tint = c.blue)
                    }
                    Box(Modifier.size(22.dp).clip(CircleShape).background(c.red.copy(alpha = .11f))
                        .clickable(clock.enabled && visible) { clock.change("finish", null) }, contentAlignment = Alignment.Center) {
                        Icon(StudyIcons.SquareFilled, "结束计时", Modifier.size(10.dp), tint = c.red)
                    }
                }
            }
        }
        clock.reading?.durationSeconds?.takeIf { it > 0 }?.let { duration ->
            Box(Modifier.matchParentSize().padding(horizontal = 10.dp), contentAlignment = Alignment.BottomStart) {
                Spacer(Modifier.fillMaxWidth().height(2.dp).background(c.blue.copy(alpha = .10f)))
                Spacer(Modifier.fillMaxWidth((1f - s.toFloat()/duration).coerceIn(0f,1f)).height(2.dp)
                    .background(Brush.horizontalGradient(listOf(c.blue, c.red)), CircleShape))
            }
        }
    }
}

@Composable internal fun StudyClockSheet(clock: RoomClock, close: () -> Unit) {
    val c = LocalNautilusColors.current
    var countdown by remember { mutableStateOf(false) }
    var hours by rememberSaveable { mutableIntStateOf(0) }
    var minutes by rememberSaveable { mutableIntStateOf(25) }
    var wheel by remember { mutableStateOf<String?>(null) }
    fun begin(duration: Int?) {
        if (clock.reading?.status != null && duration == null && clock.reading.durationSeconds == null) close()
        else clock.change(if (clock.reading?.status == null) "start" else "restart",duration)
    }
    FloatingStudySheet(close) {
        AnimatedContent(countdown,transitionSpec = {
            val sign = if (targetState) 1 else -1
            (slideInHorizontally(tween(320)) { it*sign } togetherWith slideOutHorizontally(tween(320)) { -it*sign })
                .using(SizeTransform { _,_ -> tween(320) })
        }, label = "计时设置") { next ->
            Column(Modifier.fillMaxWidth(),verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (!next) {
                    for ((label,icon) in listOf("计时" to StudyIcons.Clock3,"倒计时" to StudyIcons.Hourglass)) {
                        Row(Modifier.fillMaxWidth().height(56.dp).clickable(clock.enabled) {
                            if (label == "计时") begin(null) else countdown = true
                        }.padding(horizontal = 12.dp),verticalAlignment = Alignment.CenterVertically,horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Icon(icon,null,Modifier.size(20.dp),tint = c.blue)
                            Text(label,Modifier.weight(1f))
                            if (label == "倒计时") Icon(StudyIcons.ChevronRight,null,Modifier.size(16.dp))
                        }
                    }
                } else {
                    Row(Modifier.clickable { countdown = false }.height(36.dp),verticalAlignment = Alignment.CenterVertically) {
                        Icon(StudyIcons.ChevronLeft,null,Modifier.size(16.dp)); Text("倒计时")
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        for (n in listOf(5,25,60)) {
                            val selected = hours*60+minutes == n
                            val bg = if (!selected) c.surface else if (c.card == Color.White) Color(0xFFFBECE8) else c.red.copy(alpha = .14f)
                            Box(Modifier.weight(1f).height(43.dp).clip(RoundedCornerShape(8.dp)).background(bg).clickable {
                                hours = n/60; minutes = n%60
                            },contentAlignment = Alignment.Center) { Text("$n 分钟",color = if (selected) c.red else c.ink) }
                        }
                    }
                    Row(Modifier.fillMaxWidth().padding(vertical = 10.dp),horizontalArrangement = Arrangement.Center,verticalAlignment = Alignment.CenterVertically) {
                        for ((label,n) in listOf("小时" to hours,"分钟" to minutes)) {
                            Column(Modifier.padding(horizontal = 6.dp).clickable { wheel = label }) {
                                Text("%02d".format(Locale.ROOT,n),fontSize = 32.sp,style = TextStyle(fontFeatureSettings = "tnum"))
                                Spacer(Modifier.size(40.dp,1.dp).background(c.line))
                            }
                            Text(label,color = c.muted)
                        }
                    }
                    Box(Modifier.fillMaxWidth().height(42.dp).clip(RoundedCornerShape(8.dp)).background(Color(0xFFD73520))
                        .clickable(clock.enabled && hours+minutes > 0) { begin((hours*60+minutes)*60) },contentAlignment = Alignment.Center) {
                        Text("开始",color = Color.White)
                    }
                }
                clock.error?.let { Text(it + " 重试",Modifier.clickable(onClick = clock.retry),color = c.red) }
            }
        }
    }
    wheel?.let { label ->
        ClockWheel(label, if (label == "小时") hours else minutes,{ wheel = null }) {
            if (label == "小时") hours = it else minutes = it
            wheel = null
        }
    }
}

@Composable private fun ClockWheel(label: String, initial: Int, close: () -> Unit, choose: (Int) -> Unit) {
    val c = LocalNautilusColors.current
    val count = if (label == "小时") 24 else 60
    val list = rememberLazyListState(initial)
    val density = LocalDensity.current
    val current by remember { derivedStateOf { (list.firstVisibleItemIndex +
        if (list.firstVisibleItemScrollOffset >= with(density) { 26.dp.toPx() }) 1 else 0).coerceIn(0,count-1) } }
    val scope = rememberCoroutineScope()
    Dialog(close) {
        val window = (LocalView.current.parent as? DialogWindowProvider)?.window
        DisposableEffect(window) {
            if (android.os.Build.VERSION.SDK_INT >= 31) {
                window?.addFlags(android.view.WindowManager.LayoutParams.FLAG_BLUR_BEHIND)
                window?.attributes = window?.attributes?.apply { blurBehindRadius = 20 }
            }
            onDispose {}
        }
        Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(24.dp)).background(c.card.copy(alpha = .96f)).padding(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally) {
            Text(label,color = c.muted)
            Box(contentAlignment = Alignment.Center) {
                LazyColumn(Modifier.height(156.dp).width(110.dp),state = list,contentPadding = PaddingValues(vertical = 52.dp),
                    flingBehavior = rememberSnapFlingBehavior(list),horizontalAlignment = Alignment.CenterHorizontally) {
                    items(count) { i -> Box(Modifier.fillMaxWidth().height(52.dp).clickable { scope.launch { list.animateScrollToItem(i) } },
                        contentAlignment = Alignment.Center) {
                        Text("%02d".format(Locale.ROOT,i),fontSize = if (i == current) 38.sp else 24.sp,
                            color = if (i == current) c.red else c.muted,style = TextStyle(fontFeatureSettings = "tnum"))
                    } }
                }
                Spacer(Modifier.offset(y = 26.dp).size(100.dp,1.dp).background(c.red))
            }
            TextButton({ choose(current) }) { Text("完成",color = c.red) }
        }
    }
}
