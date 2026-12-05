package com.nautilus.compose.data

import kotlinx.coroutines.flow.Flow

interface RoomGateway {
    suspend fun getConversation(id: String): ConversationDetail
    suspend fun titleRun(id: String, start: Boolean): com.google.gson.JsonObject?
    suspend fun defaultTeachingMode(): String
    suspend fun defaultSearch(): com.google.gson.JsonObject
    suspend fun getSelection(id: String): com.google.gson.JsonObject

    suspend fun createConversation(scope: String, targetId: String?): ConversationDetail
    suspend fun sendMessage(conversationId: String, content: String, clientMessageId: String,
                            withStudyHeaders: Boolean, regenerateMessageId: String? = null, selection: com.google.gson.JsonObject? = null,
                            editMessageId: String? = null): SendResult
    suspend fun cancelRun(runId: String): RoomRun
    fun streamRunEvents(runId: String): Flow<RunEvent>
}
