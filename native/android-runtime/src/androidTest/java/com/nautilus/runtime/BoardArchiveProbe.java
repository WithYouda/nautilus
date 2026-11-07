package com.nautilus.runtime;

import android.app.Instrumentation;
import android.content.Context;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;

/** Instrumentation only. Touch an opaque production frame and snapshot what Chromium rendered. */
final class BoardArchiveProbe {
    private final Instrumentation test;
    private final String origin = "https://" + UUID.randomUUID() + ".artifact-check.invalid";
    private WebView view;
    private final int width = 1040, height = 1920;

    private BoardArchiveProbe(Instrumentation test) { this.test = test; }
    static void run(Instrumentation test, Bundle report) throws Exception {
        new BoardArchiveProbe(test).check(report);
    }

    private String readAsset(String name) throws IOException {
        try (InputStream input = test.getContext().getAssets().open(name);
             ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
            byte[] block = new byte[8192];
            int size;
            while ((size = input.read(block)) != -1) bytes.write(block, 0, size);
            return bytes.toString(StandardCharsets.UTF_8.name());
        }
    }

    private void open() {
        Context context = test.getTargetContext();
        view = new WebView(context);
        view.getSettings().setJavaScriptEnabled(true);
        view.getSettings().setDomStorageEnabled(true);
        view.getSettings().setAllowFileAccess(false);
        view.getSettings().setAllowContentAccess(false);
        view.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView web, WebResourceRequest request) { return true; }
            @Override public WebResourceResponse shouldInterceptRequest(WebView web, WebResourceRequest request) {
                String url = request.getUrl().toString();
                String name = null, type = null;
                if (url.equals(origin + "/")) { name = "index.html"; type = "text/html"; }
                if (url.equals(origin + "/host.js")) { name = "host.js"; type = "text/javascript"; }
                if (url.equals(origin + "/style.css")) { name = "style.css"; type = "text/css"; }
                if (name != null && request.getMethod().equals("GET")) {
                    try {
                        return new WebResourceResponse(type, "UTF-8", test.getContext().getAssets().open("artifact-check/"+name));
                    } catch (IOException ignored) { /* Deny when an expected packaged asset is absent. */ }
                }
                return new WebResourceResponse("text/plain","UTF-8",403,"Blocked",null,new ByteArrayInputStream(new byte[0]));
            }
        });
        view.measure(android.view.View.MeasureSpec.makeMeasureSpec(width, android.view.View.MeasureSpec.EXACTLY),
                     android.view.View.MeasureSpec.makeMeasureSpec(height, android.view.View.MeasureSpec.EXACTLY));
        view.layout(0, 0, width, height);
        view.loadUrl(origin + "/");
    }

    private String evaluate(String script) throws Exception {
        CompletableFuture<String> result = new CompletableFuture<>();
        test.runOnMainSync(() -> view.evaluateJavascript(script, result::complete));
        return result.get(3,TimeUnit.SECONDS);
    }
    private void until(String expression) throws Exception {
        long end = SystemClock.elapsedRealtime() + 9000;
        while (SystemClock.elapsedRealtime() < end) {
            if ("true".equals(evaluate(expression))) return;
            Thread.sleep(60);
        }
        throw new IllegalStateException("Checker timed out waiting for " + expression
            + ", fixture status " + evaluate("({ready:document.readyState,frame:!!document.querySelector('iframe'),"
                + "alert:document.querySelector('[role=alert]')?.textContent})"));
    }

    private void mount(String spec) throws Exception {
        until("typeof window.mountArtifact==='function'");
        evaluate("window.mountArtifact({answer:'candidate',digest:'fixture',spec:"+spec+"})");
        until("!!document.querySelector('iframe[data-executed=true]')");
    }

    private void snapshot(String stage) throws Exception {
        File dest = new File(test.getTargetContext().getCacheDir(), "observer-" + stage + ".mht");
        CompletableFuture<String> saved = new CompletableFuture<>();
        test.runOnMainSync(() -> view.saveWebArchive(dest.getPath(), false, saved::complete));
        if (saved.get(8,TimeUnit.SECONDS) == null) throw new IOException("Cannot snapshot " + stage);
    }

    private void tapCell() throws Exception {
        // This fixture deliberately pins the stone button at (0, 0) inside the frame.
        JSONArray point = new JSONArray(evaluate("(()=>{const b=document.querySelector('iframe').getBoundingClientRect();"
            + "return [(b.x+25)/innerWidth,(b.y+25)/innerWidth]})()"));
        float x = (float)(width * point.getDouble(0)), y = (float)(width * point.getDouble(1));
        test.runOnMainSync(() -> {
            long start = SystemClock.uptimeMillis();
            for (int action : new int[]{ MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP }) {
                MotionEvent event = MotionEvent.obtain(start,SystemClock.uptimeMillis(),action,x,y,0);
                event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
                view.dispatchTouchEvent(event);
                event.recycle();
            }
        });
    }

    private void check(Bundle report) throws Exception {
        try {
            String spec = new JSONObject(readAsset("checker-stone.json")).toString();
            test.runOnMainSync(this::open);
            mount(spec);
            snapshot("before");
            tapCell();
            until("window.readDraft('candidate')?.value?.state?.color==='black'");
            snapshot("after");
            evaluate("window.beforeObserverReload=true");
            test.runOnMainSync(() -> view.reload());
            until("!window.beforeObserverReload && typeof window.mountArtifact==='function'");
            mount(spec);
            snapshot("reopened");
            if (!Python.isStarted()) Python.start(new AndroidPlatform(test.getTargetContext()));
            Python python = Python.getInstance();
            PyObject globals = python.getBuiltins().callAttr("dict");
            python.getBuiltins().callAttr("exec", readAsset("observer_verdict.py"), globals);
            PyObject observe = globals.callAttr("__getitem__", "observed_cell");
            JSONArray cells = new JSONArray();
            for (String phase : new String[]{"before", "after", "reopened"}) {
                File snapshot = new File(test.getTargetContext().getCacheDir(), "observer-" + phase + ".mht");
                cells.put(observe.call(snapshot.getPath(), origin).toString());
            }
            if (!cells.toString().equals("[\"EMPTY\",\"BLACK\",\"BLACK\"]"))
                throw new IllegalStateException("Unexpected cell observations: " + cells);
            report.putString("observed", cells.toString());
            report.putString("webview", WebView.getCurrentWebViewPackage().versionName);
        } finally {
            for (String phase : new String[]{"before", "after", "reopened"}) {
                new File(test.getTargetContext().getCacheDir(), "observer-" + phase + ".mht").delete();
            }
            try {
                if (view != null) evaluate("localStorage.clear()");
            } finally {
                test.runOnMainSync(() -> {
                    if (view != null) view.destroy();
                    WebStorage.getInstance().deleteOrigin(origin);
                });
            }
        }
    }
}
