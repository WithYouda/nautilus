package com.nautilus.pythonprobe;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.webkit.*;
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.*;
import org.json.*;

/** Preserve known old-origin browser state locally before opening the new host.
 * No remote page is loaded, no JavaScript bridge is attached, and no draft is
 * reassigned to the new identity. The original Web storage remains untouched.
 */
public final class LegacyBrowserState {
    public interface Completion { void finish(boolean saved); }
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private WebView web;
    private Completion completion;
    private String origin;
    private boolean reading;
    public LegacyBrowserState(Context context) { this.context = context; }

    public static boolean hasPendingMigration(Context context) {
        String source = context.getSharedPreferences("MainActivity", Context.MODE_PRIVATE).getString("service", "");
        if (source == null || source.isEmpty()) return false;
        try {
            Uri uri = Uri.parse(source);
            if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme())) || uri.getHost() == null
                    || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                    || !(uri.getPath().isEmpty() || "/".equals(uri.getPath()))) return true;
            int port = uri.getPort();
            if (port == 0 || port > 65535) return true;
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            if (host.contains(":") && !host.startsWith("[")) host = "[" + host + "]";
            boolean defaultPort = port == -1 || ("https".equals(uri.getScheme()) ? port == 443 : port == 80);
            String resolved = uri.getScheme() + "://" + host + (defaultPort ? "" : ":" + port);
            String prior = context.getSharedPreferences("device-drafts", Context.MODE_PRIVATE)
                .getString("nautilus.legacy-browser-source:" + digest(resolved), null);
            if (prior != null) {
                JSONObject saved = new JSONObject(prior);
                if (resolved.equals(saved.getString("origin")) && saved.getBoolean("complete")) return false;
            }
            return true;
        } catch (Exception error) {
            return true;
        }
    }

    public void preserve(java.util.function.Consumer<Runnable> whenRendererReady, Completion completion) {
        this.completion = completion;
        String source = context.getSharedPreferences("MainActivity", Context.MODE_PRIVATE).getString("service", "");
        if (source.isEmpty()) { finish(true); return; }
        try {
            Uri uri = Uri.parse(source);
            if (!("http".equals(uri.getScheme()) || "https".equals(uri.getScheme())) || uri.getHost() == null
                    || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                    || !(uri.getPath().isEmpty() || "/".equals(uri.getPath()))) throw new IllegalArgumentException();
            int port = uri.getPort();
            if (port == 0 || port > 65535) throw new IllegalArgumentException();
            String host = uri.getHost().toLowerCase(Locale.ROOT);
            if (host.contains(":") && !host.startsWith("[")) host = "[" + host + "]";
            boolean defaultPort = port == -1 || ("https".equals(uri.getScheme()) ? port == 443 : port == 80);
            origin = uri.getScheme() + "://" + host + (defaultPort ? "" : ":" + port);
            String prior = context.getSharedPreferences("device-drafts", Context.MODE_PRIVATE)
                .getString("nautilus.legacy-browser-source:" + digest(origin), null);
            if (prior != null) {
                JSONObject saved = new JSONObject(prior);
                if (origin.equals(saved.getString("origin")) && saved.getBoolean("complete")) {
                    finish(true); return;
                }
            }
            whenRendererReady.accept(this::readLegacyStorage);
        } catch (Exception error) { finish(false); }
    }

    private void readLegacyStorage() {
        if (completion == null) return;
        try {
            web = new WebView(context);
            web.getSettings().setJavaScriptEnabled(true);
            web.getSettings().setDomStorageEnabled(true);
            web.getSettings().setAllowFileAccess(false);
            web.getSettings().setAllowContentAccess(false);
            web.getSettings().setBlockNetworkLoads(true);
            web.setWebViewClient(new WebViewClient() {
                @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) { return true; }
                @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                    return new WebResourceResponse("text/plain", "UTF-8", new ByteArrayInputStream(new byte[0]));
                }
                @Override public void onPageFinished(WebView view, String url) {
                    if (reading || web == null) return;
                    reading = true;
                    String script = "(()=>{const entries=[];for(let i=0;i<localStorage.length;i++){const k=localStorage.key(i);"
                        + "if(k.startsWith('nautilus.device-draft:')||k.startsWith('nautilus.reply-selection.v1:')"
                        + "||k.startsWith('nautilus.material-selection:')||k.startsWith('nautilus.search-selection:')"
                        + "||k==='nautilus.diagnostics.floating'||k==='nautilus.v6.timer-position')entries.push([k,localStorage.getItem(k)]);"
                        + "}return {origin:location.origin,entries};})()";
                    view.evaluateJavascript(script, value -> {
                        if (completion == null || web != view) return;
                        try { archive(new JSONObject(value)); finish(true); }
                        catch (Exception error) { finish(false); }
                    });
                }
                @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) { finish(false); return true; }
            });
            main.postDelayed(() -> finish(false), 15000);
            web.loadDataWithBaseURL(origin + "/", "<!doctype html><meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'\">", "text/html", "UTF-8", null);
        } catch (Exception error) { finish(false); }
    }

    private void archive(JSONObject snapshot) throws Exception {
        if (!origin.equals(snapshot.getString("origin"))) throw new SecurityException();
        JSONArray entries = snapshot.getJSONArray("entries");
        SharedPreferences store = context.getSharedPreferences("device-drafts", Context.MODE_PRIVATE);
        SharedPreferences.Editor edit = store.edit();
        List<String> ids = new ArrayList<>();
        for (int i = 0; i < entries.length(); i++) {
            JSONArray pair = entries.getJSONArray(i);
            if (pair.length() != 2) throw new IllegalArgumentException();
            String key = pair.getString(0), value = pair.getString(1);
            if (!(key.startsWith("nautilus.device-draft:") || key.startsWith("nautilus.reply-selection.v1:")
                    || key.startsWith("nautilus.material-selection:") || key.startsWith("nautilus.search-selection:")
                    || key.equals("nautilus.diagnostics.floating") || key.equals("nautilus.v6.timer-position"))) throw new SecurityException();
            String record = new JSONObject().put("origin", origin).put("key", key).put("value", value).toString();
            String id = digest(record);
            ids.add(id);
            // Content-addressed copies never replace canonical draft keys,
            // including the new host's cancellation tombstones.
            edit.putString("nautilus.legacy-browser-entry:" + id, record);
        }
        Collections.sort(ids);
        edit.putString("nautilus.legacy-browser-source:" + digest(origin), new JSONObject()
            .put("origin", origin).put("entries", new JSONArray(ids)).put("complete", true).toString());
        if (!edit.commit()) throw new java.io.IOException();
    }

    private static String digest(String text) throws Exception {
        byte[] bytes = MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8));
        StringBuilder value = new StringBuilder();
        for (byte b : bytes) value.append(String.format(Locale.ROOT, "%02x", b & 255));
        return value.toString();
    }
    private void finish(boolean saved) {
        if (completion == null) return;
        main.removeCallbacksAndMessages(null);
        if (web != null) { web.stopLoading(); web.destroy(); web = null; }
        Completion callback = completion; completion = null; callback.finish(saved);
    }
    public void close() { completion = null; main.removeCallbacksAndMessages(null); if (web != null) { web.destroy(); web = null; } }
}
