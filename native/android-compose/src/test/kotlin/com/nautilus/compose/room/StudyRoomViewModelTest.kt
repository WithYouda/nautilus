package com.nautilus.compose.room

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.nautilus.compose.data.*
import com.nautilus.compose.ports.*
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.test.*
import org.junit.Assert.*
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class StudyRoomViewModelTest {
    private val host = object : HostSessionPort, HostDraftPort {
        val entries = mutableMapOf<String, String>()
        override val session = MutableStateFlow(HostSessionSnapshot("local","p","owner",1,false,.22f,9f))
        override fun readDraft(key: String) = entries[key]
        override fun writeDraft(key: String, value: String): Boolean { entries[key] = value; return true }
        override fun cookieForOrigin(origin: String) = null
        override fun storeResponseCookies(origin: String, setCookies: List<String>) {}
        override fun requestRecovery() {}
    }

    private class Api : RoomGateway {
        val conv = Conversation("c", "单摆", "independent", JsonObject())
        val run = RoomRun("r", "running", JsonObject().apply { addProperty("response_message_id", "a") })
        var question = RoomMessage("u", "user", "为什么？", "", "complete", JsonObject())
        var answer = RoomMessage("a", "assistant", "原回答", "", "complete", JsonObject().apply { addProperty("parent_message_id", "u") })
        var laterMessages = emptyList<RoomMessage>()
        var active: RoomRun? = null
        val events = Channel<RunEvent>(Channel.UNLIMITED)
        var sentOptions: JsonObject? = null
        var sentId = ""
        var retryOf: String? = null
        var editOf: String? = null
        var creates = 0
        var cancels = 0
        var reads = 0
        var sendFailure = false
        val attempts = mutableListOf<String>()
        override suspend fun getConversation(id: String): ConversationDetail {
            reads++
            return ConversationDetail(conv, listOf(question, answer) + laterMessages, active, JsonObject())
        }
        var titles: List<JsonObject> = emptyList()
        val titleRequests = mutableListOf<Boolean>()
        override suspend fun titleRun(id: String, start: Boolean): JsonObject {
            titleRequests += start
            return titles.first().also { titles = titles.drop(1) }
        }
        override suspend fun defaultTeachingMode() = "stepwise"

        var preferences: suspend () -> JsonObject = { fields("mode" to "off") }
        var selection: suspend () -> JsonObject = {
            JsonObject().apply { addProperty("revision", 2); addProperty("leaf_id", "a") }
        }
        override suspend fun defaultSearch() = preferences()
        override suspend fun getSelection(id: String) = selection()
        override suspend fun createConversation(scope: String, targetId: String?): ConversationDetail {
            creates++
            return ConversationDetail(conv, emptyList(), null, JsonObject())
        }
        override suspend fun sendMessage(conversationId: String, content: String, clientMessageId: String, withStudyHeaders: Boolean,
                                         regenerateMessageId: String?, selection: JsonObject?, editMessageId: String?): SendResult {
            assertEquals("c", conversationId)
            assertTrue(withStudyHeaders)
            attempts.add(clientMessageId)
            if (sendFailure) throw java.io.IOException("offline")
            sentOptions = selection
            sentId = clientMessageId
            retryOf = regenerateMessageId
            editOf = editMessageId
            active = run
            question = question.copy(content = content)
            answer = answer.copy(status = "streaming", content = "")
            return SendResult(run, true, listOf(question, answer))
        }
        override fun streamRunEvents(runId: String) = events.receiveAsFlow()
        override suspend fun cancelRun(runId: String): RoomRun {
            assertEquals("r", runId)
            cancels++
            active = null
            answer = answer.copy(status = "canceled", content = "保留")
            return run.copy(status = "canceled")
        }
    }
    private val api = Api()
    private fun room(scope: CoroutineScope, id: String? = "c") = StudyRoomViewModel(
        NativeRoomRequest(id, null, "independent", null, id == null, null), api, host, host, scope, scope.coroutineContext[kotlin.coroutines.ContinuationInterceptor] as CoroutineDispatcher)
    private val entry = """nautilus.device-draft:["owner","entry",false,"independent",null,null]"""
    private val draft = """nautilus.device-draft:["owner","conversation","c"]"""

    @Test fun menuRegeneratesTitleOnceAndPublishesCompletionOrFailure() = runTest {
        val model = room(backgroundScope)
        runCurrent()
        api.titles = listOf(fields("status" to "queued"), fields("status" to "succeeded", "generated_title" to "摆动周期"))
        model.regenerateTitle()
        model.regenerateTitle()
        runCurrent()
        assertTrue(model.state.value.titleBusy)
        advanceTimeBy(451)
        assertEquals(listOf(true, false), api.titleRequests)
        assertEquals("摆动周期", model.state.value.title)
        assertFalse(model.state.value.titleBusy)
        api.titles = listOf(fields("status" to "failed"))
        model.regenerateTitle()
        runCurrent()
        assertTrue(model.state.value.titleFailed)
        assertEquals("摆动周期", model.state.value.title)
    }

    @Test fun teachingChoiceTravelsWithTheAcceptedMessage() = runTest {
        val model = room(backgroundScope)
        runCurrent()
        assertEquals(listOf("消息数" to "2 条"), roomFacts(model.state.value, null))
        model.chooseTeaching("feynman")
        model.edit("解释")
        model.send()
        runCurrent()
        assertEquals("feynman", api.sentOptions!!.stringOrNull("teaching_mode"))
        assertNull(model.state.value.teachingMode)
    }

    @Test fun historyRestoresSelectedTurnAndWebDraft() = runTest {
        host.entries[draft] = """{"text":"下一个问题","searchSelection":{"mode":"native"}}"""
        val vm = room(backgroundScope)
        runCurrent()
        val state = vm.state.value
        assertTrue(state.ready)
        assertEquals(listOf("u", "a"), state.messages.map { it.id })
        assertEquals("下一个问题", state.draft)
        assertEquals(0, state.pinTurnNonce)
        vm.edit("修改")
        advanceTimeBy(181)
        val saved = JsonParser.parseString(host.entries[draft]).asJsonObject
        assertEquals("修改", saved["text"].asString)
        assertEquals("native", saved.getAsJsonObject("searchSelection")["mode"].asString)
    }

    @Test fun newSendPinsImmediatelyBatchesDeltasAndReconciles() = runTest {
        val vm = room(backgroundScope, null)
        assertTrue(vm.state.value.messages.isEmpty())
        assertEquals(0, api.creates)
        vm.edit("问题")
        vm.send()
        val queued = vm.state.value
        assertEquals("问题", queued.messages.first().content)
        assertEquals(1, queued.pinTurnNonce)
        assertFalse(queued.messages.last().showsActions)
        runCurrent()
        assertEquals(1, api.creates)
        assertNotNull(java.util.UUID.fromString(api.sentId))
        assertEquals("", vm.state.value.draft)
        assertEquals("null", host.entries[entry])
        assertEquals("null", host.entries[draft])
        api.events.send(RunEvent.Delta(RunEvent.Kind.REASONING, "先想"))
        api.events.send(RunEvent.Delta(RunEvent.Kind.CONTENT, "答"))
        api.events.send(RunEvent.Delta(RunEvent.Kind.CONTENT, "案"))
        runCurrent()
        assertEquals("", vm.state.value.messages.last().content)
        val firstPart = processRows(vm.state.value.messages.last()).single()
        assertEquals("先想",firstPart.stringOrNull("text"))
        assertEquals("running",firstPart.stringOrNull("status"))
        advanceTimeBy(16)
        runCurrent()
        val live = vm.state.value.messages.last()
        assertEquals("答案", live.content)
        assertEquals("先想", live.reasoningContent)
        assertEquals("succeeded",processRows(live).single().stringOrNull("status"))
        assertEquals("running",firstPart.stringOrNull("status"))
        assertFalse(live.showsActions)
        api.active = null
        api.answer = api.answer.copy(status = "complete", content = "最终答案")
        api.events.send(RunEvent.Done(RunState("r", "succeeded", "a", "答案", "先想", JsonObject())))
        runCurrent()
        val final = vm.state.value
        assertTrue(final.messages.last().showsActions)
        assertEquals("最终答案", final.messages.last().content)
        assertEquals(1, final.pinTurnNonce)
        assertNull(final.runId)
    }

    @Test fun liveReasoningReconcilesSnapshotsToolBoundariesAndResets() = runTest {
        api.active = api.run
        api.answer = api.answer.copy(status = "streaming",content = "")
        val vm = room(backgroundScope)
        runCurrent()
        fun part(id: String, type: String, value: String, status: String = "running") =
            fields("id" to id, "type" to type, "text" to value, "status" to status)
        suspend fun process(vararg parts: JsonObject, includesDelta: Boolean = false) {
            val trace = fields("status" to "running").apply {
                add("parts", com.google.gson.JsonArray().also { rows -> parts.forEach(rows::add) })
            }
            api.events.send(RunEvent.Process(trace, JsonObject().apply { addProperty("reasoning_delta_follows", includesDelta) }))
        }
        suspend fun delta(text: String) = api.events.send(RunEvent.Delta(RunEvent.Kind.REASONING,text))
        fun message() = vm.state.value.messages.last()
        fun frame() { advanceTimeBy(16); runCurrent() }
        process()
        runCurrent()
        assertNotNull(message().fields.obj("generation_trace"))
        delta("哈")
        runCurrent()
        assertEquals("哈",processRows(message()).single().stringOrNull("text"))
        // A provisional row becomes the server's row. Its synchronous snapshot includes the next identical delta.
        process(part("p1","reasoning","哈哈"), includesDelta = true)
        delta("哈")
        delta("哈")
        frame()
        val three = processRows(message()).single()
        assertEquals("哈哈哈",three.stringOrNull("text"))
        assertEquals("p1",three.stringOrNull("id"))
        process(part("p1","reasoning","哈哈"))
        frame()
        assertEquals("哈哈哈",message().reasoningContent)
        process(part("p1","reasoning","修正"))
        frame()
        assertEquals("修正",processRows(message()).single().stringOrNull("text"))
        assertEquals("哈哈哈",three.stringOrNull("text"))

        val sealed = part("p1","reasoning","修正","succeeded")
        val tool = part("t","tool","","succeeded")
        process(sealed,tool)
        delta("再想")
        frame()
        assertEquals(listOf("p1","t","live-reasoning-2"),processRows(message()).map { it.stringOrNull("id") })
        process(sealed,tool,part("p2","reasoning","再"))
        frame()
        assertEquals("再想",processRows(message()).last().stringOrNull("text"))
        process(sealed,tool,part("different","reasoning","再"))
        frame()
        assertEquals("再",processRows(message()).last().stringOrNull("text"))
        process()
        frame()
        assertEquals("",message().reasoningContent)
        assertTrue(processRows(message()).isEmpty())
    }

    @Test fun newConversationUsesItsSearchOverrideWhenConcurrentPreferencesFail() = runTest {
        val preferencesStarted = CompletableDeferred<Unit>()
        api.preferences = { preferencesStarted.complete(Unit); throw java.io.IOException("offline") }
        api.selection = {
            preferencesStarted.await()
            JsonObject().apply { addProperty("revision",7); add("search_override", fields("mode" to "native")) }
        }
        val vm = room(backgroundScope,null)
        vm.edit("问题")
        vm.send()
        runCurrent()
        assertEquals("native",api.sentOptions?.obj("search_override")?.stringOrNull("mode"))
        assertEquals(7,api.sentOptions?.get("revision")?.asInt)
        assertNull(vm.state.value.error)
    }

    @Test fun reopeningAttachesActiveRunAndCancelKeepsPartialReply() = runTest {
        api.active = api.run
        api.answer = api.answer.copy(status = "streaming")
        val vm = room(backgroundScope)
        runCurrent()
        api.events.send(RunEvent.Start(RunState("r","running","a","保留","",JsonObject())))
        advanceTimeBy(33)
        assertEquals("保留", vm.state.value.messages.last().content)
        vm.stopGeneration()
        runCurrent()
        assertEquals(1, api.cancels)
        assertEquals("canceled", vm.state.value.messages.last().status)
        assertEquals("保留", vm.state.value.messages.last().content)
        assertFalse(vm.state.value.busy)
    }

    @Test fun interruptSendsTheDraftOnceAfterTheOldRunStops() = runTest {
        api.active = api.run
        val vm = room(backgroundScope)
        runCurrent()
        vm.edit("换个问题")
        vm.interruptAndSend()
        vm.interruptAndSend()
        runCurrent()
        assertEquals(1, api.cancels)
        assertEquals(1, api.attempts.size)
        assertEquals("换个问题", api.question.content)
    }

    @Test fun stopTappedBeforeAcknowledgementCancelsAcceptedRun() = runTest {
        val vm = room(backgroundScope, null)
        vm.edit("测试")
        vm.send()
        vm.stopGeneration()
        runCurrent()
        assertEquals(1, api.cancels)
        assertFalse(vm.state.value.busy)
        assertEquals("canceled", vm.state.value.messages.last().status)
    }

    @Test fun editingEarlierQuestionReplacesVisibleTailAndKeepsComposer() = runTest {
        val model = room(backgroundScope)
        runCurrent()
        model.edit("继续写草稿")
        model.attachment("saved", "草稿附件", pending = true)
        val oldNonce = model.state.value.pinTurnNonce
        model.composerModel(fields("model_id" to "deepseek-chat"))
        model.editMessage("u", "  改写的问题  ")
        val queued = model.state.value
        assertEquals(listOf("改写的问题", ""), queued.messages.map { it.content })
        assertEquals(oldNonce + 1, queued.pinTurnNonce)
        assertEquals("streaming", queued.messages.last().status)
        assertEquals("deepseek-chat", queued.messages.last().fields.obj("model_config")?.stringOrNull("model_id"))
        runCurrent()
        assertEquals("u", api.editOf)
        assertEquals("继续写草稿", model.state.value.draft)
        assertEquals("草稿附件", model.state.value.attachments["saved"])
        assertFalse(api.sentOptions!!.has("attachment_version_ids"))
    }

    @Test fun regenerateTargetsExistingAnswerAndPreservesUnsentDraft() = runTest {
        val vm = room(backgroundScope)
        runCurrent()
        vm.edit("未发送")
        vm.regenerate()
        runCurrent()
        assertEquals("a", api.retryOf)
        assertEquals("为什么？", api.question.content)
        assertEquals("未发送", vm.state.value.draft)
        assertEquals(1, vm.state.value.messages.count { it.role == "user" })
        assertEquals(1, vm.state.value.pinTurnNonce)
    }

    @Test fun regeneratingEarlierAnswerPinsItsQuestionOnTheNewPath() = runTest {
        val laterQuestion = api.question.copy(id = "u2", fields = fields("parent_message_id" to "a"))
        val laterAnswer = api.answer.copy(id = "a2", fields = fields("parent_message_id" to "u2"))
        api.laterMessages = listOf(laterQuestion, laterAnswer)
        api.selection = { fields("leaf_id" to "a2") }
        val vm = room(backgroundScope)
        runCurrent()
        assertEquals(4, vm.state.value.messages.size)
        vm.regenerate("a")
        assertEquals("u", vm.state.value.messages.last { it.role == "user" }.id)
        assertEquals(1, vm.state.value.pinTurnNonce)
        runCurrent()
        assertEquals("a", api.retryOf)
    }

    @Test fun nextTurnConfigurationWaitsForAcceptanceAndLeavesCurrentStreamActive() = runTest {
        val vm = room(backgroundScope)
        runCurrent()
        vm.edit("开始")
        vm.send()
        val queued = vm.state.value
        assertTrue(queued.busy)
        assertTrue(queued.canConfigure(true))
        assertFalse(queued.canConfigure(false))
        val writes = RoomSettingWrites()
        val applied = mutableListOf<String>()
        for (setting in listOf("model", "reasoning", "search")) {
            writes.enqueue(backgroundScope) {
                vm.awaitRunSubmission()
                applied += setting
            }
        }
        assertTrue(applied.isEmpty())
        runCurrent()
        assertEquals(listOf("model", "reasoning", "search"), applied)
        assertTrue(vm.state.value.busy)
        assertEquals(api.run.id, vm.state.value.runId)
        assertEquals(0, api.cancels)
    }

    @Test fun uncertainSubmissionRetriesSameKeyAndKeepsEditedDraft() = runTest {
        val vm = room(backgroundScope, null)
        api.sendFailure = true
        vm.edit("第一题")
        vm.send()
        runCurrent()
        assertNotNull(vm.state.value.error)
        vm.edit("下一题")
        api.sendFailure = false
        vm.retry()
        runCurrent()
        assertEquals(2, api.attempts.size)
        assertEquals(api.attempts.first(), api.attempts.last())
        assertEquals(1, api.creates)
        assertEquals("下一题", vm.state.value.draft)
    }

    @Test fun uploadedFileSurvivesReopenAndCannotSendUntilSelectionIsSaved() = runTest {
        val key = """nautilus.device-draft:["owner","attachments-conversation","c"]"""
        val first = room(backgroundScope)
        runCurrent()
        first.attachment("v","notes.pdf",pending = true)
        first.edit("请总结")
        first.flushDraft()
        val vm = room(backgroundScope)
        runCurrent()
        assertEquals(setOf("v"),vm.state.value.unselectedAttachments)
        vm.send(); runCurrent()
        assertTrue(api.attempts.isEmpty())
        val selection = api.getSelection("c").apply { add("source_scope",fields("mode" to "reference").apply {
            add("version_ids",listOf("v").jsonArray())
        }) }
        vm.selected(selection)
        vm.attachment("v","notes.pdf")
        vm.send(); runCurrent()
        assertEquals(listOf("v"),api.sentOptions?.strings("attachment_version_ids"))
        assertEquals("null",host.entries[key])
    }

    @Test fun processRetainsStepOrderAndMergesLateSearchSourcesWithoutDuplication() {
        val fields = JsonParser.parseString("""{"generation_trace":{"parts":[
            {"id":"first","type":"reasoning","text":"推导","status":"succeeded"},
            {"id":"search","type":"tool","name":"search_web","result":{"items":[{"url":"https://a.example"}]}},
            {"id":"second","type":"reasoning","text":"核对","status":"succeeded"}]},
            "search_trace":{"status":"succeeded","items":[{"url":"https://a.example"},{"url":"https://b.example"}]}}""").asJsonObject
        val message = RoomMessage("a","assistant","答","推导核对","complete",fields)
        val rows = processRows(message)
        assertEquals(listOf("first","search","second"),rows.map { it["id"].asString })
        assertEquals(2,rows[1].obj("result")?.rows("items")?.size)
        assertEquals(1,fields.obj("generation_trace")!!.rows("parts")[1].obj("result")?.rows("items")?.size)
    }
}
