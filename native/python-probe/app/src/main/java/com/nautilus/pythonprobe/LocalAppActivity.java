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
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;
import androidx.webkit.WebViewStartUpConfig;
import java.util.Collections;
import java.util.UUID;
import java.io.*;
import android.widget.EditText;
import android.widget.Toast;
import android.widget.LinearLayout;
import android.widget.FrameLayout;
import android.widget.Button;
import android.view.Gravity;
import android.graphics.drawable.AnimatedVectorDrawable;
import android.widget.ImageView;
import android.animation.ValueAnimator;

import android.graphics.Color;
import android.view.Display;
import android.view.View;
import android.view.WindowManager;
import java.util.concurrent.Executors;

/** Local Android host for the shared React interface. Also used by the check APK. */
public class LocalAppActivity extends Activity {
    private static boolean notificationsAsked;
    private static volatile java.lang.ref.WeakReference<LocalAppActivity> current = new java.lang.ref.WeakReference<>(null);
    private WebView web;
    private android.webkit.PermissionRequest pendingCamera;
    private String localOrigin;
    private FrameLayout root;
    private LinearLayout launchPanel;
    private TextView launchText;
    private Button retryLaunch;
    private boolean rendererStarting;
    private boolean rendererReady;
    private Runnable waitingForRenderer;
    private NativeLearningHome localHome, preparedHome;
    private String homeDestination, hostProblem;
    private static long handoffId;
    private static java.lang.ref.WeakReference<LocalAppActivity> priorWindow = new java.lang.ref.WeakReference<>(null);
    private boolean workspaceWindow, transferring;
    private boolean homeCheckPending, homeChecked, firstFocus, revalidateHome;
    private final java.util.concurrent.ExecutorService homeReader = Executors.newSingleThreadExecutor();
    private AnimatedVectorDrawable orbit;
    private int contentDisplayMode;
    private TextView launchPhase;
    private int dp(float value) { return Math.round(getResources().getDisplayMetrics().density * value); }

    private void showLaunch() {
        launchPanel = new LinearLayout(this);
        launchPanel.setOrientation(LinearLayout.VERTICAL); launchPanel.setGravity(Gravity.CENTER);
        launchPanel.setBackgroundColor(Color.WHITE);
        int resource = getResources().getIdentifier("nautilus_launch_orbit","drawable",getPackageName());
        if (resource != 0) {
            // AnimatedVectorDrawable advances on RenderThread, outside Python and UI initialization.
            ImageView mark = new ImageView(this);
            orbit = (AnimatedVectorDrawable)getDrawable(resource);
            mark.setImageDrawable(orbit);launchPanel.addView(mark,new LinearLayout.LayoutParams(dp(42),dp(42)));
            if (ValueAnimator.areAnimatorsEnabled()) orbit.start();
        } else {
            launchPanel.addView(new android.widget.ProgressBar(this),new LinearLayout.LayoutParams(dp(42),dp(42)));
        }
        launchText = new TextView(this); launchText.setText("学海无涯");
        launchText.setTextSize(18); launchText.setTextColor(0xff20303b); launchText.setGravity(Gravity.CENTER);
        launchText.setPadding(dp(16),dp(12),dp(16),0); launchPanel.addView(launchText);
        launchPhase=new TextView(this);launchPhase.setGravity(Gravity.CENTER);launchPhase.setTextSize(13);launchPhase.setTextColor(0xff596e7c);
        launchPhase.setPadding(0,dp(6),0,0);launchPhase.setText("打开本机服务");launchPanel.addView(launchPhase);
        retryLaunch = new Button(this); retryLaunch.setText("重新打开");
        retryLaunch.setVisibility(View.GONE); retryLaunch.setOnClickListener(v -> recreate()); launchPanel.addView(retryLaunch);
        root.addView(launchPanel,new FrameLayout.LayoutParams(-1,-1));

    }
    private void advanceLaunch(String text) {
        if(launchPanel==null)return;
        launchPhase.setText(text);
        if(localHome==null && orbit!=null && ValueAnimator.areAnimatorsEnabled()){orbit.stop();orbit.start();}
    }
    private void launchError(String message) {
        waitingForRenderer = null;hostProblem=message;
        if(localHome!=null && homeDestination==null)return;
        if(launchPanel==null)showLaunch();
        if(orbit!=null)orbit.stop();
        if(launchPanel.getParent()==null)root.addView(launchPanel,new FrameLayout.LayoutParams(-1,-1));
        launchPanel.bringToFront();launchPhase.setVisibility(View.GONE);launchText.setText(message);retryLaunch.setVisibility(View.VISIBLE);
    }
    private ServiceConnection connection;
    private boolean bound;
    private LegacyBrowserState legacyState;
    private ValueCallback<Uri[]> files;
    private FileExport exports;
    private String vaultRequest;
    private String sessionRequest;
    private String importRequest;
    private Messenger runtime;
    private Messenger replies;
    private final java.util.concurrent.ExecutorService inventoryWorker = Executors.newSingleThreadExecutor();
    private static final int PICK_FILES = 41;
    private static final int PICK_VAULT = 42;
    @Override public void onCreate(Bundle saved) {
        // Only an internal handoff in this live process selects the GPU window.
        // If Android restores its intent after process death, take the native cold path again.
        workspaceWindow=handoffId!=0 && getIntent().getLongExtra("workspace-handoff",0)==handoffId;
        if(workspaceWindow){
            int theme=getResources().getIdentifier("LocalWorkspace","style",getPackageName());
            setTheme(theme!=0?theme:android.R.style.Theme_Material_Light_NoActionBar);
        }
        super.onCreate(saved);
        if(workspaceWindow){
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
            homeDestination=getIntent().getStringExtra("home-destination");
        }else readLaunchData();
        if(Build.VERSION.SDK_INT>=34)overrideActivityTransition(OVERRIDE_TRANSITION_OPEN,0,0);
        else overridePendingTransition(0,0);
        current = new java.lang.ref.WeakReference<>(this);
        getWindow().setStatusBarColor(Color.WHITE); getWindow().setNavigationBarColor(Color.WHITE);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        root = new FrameLayout(this); root.setBackgroundColor(Color.WHITE); root.setFitsSystemWindows(true);
        root.getViewTreeObserver().addOnPreDrawListener(new android.view.ViewTreeObserver.OnPreDrawListener(){
            public boolean onPreDraw(){
                if(!homeChecked)return false;
                root.getViewTreeObserver().removeOnPreDrawListener(this);return true;
            }
        });
        setContentView(root);
        // Prepare only static controls while the worker verifies the live data and the grant.
        // The view stays detached until its real labels and artwork have been bound.
        if(workspaceWindow){
            homeChecked=true;showLaunch();startLocalRuntime();maybeStartRenderer();
        }else preparedHome=new NativeLearningHome(this,homeReader,this::openHomeDestination,this::startHostAfterHome);

    }

    private void readLaunchData(){
        java.util.concurrent.Future<android.graphics.Bitmap> artwork=inventoryWorker.submit(()->readHomeImage("standing"));
        homeReader.execute(() -> {
            HomeReadModel model=null;
            android.graphics.Bitmap image=null;
            try {
                model=HomeReadModel.read(this);
                if(model!=null)image=artwork.get();else artwork.cancel(false);
            }catch(Exception ignored){model=null;artwork.cancel(false);}
            final HomeReadModel data=model;
            final android.graphics.Bitmap art=image;
            runOnUiThread(()->{
                if(isFinishing()||isDestroyed())return;
                homeChecked=true;
                if(data!=null){
                    if(orbit!=null)orbit.stop();
                    localHome=preparedHome;preparedHome=null;localHome.bind(data,art);
                    root.addView(localHome,new FrameLayout.LayoutParams(-1,-1));
                }else{
                    preparedHome=null;showLaunch();startWorkspaceWindow(null);
                }
            });
            if(data!=null){
                try{
                    android.graphics.Bitmap rest=readHomeImage("rest-complete");
                    runOnUiThread(()->{if(localHome!=null&&!isDestroyed())localHome.setResting(rest);});
                }catch(IOException ignored){/* The chart remains usable. */}
            }
        });
    }

    private void startHostAfterHome(){
        if(transferring||isFinishing()||isDestroyed())return;
        startLocalRuntime();
    }
    private android.graphics.Bitmap readHomeImage(String name) throws IOException {
        try(InputStream stream=getAssets().open("local-home/"+name+".webp")){
            android.graphics.Bitmap result=android.graphics.BitmapFactory.decodeStream(stream);
            if(result==null)throw new IOException("启动插画无法读取");
            result.prepareToDraw();return result;
        }
    }
    private void startLocalRuntime(){
        replies = new Messenger(new Handler(Looper.getMainLooper(), message -> {
            if (transferring || isFinishing() || isDestroyed()) return true;
            if (message.what == 4) { advanceLaunch(message.arg1==1?"启动运行环境":"加载学习服务");return true; }
            if (message.what == 2) { acceptSession(message.getData()); return true; }
            if (message.what == 3) { acceptImport(message.getData()); return true; }
            try {
                if (message.getData().containsKey("error")) launchError(message.getData().getString("error"));
                else {
                    JSONObject launch = new JSONObject(message.getData().getString("launch"));
                    String origin = launch.getString("origin"), cookie = launch.getString("cookie");
                    whenRendererReady(() -> {
                        try { open(origin, cookie); }
                        catch (RuntimeException | LinkageError failure) { launchError("本机页面暂时无法打开。"); return; }
                        if (!launch.isNull("notice")) Toast.makeText(this, launch.optString("notice"), Toast.LENGTH_LONG).show();
                    });
                }
            } catch (Exception error) { launchError("本机服务暂时无法打开。"); }
            return true;
        }));
        connection = new ServiceConnection() {
            @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                runtime = new Messenger(binder);
                if(workspaceWindow){
                    LocalAppActivity old=priorWindow.get();priorWindow.clear();
                    if(old!=null&&old!=LocalAppActivity.this&&!old.isFinishing())old.finish();
                }
                try { Message request = Message.obtain(null, 1); request.replyTo = replies; runtime.send(request); }
                catch (Exception error) { launchError("本机服务暂时无法打开。"); }
            }
            @Override public void onServiceDisconnected(ComponentName name) { runtime = null; launchError("本机服务已停止，请重新打开应用。"); }
        };

        legacyState = new LegacyBrowserState(this);
        legacyState.preserve(this::whenRendererReady, savedState -> {
            if (isFinishing() || isDestroyed()) return;
            if (!savedState) { launchError("旧草稿暂时无法保存，请重新打开应用重试。"); return; }
            bound = bindService(new Intent(this, LocalRuntimeService.class), connection, BIND_AUTO_CREATE);
            if (!bound) { launchError("本机服务暂时无法打开。"); return; }
        });
    }

    // The migration WebView and the authorized host never need to wait at the
    // same time: successful legacy preservation is what starts the service.
    private void whenRendererReady(Runnable action) {
        if (isFinishing() || isDestroyed() || hostProblem!=null) return;
        if (rendererReady) action.run();
        else {waitingForRenderer = action;maybeStartRenderer();}
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        firstFocus=focused;
        if(focused&&!workspaceWindow)android.util.Log.i("NautilusHome","input ready "+SystemClock.elapsedRealtime());
        maybeStartRenderer();
    }
    private void maybeStartRenderer(){
        if (!firstFocus || !homeChecked || rendererStarting || root == null) return;
        if(localHome!=null && waitingForRenderer==null && homeDestination==null)return;
        rendererStarting = true;
        // Deliver the first focus event before asking Chromium to initialize.
        root.post(() -> {
            if (isFinishing() || isDestroyed()) return;
            java.util.concurrent.Executor executor = task -> inventoryWorker.execute(() -> {
                try { task.run(); }
                catch (RuntimeException | LinkageError failure) {
                    runOnUiThread(() -> {
                        if (!isFinishing() && !isDestroyed()) launchError("本机页面暂时无法打开。");
                    });
                }
            });
            WebViewCompat.startUpWebView(getApplicationContext(), new WebViewStartUpConfig.Builder(executor).build(), result -> {
                if (isFinishing() || isDestroyed() || hostProblem!=null) return;
                rendererReady = true;
                Runnable action = waitingForRenderer;
                waitingForRenderer = null;
                if (action != null) action.run();
            });
        });
    }

    private void open(String origin, String cookie) {
        Display display = getWindowManager().getDefaultDisplay();
        Display.Mode active = display.getMode(), preferred = active;
        for (Display.Mode candidate : display.getSupportedModes()) {
            if (candidate.getPhysicalWidth() == active.getPhysicalWidth() && candidate.getPhysicalHeight() == active.getPhysicalHeight()
                    && candidate.getRefreshRate() <= 120.5f && candidate.getRefreshRate() > preferred.getRefreshRate()) preferred = candidate;
        }
        contentDisplayMode=preferred.getModeId();
        localOrigin = origin;advanceLaunch("打开学习首页");
        if (web != null) {root.removeView(web);web.destroy();}
        if (exports != null) exports.close();
        exports = new FileExport(this, origin);
        web = new WebView(this);
        // On the native home this instance only runs the foreground workspace services.
        // The visible workspace gets its own hardware-accelerated window on navigation.
        if(!workspaceWindow){
            web.setAlpha(0f);web.setFocusable(false);
            web.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        }
        web.setBackgroundColor(Color.WHITE);
        WebView.setWebContentsDebuggingEnabled((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        boolean isolatedWidgets = WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT);
        TrustedHostBridge trusted = isolatedWidgets ? new TrustedHostBridge(web) : null;
        if (trusted != null) {
            web.addJavascriptInterface(trusted, "NautilusHost");
            WebViewCompat.addDocumentStartJavaScript(web, trusted.bootstrap(), Collections.singleton(origin));
            // Apply to descendants too: a new nested document must not recover
            // a WebRTC constructor and bypass the widget's HTTP/content policy.
            WebViewCompat.addDocumentStartJavaScript(web,
                "if(window.top!==window){['RTCPeerConnection','webkitRTCPeerConnection'].forEach(function(k){try{Object.defineProperty(window,k,{value:undefined,configurable:false});}catch(e){}});}",
                Collections.singleton("*"));
        } else {
            // Older WebViews retain their existing host functionality, but the
            // shared UI refuses generated scripts without NautilusGenerative/1.
            web.addJavascriptInterface(new DeviceDraftStore(getApplicationContext()), "NautilusDrafts");
            web.addJavascriptInterface(new VaultPicker(), "NautilusVault");
            web.addJavascriptInterface(new SessionEntry(), "NautilusSession");
            web.addJavascriptInterface(new ExportEntry(), "NautilusFiles");
            web.addJavascriptInterface(new ClockEntry(), "NautilusClock");
        }
        web.setDownloadListener((url, userAgent, disposition, mime, length) -> {
            if (onLocalPage()) exports.download(url, disposition, mime);
        });
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(true);
        web.getSettings().setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.getSettings().setUserAgentString(web.getSettings().getUserAgentString() + " NautilusAndroid/10 NautilusLocal/1 NautilusGenerative/" + (isolatedWidgets ? "1" : "0"));
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new WebViewClient() {
            @Override public void onPageFinished(WebView view, String url) {
                if (isFinishing() || isDestroyed()) return;
                Uri uri = Uri.parse(url);
                if (!origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return;
                view.postVisualStateCallback(1, new WebView.VisualStateCallback() {
                    @Override public void onComplete(long id) {
                        if (view==web && (retryLaunch==null||retryLaunch.getVisibility()!=View.VISIBLE)) {
                            if(orbit!=null)orbit.stop();if(homeDestination==null&&launchPanel!=null)root.removeView(launchPanel);
                            checkHomeDestination();
                            WindowManager.LayoutParams params=getWindow().getAttributes();
                            params.preferredDisplayModeId=contentDisplayMode;getWindow().setAttributes(params);
                        }
                    }
                });
                try {
                    view.evaluateJavascript(SyncPlatform.inventoryScript(LocalAppActivity.this), snapshot -> {
                        if (!isFinishing() && !isDestroyed()) inventoryWorker.execute(() -> LocalRuntimeService.acceptInventory(snapshot));
                    });
                } catch (IOException error) { inventoryWorker.execute(() -> LocalRuntimeService.acceptInventory("null")); }
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri uri=request.getUrl();
                if(request.isForMainFrame() || !"GET".equals(request.getMethod()) ||
                    !origin.equals(uri.getScheme()+"://"+uri.getAuthority()))return null;
                String path=uri.getEncodedPath();
                if(path==null || !path.matches("/(?:assets/[A-Za-z0-9_-]+\\.(?:js|css|woff2?|ttf)|home/[A-Za-z0-9_-]+\\.(?:png|woff2))"))return null;
                String ext=path.substring(path.lastIndexOf('.')+1);
                String mime=ext.equals("js")?"application/javascript":ext.equals("css")?"text/css":ext.equals("png")?"image/png":"font/"+ext;
                try {
                    return new WebResourceResponse(mime,null,200,"OK",
                        Collections.singletonMap("Cache-Control",path.startsWith("/assets/")?"public, max-age=31536000, immutable":"no-cache"),
                        getAssets().open("web"+path));
                } catch(IOException unavailable){return null;}
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (!request.isForMainFrame()) return true;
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
                if (!trustedDocument(url)) { result.cancel(); return true; }
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm()).setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsConfirm(WebView view, String url, String message, JsResult result) {
                if (!trustedDocument(url)) { result.cancel(); return true; }
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm()).setNegativeButton("取消", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsPrompt(WebView view, String url, String message, String value, JsPromptResult result) {
                if (!trustedDocument(url)) { result.cancel(); return true; }
                EditText input = new EditText(LocalAppActivity.this); input.setText(value);
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message).setView(input)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm(input.getText().toString())).setNegativeButton("取消", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public void onPermissionRequest(android.webkit.PermissionRequest request) {
                if (!trustedDocument(request.getOrigin().toString()) || !trustedDocument(web.getUrl()) ||
                    !java.util.Arrays.asList(request.getResources()).contains(android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE)) {
                    request.deny(); return;
                }
                if (checkSelfPermission(android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED) {
                    request.grant(new String[]{android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE}); return;
                }
                if (pendingCamera != null) { request.deny(); return; }
                pendingCamera = request;
                requestPermissions(new String[]{android.Manifest.permission.CAMERA}, 54);
            }
            @Override public void onPermissionRequestCanceled(android.webkit.PermissionRequest request) {
                if (pendingCamera == request) pendingCamera = null;
            }
            @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (trusted != null && !trusted.consumeFileGesture()) { callback.onReceiveValue(null); return true; }
                if (files != null) files.onReceiveValue(null);
                files = callback;
                Intent intent = FileSelection.intent(params.getAcceptTypes(), params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
                try { startActivityForResult(intent, PICK_FILES); }
                catch (android.content.ActivityNotFoundException e) { files.onReceiveValue(null); files = null; Toast.makeText(LocalAppActivity.this, "无法打开文件选择器", Toast.LENGTH_SHORT).show(); }
                return true;
            }
        });
        root.addView(web,0,new FrameLayout.LayoutParams(-1,-1));
        CookieManager.getInstance().setCookie(origin, cookie, accepted -> {
            if (isFinishing() || isDestroyed()) return;
            if (!accepted) { launchError("本机服务暂时无法授权。"); return; }
            rememberHomeSession(cookie);
            // Chromium already accepted the session. Disk persistence can wait for onPause.
            web.loadUrl(entryUrl(origin));
        });
    }
    private void rememberHomeSession(String cookie) {
        int split=cookie.indexOf('='), end=cookie.indexOf(';',split+1);
        if(split<1||end<=split+1)return;
        try{
            byte[] digest=java.security.MessageDigest.getInstance("SHA-256").digest(cookie.substring(split+1,end).getBytes(java.nio.charset.StandardCharsets.UTF_8));
            StringBuilder hex=new StringBuilder(64);
            for(byte b:digest)hex.append(Character.forDigit((b>>>4)&15,16)).append(Character.forDigit(b&15,16));
            getSharedPreferences("home-access",MODE_PRIVATE).edit().putString("sessionHash",hex.toString()).apply();
        }catch(java.security.NoSuchAlgorithmException impossible){throw new IllegalStateException(impossible);}
    }

    private void startWorkspaceWindow(String route){
        if(transferring||isDestroyed()||isFinishing())return;
        transferring=true;
        handoffId=SystemClock.elapsedRealtimeNanos();
        priorWindow=new java.lang.ref.WeakReference<>(this);
        Intent intent=new Intent(this,LocalAppActivity.class).putExtra("workspace-handoff",handoffId);
        if(route!=null)intent.putExtra("home-destination",route);
        startActivity(intent);
    }
    private void openHomeDestination(String route){
        if(!workspaceWindow){startWorkspaceWindow(route);return;}
        homeDestination=route;
        if(hostProblem!=null){launchError(hostProblem);return;}
        if(launchPanel==null)showLaunch();
        if(launchPanel.getParent()!=root)root.addView(launchPanel,new FrameLayout.LayoutParams(-1,-1));
        launchPanel.bringToFront();maybeStartRenderer();checkHomeDestination();
    }
    private void checkHomeDestination(){
        if(web==null||hostProblem!=null||homeCheckPending||isDestroyed()||isFinishing())return;
        String route=homeDestination;
        if(route==null)return;
        String js="!!document.querySelector('.shell--center,.shell--auth') || !window.dispatchEvent(new CustomEvent('nautilus:home-destination',{cancelable:true,detail:"+JSONObject.quote(route)+"}))";
        homeCheckPending=true;
        web.evaluateJavascript(js,ready->{
            homeCheckPending=false;
            if(isFinishing()||isDestroyed())return;
            if(!java.util.Objects.equals(route,homeDestination)){checkHomeDestination();return;}
            if("true".equals(ready)){
                if(localHome!=null){localHome.dispose();root.removeView(localHome);localHome=null;}homeDestination=null;
                if(launchPanel!=null&&launchPanel.getParent()==root)root.removeView(launchPanel);
            }else root.postDelayed(this::checkHomeDestination,120);
        });
    }
    private String entryUrl(String origin) {
        // The port and device storage survive upgrades. Give each installed UI
        // its own entry URL while retaining the origin and hashed asset cache.
        try {
            long updated = getPackageManager().getPackageInfo(getPackageName(), 0).lastUpdateTime;
            return origin + "/?ui_build=" + updated;
        } catch (android.content.pm.PackageManager.NameNotFoundException e) {
            throw new IllegalStateException(e);
        }
    }
    private boolean trustedDocument(String url) {
        if (url == null || localOrigin == null) return false;
        Uri uri = Uri.parse(url);
        return localOrigin.equals(uri.getScheme() + "://" + uri.getAuthority());
    }

    /** A document-start closure grants synchronous native calls only to the host.
     * JavaScriptInterface objects themselves are visible to every WebView frame. */
    private final class TrustedHostBridge {
        private final String capability = UUID.randomUUID().toString();
        private final WebView boundView;
        private final DeviceDraftStore drafts = new DeviceDraftStore(getApplicationContext());
        private final VaultPicker vault = new VaultPicker();
        private final SessionEntry session = new SessionEntry();
        private final ExportEntry exporter = new ExportEntry();
        private final ClockEntry clock = new ClockEntry();
        private long fileGesture;
        TrustedHostBridge(WebView view) { boundView = view; }
        private boolean allowed(String token) { return boundView == web && capability.equals(token); }
        @JavascriptInterface public String readDraft(String token, String key) { return allowed(token) ? drafts.read(key) : null; }
        @JavascriptInterface public boolean writeDraft(String token, String key, String value) { return allowed(token) && drafts.write(key, value); }
        @JavascriptInterface public boolean chooseVault(String token, String request) { return allowed(token) && vault.choose(request); }
        @JavascriptInterface public boolean enterSession(String token, String request) { return allowed(token) && session.enter(request); }
        @JavascriptInterface public boolean restartForImport(String token, String request) { return allowed(token) && session.restartForImport(request); }
        @JavascriptInterface public void saveJson(String token, String name, String content) { if (allowed(token)) exporter.saveJson(name, content); }
        @JavascriptInterface public void shareProvider(String token, String content) {
            if (!allowed(token) || content == null || !content.startsWith("ai-provider:v1:") || content.length() > 250000) return;
            runOnUiThread(() -> {
                if (!hasWindowFocus() || web == null || !trustedDocument(web.getUrl())) return;
                Intent send = new Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, content);
                startActivity(Intent.createChooser(send, "分享提供方"));
            });
        }
        @JavascriptInterface public void tick(String token) { if (allowed(token)) clock.tick(); }
        @JavascriptInterface public void notifications(String token) { if (allowed(token)) clock.notifications(); }
        @JavascriptInterface public synchronized void armFilePicker(String token) { if (allowed(token)) fileGesture = SystemClock.elapsedRealtime(); }
        synchronized boolean consumeFileGesture() {
            long saved = fileGesture; fileGesture = 0;
            return saved > 0 && SystemClock.elapsedRealtime() - saved < 1500;
        }
        String bootstrap() {
            // This code is not placed in the DOM. Child frames neither receive
            // the closure nor learn its capability; public wrappers retain the
            // existing synchronous API so already saved drafts stay readable.
            return "(function(){if(window.top!==window)return;var native=window.NautilusHost,cap=" + JSONObject.quote(capability) + ";"
                + "function expose(name,value){Object.defineProperty(window,name,{value:Object.freeze(value),configurable:false});}"
                + "expose('NautilusDrafts',{read:function(k){return native.readDraft(cap,k)},write:function(k,v){return native.writeDraft(cap,k,v)}});"
                + "expose('NautilusVault',{choose:function(r){return native.chooseVault(cap,r)}});"
                + "expose('NautilusSession',{enter:function(r){return native.enterSession(cap,r)},restartForImport:function(r){return native.restartForImport(cap,r)}});"
                + "expose('NautilusProviderShare',{send:function(c){if(navigator.userActivation.isActive)native.shareProvider(cap,c)}});"
                + "expose('NautilusFiles',{saveJson:function(n,c){native.saveJson(cap,n,c)}});"
                + "expose('NautilusClock',{tick:function(){native.tick(cap)},notifications:function(){native.notifications(cap)}});"
                + "var last=0;document.addEventListener('click',function(e){if(e.isTrusted)last=performance.now();"
                + "if(e.target instanceof HTMLInputElement&&e.target.type==='file'&&(e.isTrusted||performance.now()-last<1000))native.armFilePicker(cap);},true);"
                + "})();";
        }
    }
    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code != 54 || pendingCamera == null) return;
        android.webkit.PermissionRequest request = pendingCamera;
        pendingCamera = null;
        if (grants.length > 0 && grants[0] == android.content.pm.PackageManager.PERMISSION_GRANTED &&
            trustedDocument(request.getOrigin().toString()) && web != null && trustedDocument(web.getUrl())) {
            request.grant(new String[]{android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        } else request.deny();
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == FileExport.SAVE_FILE && exports != null) exports.result(result, data);
        if (request == PICK_FILES) {
            ValueCallback<Uri[]> callback = files;
            files = null;
            Uri[] selected = FileSelection.result(result, data);
            if (callback != null) callback.onReceiveValue(selected);
            if (result == RESULT_OK && (callback == null || selected == null)) {
                Toast.makeText(this, callback == null ? "文件选择已中断，请重新选择。" : "未能取得所选文件，请重新选择。", Toast.LENGTH_LONG).show();
            }
        }
        if (request == PICK_VAULT) {
            String path = null, error = null;
            if (result == RESULT_OK && data != null && data.getData() != null) {
                try {
                    Uri tree = data.getData();
                    SafVaultAccess access = new SafVaultAccess(this);
                    access.expectedPath(tree.toString());
                    if ((data.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION) == 0) throw new SecurityException();
                    getContentResolver().takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION);
                    path = tree.toString();
                } catch (Exception failure) { error = "android_vault_local_required"; }
            }
            finishVaultChoice(path, error);
        }
    }
    private boolean onLocalPage() {
        String url = web == null ? null : web.getUrl();
        Uri uri = url == null ? null : Uri.parse(url);
        return uri != null && localOrigin != null && localOrigin.equals(uri.getScheme() + "://" + uri.getAuthority());
    }
    private synchronized void acceptSession(Bundle data) {
        String token = data.getString("requestId");
        if (token == null || !token.equals(sessionRequest)) return;
        try {
            if (data.containsKey("error") || !onLocalPage()) throw new IllegalStateException();
            JSONObject launch = new JSONObject(data.getString("launch"));
            if (!localOrigin.equals(launch.getString("origin"))) throw new SecurityException();
            CookieManager.getInstance().setCookie(localOrigin, launch.getString("cookie"), accepted -> {
                if(accepted)rememberHomeSession(launch.optString("cookie"));
                CookieManager.getInstance().flush(); finishSessionEntry(token, accepted);
            });
        } catch (Exception failure) { finishSessionEntry(token, false); }
    }
    private synchronized void finishSessionEntry(String token, boolean ready) {
        if (!token.equals(sessionRequest)) return;
        sessionRequest = null;
        if (isFinishing() || isDestroyed() || !onLocalPage()) return;
        try {
            JSONObject detail = new JSONObject().put("requestId", token).put("ready", ready);
            web.evaluateJavascript("window.dispatchEvent(new CustomEvent('nautilus-session-ready',{detail:" + detail + "}))", null);
        } catch (Exception ignored) { /* No session credential is exposed to JavaScript. */ }
    }
    private final class ExportEntry {
        @JavascriptInterface public void saveJson(String name, String content) {
            if (name == null || content == null) return;
            runOnUiThread(() -> { if (onLocalPage()) exports.json(name, content); });
        }
    }
    private void acceptImport(Bundle data) {
        if (importRequest == null || !importRequest.equals(data.getString("requestId"))) return;
        importRequest = null;
        try {
            if (data.containsKey("error")) throw new IllegalStateException();
            JSONObject launch = new JSONObject(data.getString("launch"));
            open(launch.getString("origin"), launch.getString("cookie"));
            if (!launch.isNull("notice")) Toast.makeText(this, launch.getString("notice"), Toast.LENGTH_LONG).show();
        } catch (Exception error) {
            Toast.makeText(this, "暂时无法重新打开，请退出应用后重试。", Toast.LENGTH_LONG).show();
            if (onLocalPage()) web.evaluateJavascript("window.dispatchEvent(new Event('nautilus-import-restart-failed'))", null);
        }
    }
    private final class SessionEntry {
        @JavascriptInterface public boolean restartForImport(String token) {
            synchronized (LocalAppActivity.this) {
                if (token == null || !token.matches("[a-f0-9]{32}") || importRequest != null || isFinishing() || isDestroyed()) return false;
                importRequest = token;
            }
            runOnUiThread(() -> {
                try {
                    if (runtime == null || !onLocalPage()) throw new IllegalStateException();
                    Message request = Message.obtain(null, 3); request.replyTo = replies;
                    Bundle data = new Bundle(); data.putString("requestId", token); request.setData(data); runtime.send(request);
                } catch (Exception error) { importRequest = null; Toast.makeText(LocalAppActivity.this, "无法重新打开，请退出应用后重试。", Toast.LENGTH_LONG).show(); }
            });
            return true;
        }
        @JavascriptInterface public boolean enter(String token) {
            synchronized (LocalAppActivity.this) {
                if (token == null || !token.matches("[A-Za-z0-9-]{16,80}") || sessionRequest != null || isFinishing() || isDestroyed()) return false;
                sessionRequest = token;
            }
            runOnUiThread(() -> {
                try {
                    if (runtime == null || !onLocalPage()) throw new IllegalStateException();
                    Message request = Message.obtain(null, 2); request.replyTo = replies;
                    Bundle data = new Bundle(); data.putString("requestId", token); request.setData(data);
                    runtime.send(request);
                } catch (Exception failure) { finishSessionEntry(token, false); }
            });
            return true;
        }
    }
    private synchronized void finishVaultChoice(String path, String error) {
        String token = vaultRequest; vaultRequest = null;
        if (token == null || isFinishing() || isDestroyed() || !onLocalPage()) return;
        try {
            JSONObject detail = new JSONObject().put("requestId", token).put("path", path == null ? JSONObject.NULL : path)
                .put("error", error == null ? JSONObject.NULL : error);
            web.evaluateJavascript("window.dispatchEvent(new CustomEvent('nautilus-vault-picked',{detail:" + detail + "}))", null);
        } catch (Exception ignored) { /* A closed document cannot receive a late result. */ }
    }
    private final class VaultPicker {
        @JavascriptInterface public boolean choose(String token) {
            synchronized (LocalAppActivity.this) {
                if (token == null || !token.matches("[A-Za-z0-9-]{16,80}") || vaultRequest != null || isFinishing() || isDestroyed()) return false;
                vaultRequest = token;
            }
            runOnUiThread(() -> {
                if (!onLocalPage()) { finishVaultChoice(null, null); return; }
                Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                picker.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
                picker.putExtra(Intent.EXTRA_LOCAL_ONLY, true);
                try { startActivityForResult(picker, PICK_VAULT); }
                catch (ActivityNotFoundException failure) { finishVaultChoice(null, "android_vault_picker_unavailable"); }
            });
            return true;
        }
    }
    @Override protected void onDestroy() {
        if (legacyState != null) legacyState.close();
        if (current.get() == this) current.clear();
        if (files != null) files.onReceiveValue(null);
        if (web != null) {root.removeView(web);web.destroy();}
        if (exports != null) exports.close();
        if(localHome!=null)localHome.dispose();
        homeReader.shutdown();inventoryWorker.shutdown();
        if (bound) unbindService(connection);
        if(orbit!=null)orbit.stop();
        waitingForRenderer = null;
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
    private final class ClockEntry {
        private long lastTick;
        @JavascriptInterface public void tick() {
            runOnUiThread(() -> {
                long now = SystemClock.elapsedRealtime();
                if (!onLocalPage() || !hasWindowFocus() || now - lastTick < 40) return;
                lastTick = now;
                web.performHapticFeedback(android.view.HapticFeedbackConstants.CLOCK_TICK);
            });
        }
        @JavascriptInterface public void notifications() {
            runOnUiThread(() -> { if (onLocalPage()) requestGenerationNotifications(); });
        }
    }
    public static void requestGenerationNotifications() {
        LocalAppActivity activity = current.get();
        if (activity == null || Build.VERSION.SDK_INT < 33) return;
        activity.runOnUiThread(() -> {
            if (activity.isFinishing() || activity.isDestroyed() || !activity.hasWindowFocus() || notificationsAsked
                    || activity.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS) == android.content.pm.PackageManager.PERMISSION_GRANTED
                    || activity.shouldShowRequestPermissionRationale(android.Manifest.permission.POST_NOTIFICATIONS)) return;
            notificationsAsked = true;
            activity.requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 43);
        });
    }
    @Override protected void onResume() {
        super.onResume();
        if(transferring&&!workspaceWindow)transferring=false;
        if(revalidateHome&&localHome!=null){
            revalidateHome=false;
            NativeLearningHome previous=localHome;
            homeReader.execute(()->{
                HomeReadModel latest=null;try{latest=HomeReadModel.read(this);}catch(Exception ignored){}
                HomeReadModel data=latest;
                runOnUiThread(()->{
                    if(isDestroyed()||isFinishing()||localHome!=previous)return;
                    if(data!=null){localHome.refresh(data);localHome.setVisibility(View.VISIBLE);}
                    else{localHome.dispose();root.removeView(localHome);localHome=null;
                        if(launchPanel==null)showLaunch();else if(launchPanel.getParent()==null)root.addView(launchPanel,new FrameLayout.LayoutParams(-1,-1));
                        if(!workspaceWindow)startWorkspaceWindow(null);else if(web!=null)web.reload();else maybeStartRenderer();}
                });
            });
        }
        if (LocalRuntimeService.generating()) getWindow().getDecorView().post(LocalAppActivity::requestGenerationNotifications);
    }
    @Override public void onBackPressed() {
        if(localHome!=null){
            if(homeDestination!=null){homeDestination=null;if(launchPanel!=null)root.removeView(launchPanel);localHome.bringToFront();return;}
            if(localHome.back()){checkHomeDestination();return;}
            if(isTaskRoot()&&moveTaskToBack(false))return;
        }
        if (web == null) { super.onBackPressed(); return; }
        web.evaluateJavascript("(()=>{if(document.querySelector('.composer-drawer-layer:not(.is-closing)')){document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));return true;}if(document.querySelector('.clock-veil')){window.dispatchEvent(new Event('nautilus:clock-back'));return true;}const dialogs=[...document.querySelectorAll('[role=dialog]')].filter(e=>e.getClientRects().length);const dialog=dialogs.at(-1);if(dialog){const close=dialog.querySelector('button[aria-label^=关闭]');if(close){close.click();return true;}}const editor=document.querySelector('.scene-composer.is-expanded .composer-expand');if(editor){editor.click();return true;}if(document.querySelector('.scene-detail')){window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));return true;}return false;})()", handled -> {
            if (!"true".equals(handled)) {
                if (web.canGoBack()) web.goBack();
                else if (!isTaskRoot() || !moveTaskToBack(false)) finish();
            }
        });
    }
    @Override protected void onPause() {
        if(localHome!=null){revalidateHome=true;localHome.setVisibility(View.INVISIBLE);}
        if (web != null) CookieManager.getInstance().flush(); super.onPause(); }
}
