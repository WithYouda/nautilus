package com.nautilus.compose.room

import org.junit.Assert.*
import org.junit.Test

class TaskRoomLearningControlsTest {
    @Test fun switchingCompletionKindKeepsOnlyTheEvidenceAppropriateToThatChoice() {
        val report = TaskCompletionDraft(kind = "external_material", method = "考试", result = "部分通过",
            label = "试卷", text = "得分记录", includeWork = true)
        assertTrue(report.canSave)
        assertEquals("result", report.payload("same").obj("material")?.stringOrNull("kind"))
        assertEquals("部分通过", report.payload("same").obj("report")?.stringOrNull("result"))

        val noMaterial = report.copy(kind = "external_report")
        assertFalse(noMaterial.payload("same").has("material"))
        assertFalse(noMaterial.copy(result = " ").canSave)
        val workOnly = report.copy(kind = "unverified")
        assertEquals("work", workOnly.payload("same").obj("material")?.stringOrNull("kind"))
        assertFalse(workOnly.payload("same").has("report"))
        assertFalse(workOnly.copy(label = "").canSave)
        assertTrue(workOnly.copy(includeWork = false, label = "").canSave)
    }

    @Test fun restoresOnlyVerificationFromTheExactActionDelegationAndSession() {
        val brief = fields("action_id" to "a", "delegation_id" to "d", "session_id" to "s")
        assertTrue(verificationForRoom(brief, brief.deepCopy()))
        for (field in listOf("action_id", "delegation_id", "session_id")) {
            assertFalse(verificationForRoom(brief, brief.deepCopy().apply { addProperty(field, "other") }))
        }
        assertFalse(verificationForRoom(brief, brief.deepCopy().apply { remove("session_id") }))
        val legacy = brief.deepCopy().apply { remove("session_id") }
        assertTrue(verificationForRoom(legacy, legacy.deepCopy()))
        assertFalse(verificationForRoom(fields(), fields()))
    }

}
