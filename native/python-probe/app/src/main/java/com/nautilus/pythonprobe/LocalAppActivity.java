package com.nautilus.pythonprobe;

import android.app.Activity;
import android.os.Bundle;
import android.webkit.*;
import android.net.Uri;
import android.widget.TextView;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import org.json.JSONObject;
import java.io.*;
import java.util.concurrent.Executors;

/** Isolated check APK host; the displayed product UI is the existing React build. */
public class LocalAppActivity extends Activity {
    private WebView web;
    private void copyAssets(String source, File destination) throws IOException {
        String[] children = getAssets().list(source);
        if (children != null && children.length > 0) {
            destination.mkdirs();
            for (String child : children) copyAssets(source + "/" + child, new File(destination, child));
        } else {
            try (InputStream input = getAssets().open(source); OutputStream output = new FileOutputStream(destination)) {
                byte[] buffer = new byte[65536]; int length;
                while ((length = input.read(buffer)) > 0) output.write(buffer, 0, length);
            }
        }
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        TextView loading = new TextView(this); loading.setText("正在启动本机检查…"); setContentView(loading);
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                File assets = new File(getCacheDir(), "shared-web"); copyAssets("web", assets);
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                JSONObject launch = new JSONObject(Python.getInstance().getModule("device_app").callAttr("start", getFilesDir().getAbsolutePath(), assets.getAbsolutePath()).toString());
                String origin = launch.getString("origin"), cookie = launch.getString("cookie");
                runOnUiThread(() -> open(origin, cookie));
            } catch (Throwable error) { runOnUiThread(() -> loading.setText(error.toString())); }
        });
    }
    private void open(String origin, String cookie) {
        web = new WebView(this);
        WebView.setWebContentsDebuggingEnabled(true);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                return !origin.equals(uri.getScheme() + "://" + uri.getAuthority());
            }
        });
        web.setWebChromeClient(new WebChromeClient());
        setContentView(web);
        CookieManager.getInstance().setCookie(origin, cookie, accepted -> { CookieManager.getInstance().flush(); web.loadUrl(origin); });
    }
    @Override public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack(); else super.onBackPressed();
    }
}
