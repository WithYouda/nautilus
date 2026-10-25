package com.nautilus.homepreview;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.View;
import android.view.Display;
import android.view.WindowManager;
import android.webkit.*;
import android.widget.*;
import java.io.ByteArrayInputStream;
import java.net.URI;

/** Android client for the user's selected Nautilus service. */
public class MainActivity extends Activity {
    private WebView web;
    private LinearLayout root, connection;
    private String service = "";
    private ValueCallback<Uri[]> files;
    private static final int PICK_FILES = 41;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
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
        web = new WebView(this); web.setBackgroundColor(Color.WHITE);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true); settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false); settings.setAllowContentAccess(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setUserAgentString(settings.getUserAgentString() + " NautilusAndroid/9");
        WebView.setWebContentsDebuggingEnabled((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onJsAlert(WebView view, String url, String message, JsResult result) {
                new android.app.AlertDialog.Builder(MainActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm()).setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsConfirm(WebView view, String url, String message, JsResult result) {
                new android.app.AlertDialog.Builder(MainActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm()).setNegativeButton("取消", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsPrompt(WebView view, String url, String message, String value, JsPromptResult result) {
                EditText input = new EditText(MainActivity.this); input.setText(value);
                new android.app.AlertDialog.Builder(MainActivity.this).setMessage(message).setView(input)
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
                catch (android.content.ActivityNotFoundException e) { files.onReceiveValue(null); files = null; Toast.makeText(MainActivity.this, "无法打开文件选择器", Toast.LENGTH_SHORT).show(); }
                return true;
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if ("nautilus".equals(uri.getScheme())) {
                    if (request.isForMainFrame() && "connection".equals(uri.getHost())) showConnection("");
                    return true;
                }
                if (sameOrigin(uri)) return false;
                if (request.isForMainFrame() && request.hasGesture() && ("https".equals(uri.getScheme()) || "http".equals(uri.getScheme()))) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); }
                    catch (android.content.ActivityNotFoundException e) { Toast.makeText(MainActivity.this, "无法打开链接", Toast.LENGTH_SHORT).show(); }
                }
                return true;
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                if ("http".equals(request.getUrl().getScheme()) && !sameOrigin(request.getUrl()))
                    return new WebResourceResponse("text/plain", "UTF-8", new ByteArrayInputStream(new byte[0]));
                return null;
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) showConnection("连接失败，请检查地址和网络后重试。");
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (request.isForMainFrame() && response.getStatusCode() >= 400) showConnection("服务暂时无法打开，请稍后重试。");
            }
            @Override public void onPageFinished(WebView view, String url) { CookieManager.getInstance().flush(); }
        });
        root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1)); setContentView(root);
        service = getPreferences(MODE_PRIVATE).getString("service", "");
        if (service.isEmpty()) showConnection(""); else web.loadUrl(service + "/");
    }
    private boolean sameOrigin(Uri uri) {
        Uri base = Uri.parse(service);
        return equal(base.getScheme(), uri.getScheme()) && equal(base.getHost(), uri.getHost()) && port(base) == port(uri);
    }
    private static boolean equal(String a, String b) { return a != null && a.equalsIgnoreCase(b); }
    private static int port(Uri uri) { return uri.getPort() >= 0 ? uri.getPort() : "https".equals(uri.getScheme()) ? 443 : 80; }
    // Never permit public cleartext endpoints or credentials embedded in an address.
    static String normalizeService(String input) throws Exception {
        URI uri = new URI(input.trim());
        String scheme = uri.getScheme(), host = uri.getHost();
        if (host == null || uri.getUserInfo() != null || uri.getQuery() != null || uri.getFragment() != null
                || (uri.getRawPath() != null && !uri.getRawPath().isEmpty() && !"/".equals(uri.getRawPath()))
                || uri.getPort() == 0 || uri.getPort() > 65535) throw new Exception();
        if (!"https".equals(scheme) && !("http".equals(scheme) && privateHost(host))) throw new Exception();
        return new URI(scheme, null, host, uri.getPort(), null, null, null).toString();
    }
    private static boolean privateHost(String host) {
        if ("localhost".equalsIgnoreCase(host) || "[::1]".equals(host)) return true;
        String[] pieces = host.split("\\.");
        if (pieces.length != 4) return false;
        int[] ip = new int[4];
        try { for (int i=0; i<4; i++) { if (!pieces[i].matches("[0-9]{1,3}") || (pieces[i].length()>1 && pieces[i].startsWith("0"))) return false; ip[i]=Integer.parseInt(pieces[i]); if (ip[i]>255) return false; } }
        catch (NumberFormatException e) { return false; }
        return ip[0]==127 || ip[0]==10 || (ip[0]==192 && ip[1]==168) || (ip[0]==172 && ip[1]>=16 && ip[1]<=31);
    }
    private int dp(int value) { return Math.round(value * getResources().getDisplayMetrics().density); }
    private void showConnection(String message) {
        if (connection != null) root.removeView(connection);
        web.setVisibility(View.GONE);
        connection = new LinearLayout(this); connection.setOrientation(LinearLayout.VERTICAL); connection.setPadding(dp(24), dp(48), dp(24), dp(24));
        TextView title = new TextView(this); title.setText("连接学海无涯"); title.setTextSize(26); title.setTextColor(Color.BLACK); connection.addView(title);
        TextView label = new TextView(this); label.setText("服务地址"); label.setPadding(0, dp(32), 0, dp(8)); connection.addView(label);
        EditText address = new EditText(this); address.setSingleLine(true); address.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_URI);
        address.setHint("https://…"); address.setContentDescription("服务地址");
        boolean emulator = android.os.Build.FINGERPRINT.contains("generic") || android.os.Build.MODEL.contains("sdk_gphone");
        address.setText(service.isEmpty() && emulator ? "http://127.0.0.1:5188" : service); connection.addView(address);
        TextView error = new TextView(this); error.setTextColor(0xffb52727); error.setText(message); connection.addView(error);
        Button connect = new Button(this); connect.setText("连接"); connection.addView(connect);
        connect.setOnClickListener(v -> {
            try {
                String next = normalizeService(address.getText().toString());
                web.stopLoading(); service = next; getPreferences(MODE_PRIVATE).edit().putString("service", service).apply();
                root.removeView(connection); connection = null; web.setVisibility(View.VISIBLE);
                ((android.view.inputmethod.InputMethodManager)getSystemService(INPUT_METHOD_SERVICE)).hideSoftInputFromWindow(address.getWindowToken(), 0);
                web.loadUrl(service + "/"); web.clearHistory();
            } catch (Exception e) { error.setText("请输入有效的 HTTPS 地址，或局域网 HTTP 地址。"); }
        });
        if (!service.isEmpty()) { Button cancel = new Button(this); cancel.setText("返回"); connection.addView(cancel); cancel.setOnClickListener(v -> { root.removeView(connection); connection=null; web.setVisibility(View.VISIBLE); }); }
        root.addView(connection, new LinearLayout.LayoutParams(-1, -1));
    }
    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == PICK_FILES && files != null) { files.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data)); files=null; }
    }
    @Override public void onBackPressed() {
        if (connection != null) { if (service.isEmpty()) finish(); else { root.removeView(connection); connection=null; web.setVisibility(View.VISIBLE); } return; }
        web.evaluateJavascript("(()=>{const dialogs=[...document.querySelectorAll('[role=dialog]')].filter(e=>e.getClientRects().length);const dialog=dialogs.at(-1);if(dialog){const close=dialog.querySelector('button[aria-label^=关闭]');if(close){close.click();return true;}}if(document.querySelector('.scene-detail')){window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));return true;}return false;})()", handled -> {
            if (!"true".equals(handled)) { if (web.canGoBack()) web.goBack(); else finish(); }
        });
    }
    @Override protected void onPause() { CookieManager.getInstance().flush(); super.onPause(); }
    @Override protected void onDestroy() { if(files!=null)files.onReceiveValue(null); if(web!=null)web.destroy(); super.onDestroy(); }
}
