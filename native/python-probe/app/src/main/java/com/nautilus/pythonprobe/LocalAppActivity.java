package com.nautilus.pythonprobe;

import android.app.Activity;
import android.os.*;
import android.content.*;
import android.content.pm.ApplicationInfo;
import android.webkit.*;
import android.net.Uri;
import android.widget.TextView;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import org.json.JSONObject;
import java.io.*;
import android.widget.EditText;
import android.widget.Toast;
import android.widget.LinearLayout;
import android.graphics.Color;
import android.view.Display;
import android.view.View;
import android.view.WindowManager;
import java.util.concurrent.Executors;

/** Local Android host for the shared React interface. Also used by the check APK. */
public class LocalAppActivity extends Activity {
    private static volatile java.lang.ref.WeakReference<LocalAppActivity> current = new java.lang.ref.WeakReference<>(null);
    private WebView web;
    private String localOrigin;
    private LinearLayout root;
    private ServiceConnection connection;
    private boolean bound;
    private ValueCallback<Uri[]> files;
    private final java.util.concurrent.ExecutorService inventoryWorker = Executors.newSingleThreadExecutor();
    private static final int PICK_FILES = 41;
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        current = new java.lang.ref.WeakReference<>(this);
        Display display = getWindowManager().getDefaultDisplay();
        Display.Mode active = display.getMode(), preferred = active;
        for (Display.Mode candidate : display.getSupportedModes()) {
            if (candidate.getPhysicalWidth() == active.getPhysicalWidth() && candidate.getPhysicalHeight() == active.getPhysicalHeight()
                    && candidate.getRefreshRate() <= 120.5f && candidate.getRefreshRate() > preferred.getRefreshRate()) preferred = candidate;
        }
        WindowManager.LayoutParams parameters = getWindow().getAttributes();
        parameters.preferredDisplayModeId = preferred.getModeId(); getWindow().setAttributes(parameters);
        getWindow().setStatusBarColor(Color.WHITE); getWindow().setNavigationBarColor(Color.WHITE);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE); root.setFitsSystemWindows(true);
        TextView loading = new TextView(this); loading.setText("正在启动…"); root.addView(loading); setContentView(root);
        Messenger reply = new Messenger(new Handler(Looper.getMainLooper(), message -> {
            if (isFinishing() || isDestroyed()) return true;
            try {
                if (message.getData().containsKey("error")) loading.setText(message.getData().getString("error"));
                else { JSONObject launch = new JSONObject(message.getData().getString("launch")); open(launch.getString("origin"), launch.getString("cookie")); }
            } catch (Exception error) { loading.setText("本机服务暂时无法打开。"); }
            return true;
        }));
        connection = new ServiceConnection() {
            @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                try { Message request = Message.obtain(null, 1); request.replyTo = reply; new Messenger(binder).send(request); }
                catch (Exception error) { loading.setText("本机服务暂时无法打开。"); }
            }
            @Override public void onServiceDisconnected(ComponentName name) { loading.setText("本机服务已停止，请重新打开应用。"); if (!isFinishing()) { root.removeAllViews(); root.addView(loading); } }
        };
        bound = bindService(new Intent(this, LocalRuntimeService.class), connection, BIND_AUTO_CREATE);
    }

    private void open(String origin, String cookie) {
        localOrigin = origin;
        web = new WebView(this);
        web.setBackgroundColor(Color.WHITE);
        WebView.setWebContentsDebuggingEnabled((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.addJavascriptInterface(new DeviceDraftStore(getApplicationContext()), "NautilusDrafts");
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(true);
        web.getSettings().setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.getSettings().setUserAgentString(web.getSettings().getUserAgentString() + " NautilusAndroid/10 NautilusLocal/1");
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new WebViewClient() {
            @Override public void onPageFinished(WebView view, String url) {
                if (isFinishing() || isDestroyed()) return;
                Uri uri = Uri.parse(url);
                if (!origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return;
                try {
                    view.evaluateJavascript(SyncPlatform.inventoryScript(LocalAppActivity.this), snapshot -> {
                        if (!isFinishing() && !isDestroyed()) inventoryWorker.execute(() -> LocalRuntimeService.acceptInventory(snapshot));
                    });
                } catch (IOException error) { inventoryWorker.execute(() -> LocalRuntimeService.acceptInventory("null")); }
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return false;
                if (request.isForMainFrame() && request.hasGesture() && ("https".equals(uri.getScheme()) || "http".equals(uri.getScheme()))) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); } catch (ActivityNotFoundException ignored) { Toast.makeText(LocalAppActivity.this, "无法打开链接", Toast.LENGTH_SHORT).show(); }
                }
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onJsAlert(WebView view, String url, String message, JsResult result) {
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm()).setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsConfirm(WebView view, String url, String message, JsResult result) {
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm()).setNegativeButton("取消", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsPrompt(WebView view, String url, String message, String value, JsPromptResult result) {
                EditText input = new EditText(LocalAppActivity.this); input.setText(value);
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message).setView(input)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm(input.getText().toString())).setNegativeButton("取消", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (files != null) files.onReceiveValue(null);
                files = callback;
                Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
                java.util.ArrayList<String> types = new java.util.ArrayList<>();
                for (String type : params.getAcceptTypes()) if (type.contains("/")) types.add(type);
                if (!types.isEmpty()) intent.putExtra(Intent.EXTRA_MIME_TYPES, types.toArray(new String[0]));
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
                intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                try { startActivityForResult(intent, PICK_FILES); }
                catch (android.content.ActivityNotFoundException e) { files.onReceiveValue(null); files = null; Toast.makeText(LocalAppActivity.this, "无法打开文件选择器", Toast.LENGTH_SHORT).show(); }
                return true;
            }
        });
        root.removeAllViews(); root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1));
        CookieManager.getInstance().setCookie(origin, cookie, accepted -> { CookieManager.getInstance().flush(); web.loadUrl(origin); });
    }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == PICK_FILES && files != null) { files.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data)); files = null; }
    }
    @Override protected void onDestroy() {
        if (current.get() == this) current.clear();
        if (files != null) files.onReceiveValue(null);
        if (web != null) web.destroy();
        inventoryWorker.shutdown();
        if (bound) unbindService(connection);
        super.onDestroy();
    }
    public static boolean requestInventory(String token) {
        LocalAppActivity activity = current.get();
        if (activity == null || activity.isFinishing() || activity.isDestroyed()) return false;
        activity.runOnUiThread(() -> {
            if (current.get() != activity || activity.isFinishing() || activity.isDestroyed()) return;
            String url = activity.web == null ? null : activity.web.getUrl();
            Uri uri = url == null ? null : Uri.parse(url);
            if (uri == null || activity.localOrigin == null
                    || !activity.localOrigin.equals(uri.getScheme() + "://" + uri.getAuthority())) {
                activity.inventoryWorker.execute(() -> LocalRuntimeService.deliverInventory(token, "null"));
                return;
            }
            try {
                activity.web.evaluateJavascript(SyncPlatform.inventoryScript(activity), snapshot -> {
                    if (current.get() == activity && !activity.isFinishing() && !activity.isDestroyed())
                        activity.inventoryWorker.execute(() -> LocalRuntimeService.deliverInventory(token, snapshot));
                });
            } catch (IOException failure) {
                activity.inventoryWorker.execute(() -> LocalRuntimeService.deliverInventory(token, "null"));
            }
        });
        return true;
    }
    @Override public void onBackPressed() {
        if (web == null) { super.onBackPressed(); return; }
        web.evaluateJavascript("(()=>{const dialogs=[...document.querySelectorAll('[role=dialog]')].filter(e=>e.getClientRects().length);const dialog=dialogs.at(-1);if(dialog){const close=dialog.querySelector('button[aria-label^=关闭]');if(close){close.click();return true;}}if(document.querySelector('.scene-detail')){window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));return true;}return false;})()", handled -> {
            if (!"true".equals(handled)) { if (web.canGoBack()) web.goBack(); else finish(); }
        });
    }
    @Override protected void onPause() { CookieManager.getInstance().flush(); super.onPause(); }
}
