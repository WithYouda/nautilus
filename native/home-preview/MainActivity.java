package com.nautilus.homepreview;

import android.app.Activity;
import android.os.Bundle;
import android.graphics.Color;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebChromeClient;
import android.widget.LinearLayout;
import android.view.View;
import android.view.Display;
import android.view.WindowManager;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import org.json.JSONObject;

/** Offline rendering of the production frontend, with synthetic read-only responses. */
public class MainActivity extends Activity {
    private WebView web;
    private JSONObject fixtures;
    private static final String HOST = "preview.nautilus.local";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try (InputStream in = getAssets().open("fixtures.json")) {
            java.io.ByteArrayOutputStream bytes = new java.io.ByteArrayOutputStream();
            byte[] buffer = new byte[8192]; int n;
            while ((n = in.read(buffer)) != -1) bytes.write(buffer, 0, n);
            fixtures = new JSONObject(bytes.toString("UTF-8"));
        } catch (Exception e) { throw new IllegalStateException("Preview fixtures unavailable", e); }
        Display display = getWindowManager().getDefaultDisplay();
        Display.Mode active = display.getMode(), preferred = active;
        for (Display.Mode candidate : display.getSupportedModes()) {
            if (candidate.getPhysicalWidth() == active.getPhysicalWidth() && candidate.getPhysicalHeight() == active.getPhysicalHeight()
                    && candidate.getRefreshRate() <= 120.5f && candidate.getRefreshRate() > preferred.getRefreshRate()) preferred = candidate;
        }
        WindowManager.LayoutParams parameters = getWindow().getAttributes();
        parameters.preferredDisplayModeId = preferred.getModeId(); getWindow().setAttributes(parameters);
        int paper = Color.WHITE;
        getWindow().setStatusBarColor(paper);
        getWindow().setNavigationBarColor(paper);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        LinearLayout root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL); root.setBackgroundColor(paper); root.setFitsSystemWindows(true);
        web = new WebView(this); web.setBackgroundColor(paper);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.getSettings().setMixedContentMode(android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !HOST.equals(request.getUrl().getHost()) || !"https".equals(request.getUrl().getScheme());
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                String path = request.getUrl().getPath();
                if (!"https".equals(request.getUrl().getScheme()) || !HOST.equals(request.getUrl().getHost()) || path == null || path.contains("..")) return denied();
                if (path.startsWith("/api/")) {
                    if (!"GET".equals(request.getMethod())) return denied();
                    String key = path;
                    if (path.endsWith("/statistics")) {
                        String kind = request.getUrl().getQueryParameter("kind");
                        String anchor = request.getUrl().getQueryParameter("anchor");
                        String timezone = request.getUrl().getQueryParameter("timezone");
                        if (!fixtures.optString("preview_date").equals(anchor) || !"Asia/Shanghai".equals(timezone))
                            return json(422, "{\"detail\":{\"message\":\"这个日期暂时没有记录。\"}}");
                        key += ":" + kind;
                    }
                    JSONObject value = fixtures.optJSONObject(key);
                    if (value == null && fixtures.optJSONArray(key) != null) return json(200, fixtures.optJSONArray(key).toString());
                    return value == null ? denied() : json(200, value.toString());
                }
                String file = path.equals("/") ? "index.html" : path.substring(1);
                String mime = file.endsWith(".js") ? "text/javascript" : file.endsWith(".css") ? "text/css" : file.endsWith(".png") ? "image/png" : file.endsWith(".svg") ? "image/svg+xml" : file.endsWith(".woff2") ? "font/woff2" : file.endsWith(".woff") ? "font/woff" : file.endsWith(".ttf") ? "font/ttf" : "text/html";
                try { return new WebResourceResponse(mime, "UTF-8", 200, "OK", Collections.singletonMap("Cache-Control", file.equals("index.html") ? "no-store" : "public, max-age=86400"), getAssets().open("web/" + file)); }
                catch (Exception e) { return new WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", Collections.emptyMap(), new ByteArrayInputStream(new byte[0])); }
            }
        });
        root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1)); setContentView(root);
        web.loadUrl("https://" + HOST + "/");
    }
    private WebResourceResponse json(int status, String body) {
        return new WebResourceResponse("application/json", "UTF-8", status, status == 200 ? "OK" : "Unavailable", Collections.singletonMap("Cache-Control", "no-store"), new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)));
    }
    private WebResourceResponse denied() {
        return json(422, "{\"detail\":{\"message\":\"此操作暂不可用。\"}}");
    }
    @Override public void onBackPressed() {
        web.evaluateJavascript("(()=>{if(document.querySelector('.scene-detail')){window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));return true;}return false;})()", new android.webkit.ValueCallback<String>() {
            @Override public void onReceiveValue(String handled) {
                if (!"true".equals(handled)) { if (web.canGoBack()) web.goBack(); else finish(); }
            }
        });
    }
    @Override protected void onDestroy() { if (web != null) web.destroy(); super.onDestroy(); }
}
