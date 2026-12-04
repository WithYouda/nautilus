package com.nautilus.compose.room

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.nestedscroll.*
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.*
import com.nautilus.compose.data.RoomMessage
import kotlin.math.abs
import kotlin.math.sign

internal class StudyHeaderScrollTracker(private val thresholdPx: Float) {
    var hidden by mutableStateOf(false)
        private set
    private var distance = 0f

    fun reset() {
        hidden = false
        distance = 0f
    }

    fun scroll(consumedY: Float, userInput: Boolean, atTop: Boolean) {
        if (!userInput) return
        if (atTop) return reset()
        if (abs(consumedY) < .5f) return
        val delta = -consumedY
        distance = if (distance.sign == delta.sign) distance + delta else delta
        if (abs(distance) >= thresholdPx) {
            hidden = distance > 0f
            distance = 0f
        }
    }
}

@Composable
internal fun rememberHeaderConnection(list: LazyListState, tracker: StudyHeaderScrollTracker): NestedScrollConnection {
    LaunchedEffect(list, tracker) {
        snapshotFlow { list.firstVisibleItemIndex == 0 && list.firstVisibleItemScrollOffset == 0 }
            .collect { if (it) tracker.reset() }
    }
    return remember(list, tracker) {
        object : NestedScrollConnection {
            override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
                tracker.scroll(consumed.y, source == NestedScrollSource.UserInput,
                    list.firstVisibleItemIndex == 0 && list.firstVisibleItemScrollOffset == 0)
                return Offset.Zero
            }
        }
    }
}

internal fun pinnedUserIndex(messages: List<RoomMessage>, nonce: Int) =
    if (nonce > 0) messages.indexOfLast { it.role == "user" } else -1

private fun stableMessageKey(message: RoomMessage) = message.fields.stringOrNull("client_message_id") ?: message.id

internal fun LazyListScope.studyTurns(messages: List<RoomMessage>, userIndex: Int, visibleBand: Dp,
                                      render: @Composable (RoomMessage) -> Unit) {
    val pinActive = userIndex >= 0
    items(if (pinActive) messages.subList(0, userIndex) else messages, key = ::stableMessageKey) { render(it) }
    if (pinActive) item(key = stableMessageKey(messages[userIndex])) {
        Column(Modifier.fillMaxWidth().heightIn(min = visibleBand)) {
            for (message in messages.subList(userIndex, messages.size)) {
                key(stableMessageKey(message)) { render(message) }
            }
        }
    }
    item(key = "list_end") { Spacer(Modifier.height(0.dp)) }
}
