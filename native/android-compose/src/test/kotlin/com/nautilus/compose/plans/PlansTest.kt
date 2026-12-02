package com.nautilus.compose.plans

import com.google.gson.JsonParser
import org.junit.Assert.*
import org.junit.Test

class PlansTest {
    @Test fun progressCountsOnlyVisibleLinkedTasksInCreationOrder() {
        val state = JsonParser.parseString("""{
          "action_links":[{"plan_id":"p","action_id":"a"},{"plan_id":"p","action_id":"b"},{"plan_id":"p","action_id":"c"},
             {"plan_id":"p","action_id":"d"},{"plan_id":"q","action_id":"e"},{"plan_id":"p","action_id":"f"},{"plan_id":"p","action_id":"a"}],
          "actions":[{"id":"a","created_at":"03","status":"open"},{"id":"b","created_at":"01","status":"completed"},
             {"id":"c","status":"cancelled"},{"id":"d","status":"completed","deleted":true},
             {"id":"e","status":"completed"},{"id":"f","created_at":"02","status":"open"}]
        }""").asJsonObject
        val tasks = planTasks(state,"p")
        assertEquals(listOf("b","f","a"),tasks.map { it.id })
        assertEquals(TaskProgress(1,3),progress(tasks))
        assertEquals(33,progress(tasks).percent)
        assertEquals(0,progress(planTasks(state,"missing")).percent)
    }
    @Test fun goalChoicesAndBadgesUseTheirRespectiveWording() {
        assertEquals(listOf("已达成","暂停目标","停止追踪"),goalActions.values.toList())
        assertEquals(listOf("已达成","已暂停","已停止追踪"),goalActions.keys.map(::goalLabel))
        assertEquals("进行中",goalLabel("hypothesis"))
    }
}
