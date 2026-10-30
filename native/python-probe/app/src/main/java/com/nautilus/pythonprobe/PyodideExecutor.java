package com.nautilus.pythonprobe;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.webkit.*;

/** One execution-only WebView. No JavascriptInterface, business page or credential. */
public final class PyodideExecutor {
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private WebView web;
    private volatile String result;
    private volatile boolean closed;
    private boolean started;
    private String payload;
    private static final String FAILED = "{\"exit_code\":1,\"stdout\":\"\",\"stderr\":\"Python执行环境已停止。\",\"figures\":[]}";
    public PyodideExecutor(Context context) { this.context = context; }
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
                    result = FAILED; close(); return true;
                }
            });
            web.loadUrl(url);
            main.postDelayed(this::poll, 100);
        });
    }
    private void poll() {
        if (closed || web == null || result != null) return;
        if (!started) {
            web.evaluateJavascript("Boolean(window.execution && execution.ready)", ready -> {
                if (closed || web == null) return;
                if ("true".equals(ready)) {
                    started = true;
                    web.evaluateJavascript("execution.start(" + payload + ")", null);
                    payload = null;
                }
                main.postDelayed(this::poll, 100);
            });
        } else {
            web.evaluateJavascript("execution.result", value -> {
                if (closed) return;
                if (value != null && !"null".equals(value)) result = value;
                else main.postDelayed(this::poll, 100);
            });
        }
    }
    public String result() { return result; }
    public void close() {
        closed = true;
        main.post(() -> {
            main.removeCallbacksAndMessages(null);
            payload = null;
            if (web != null) {
                WebView view = web; web = null;
                view.evaluateJavascript("window.execution && execution.destroy()", null);
                view.destroy();
            }
        });
    }
}
