package com.nautilus.pythonprobe;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.webkit.*;
import java.util.concurrent.ConcurrentLinkedQueue;

/** Trusted mailbox only; there is no native JavaScript interface. */
public final class SearchScriptExecutor {
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ConcurrentLinkedQueue<String> requests = new ConcurrentLinkedQueue<>();
    private WebView web;
    private volatile String result;
    private volatile boolean closed;
    private boolean started;
    private String payload;
    public SearchScriptExecutor(Context context) { this.context = context; }
    public void begin(String url, String payload) {
        this.payload = payload;
        main.post(() -> {
            if (closed) return;
            web = new WebView(context);
            web.getSettings().setJavaScriptEnabled(true);
            web.getSettings().setAllowFileAccess(false);
            web.getSettings().setAllowContentAccess(false);
            web.getSettings().setDomStorageEnabled(false);
            CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
            web.setWebViewClient(new WebViewClient() {
                @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
                @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                    result = "{\"ok\":false,\"error\":\"script_error\"}"; close(); return true;
                }
            });
            web.loadUrl(url);
            main.postDelayed(this::poll, 50);
        });
    }
    private void poll() {
        if (closed || web == null || result != null) return;
        if (!started) {
            web.evaluateJavascript("Boolean(window.execution && execution.ready)", ready -> {
                if (closed || web == null) return;
                if ("true".equals(ready)) {
                    started = true; web.evaluateJavascript("execution.start(" + payload + ")", null); payload = null;
                }
                main.postDelayed(this::poll, 50);
            });
        } else {
            web.evaluateJavascript("execution.result", value -> {
                if (closed || web == null) return;
                if (value != null && !"null".equals(value)) { result = value; return; }
                web.evaluateJavascript("execution.take()", request -> {
                    if (closed) return;
                    if (request != null && !"null".equals(request)) requests.add(request);
                    main.postDelayed(this::poll, 50);
                });
            });
        }
    }
    public String result() { return result; }
    public String take() { return requests.poll(); }
    public void deliver(String value) {
        main.post(() -> { if (!closed && web != null) web.evaluateJavascript("execution.deliver(" + value + ")", null); });
    }
    public void close() {
        closed = true;
        main.post(() -> {
            main.removeCallbacksAndMessages(null); requests.clear(); payload = null;
            if (web != null) { WebView view = web; web = null; view.evaluateJavascript("window.execution && execution.destroy()", null); view.destroy(); }
        });
    }
}
