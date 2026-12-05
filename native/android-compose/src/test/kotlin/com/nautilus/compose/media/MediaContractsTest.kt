package com.nautilus.compose.media

import androidx.compose.ui.geometry.Offset
import org.junit.Assert.*
import org.junit.Test

class MediaContractsTest {
    @Test fun originalPixelGridSurvivesLetterboxingPanAndZoom() {
        for ((w,h) in listOf(4000 to 600, 768 to 2048, 1600 to 1600)) {
            for ((sw,sh) in listOf(320f to 720f, 850f to 340f)) {
                for (zoom in listOf(.5f, 1f, 3.33f, 8f)) {
                    val pan = Offset(-22.5f, 16.75f)
                    val transform = AnnotationMath(w,h,sw,sh,zoom,pan)
                    assertEquals(sw/2 + pan.x, transform.toScreen(Offset(w/2f,h/2f)).x, .001f)
                    assertEquals(sh/2 + pan.y, transform.toScreen(Offset(w/2f,h/2f)).y, .001f)
                    for (p in listOf(Offset.Zero, Offset(w*.73f,h*.23f), Offset(w.toFloat(),h.toFloat()))) {
                        val actual = transform.toOriginal(transform.toScreen(p))
                        assertEquals(p.x, actual.x, .003f)
                        assertEquals(p.y, actual.y, .003f)
                    }
                    assertEquals(Offset(0f, h.toFloat()), transform.toOriginal(Offset(-100_000f, 100_000f)))
                }
            }
        }
    }

    @Test fun fitUsesShorterAxisAndCentersImage() {
        val t = AnnotationMath(400, 100, 300f, 300f)
        assertEquals(.75f, t.scale, .00001f)
        assertEquals(Offset(0f,112.5f), t.toScreen(Offset.Zero))
        assertEquals(Offset(400f,100f), t.toOriginal(Offset(300f,187.5f)))
    }

    private val widget = """{"version":2,"initialHeight":320,"html":"<h1>速度 &amp; 距离</h1>","css":"","jsFunctions":"","jsExpressions":[]}"""
    private val lesson = """{"version":1,"title":"预测","description":"移动滑块","prediction":"会怎样？","explanation":"为什么？","parameters":[],"derived":[],"panels":[{"type":"metric","title":"距离","id":"distance","expression":3}]}"""

    @Test fun publishedFenceFormatsAndTitles() {
        for (language in listOf("open-generative-ui","nautilus-ui")) {
            assertEquals("速度 & 距离", parseInteractiveArtifactBlock(language, widget)?.title)
            assertEquals("预测", parseInteractiveArtifactBlock(language, lesson)?.title)
            assertEquals("交互作品", parseInteractiveArtifactBlock(language, widget.replace("h1", "p"))?.title)
        }
    }

    @Test fun measuredHeightsAllowTallDocumentsAndBoundUntrustedInput() {
        assertEquals(120, measuredArtifactHeight(120))
        assertEquals(980, measuredArtifactHeight(980))
        assertEquals(2400, measuredArtifactHeight(3000))
        for (bad in listOf(-1, 0, 119, 3001, Int.MAX_VALUE)) assertNull(measuredArtifactHeight(bad))
    }

    @Test fun ordinaryOrIncompleteFencesStayCode() {
        for (language in listOf("html","json","javascript","nautilus-ui-example",""))
            assertNull(parseInteractiveArtifactBlock(language, widget))
        for (code in listOf("<h1>普通代码</h1>", "{}", widget.dropLast(1), widget.replace("320","0"),
            widget.replace("[]","[123]"), lesson.replace("预测","")))
            assertNull(parseInteractiveArtifactBlock("nautilus-ui", code))
    }

    @Test fun sandboxHasNoNetworkFileBusinessOrRelativeRoutes() {
        for (url in listOf("http://127.0.0.1/api/private","https://localhost:8000/","http://[::1]/",
            "/api/materials","//localhost/api","file:///android_asset/web/index.html","content://media/images",
            "javascript:void(0)","intent://open","https://example.com/","blob:https://localhost/id","unknown:thing"))
            assertFalse(url, allowsArtifactResource(url))
        assertTrue(allowsArtifactResource("data:image/png;base64,AA=="))
        assertTrue(allowsArtifactResource("blob:null/9988"))
    }
}
