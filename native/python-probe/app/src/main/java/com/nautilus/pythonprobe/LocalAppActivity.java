package com.nautilus.pythonprobe;

import android.animation.ValueAnimator;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.ApplicationInfo;
import android.graphics.Color;
import android.graphics.Rect;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.AnimatedVectorDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.SystemClock;
import android.view.Display;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsAnimation;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.JsPromptResult;
import android.webkit.JsResult;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;
import androidx.webkit.WebViewStartUpConfig;
import java.io.IOException;
import java.util.Collections;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

/** Single hardware-accelerated Android host for the shared React interface (Route B). */
public class LocalAppActivity extends androidx.activity.ComponentActivity {
    private static boolean notificationsAsked;
    private static volatile java.lang.ref.WeakReference<LocalAppActivity> current = new java.lang.ref.WeakReference<>(null);

    private WebView web;
    private NativeVoiceInput voiceInput;
    private boolean voiceHostStarted;
    private android.webkit.PermissionRequest pendingCamera;
    private String localOrigin;
    private String gatewayOrigin;
    private boolean canFastBoot;
    private boolean gatewayChecked;
    private boolean rendererStarting;
    private boolean rendererReady;
    private boolean pythonAttached;
    private boolean hadCookieAtOpen;
    private String hostProblem;
    private boolean hasPausedOnce, canBindRuntime, checkingHealth;
    private boolean documentFailed, awaitingRecoveryPage;
    private int recoveryAttempts;
    private String startRequest;
    private final Runnable retryRuntime = this::retryRuntime;
    private final Runnable recoveryTimeout = this::runtimeFailed;
    private Runnable waitingForRenderer;
    private long launchStartedMs;

    private FrameLayout root;
    private ComposeHostBridge nativeRoom;

    private void nativeSessionReady() {
        if (pythonAttached && !documentFailed && profileRequest == null && importRequest == null
                && sessionRequest == null && !isFinishing() && !isDestroyed()) nativeRoom.ready(localOrigin);
    }

    void recoverNativeRoom() { runtimeFailed(); }

    void restoreWebInsets() {
        pushedImeInset = pushedImeSettled = -1f;
        setImeOverlay(imeOverlay);
        root.requestApplyInsets();
    }

    private int lastLeftInset, lastRightInset, lastNavBottom, lastImeBottom;
    private boolean imeOverlay, imeAnimating;
    private float pushedImeInset = -1f, pushedImeSettled = -1f;
    private View launchMask;
    private boolean night;
    private static final int NIGHT_CANVAS = 0xff0f1722;
    private String displayScript = displayScript(null, 0, 1f, 0);
    private AnimatedVectorDrawable maskOrbit;
    private Object heldSplashView;
    private boolean firstContentRevealed;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private Runnable revealWatchdog;
    private LinearLayout launchPanel;
    private TextView launchText;
    private TextView launchPhase;
    private Button retryLaunch;
    private AnimatedVectorDrawable orbit;

    private ServiceConnection connection;
    private boolean bound;
    private LegacyBrowserState legacyState;
    private ValueCallback<Uri[]> files;
    private FileExport exports;
    private String vaultRequest;
    private String sessionRequest;
    private String importRequest;
    private String profileRequest;
    private Messenger runtime;
    private Messenger replies;

    private final ExecutorService startupWorker = Executors.newSingleThreadExecutor();
    private final ExecutorService harnessWorker = Executors.newSingleThreadExecutor();
    private final ExecutorService inventoryWorker = Executors.newSingleThreadExecutor();
    private static final int PICK_FILES = 41;
    private static final int PICK_VAULT = 42;

    private int dp(float value) { return Math.round(getResources().getDisplayMetrics().density * value); }

    private void showLaunch() {
        if (launchPanel != null) return;
        dismissSplashOverlay(true);
        if (maskOrbit != null) { maskOrbit.stop(); maskOrbit = null; }
        if (launchMask != null && launchMask.getParent() == root) root.removeView(launchMask);
        launchPanel = new LinearLayout(this);
        launchPanel.setOrientation(LinearLayout.VERTICAL);
        launchPanel.setGravity(Gravity.CENTER);
        launchPanel.setBackgroundColor(canvasColor());
        int c4 = getResources().getIdentifier("nautilus_splash_c4", "drawable", getPackageName());
        int resource = c4 != 0 ? c4 : getResources().getIdentifier("nautilus_launch_orbit", "drawable", getPackageName());
        if (resource != 0) {
            ImageView mark = new ImageView(this);
            orbit = (AnimatedVectorDrawable) getDrawable(resource);
            mark.setImageDrawable(orbit);
            int size = c4 != 0 ? dp(148) : dp(42);
            launchPanel.addView(mark, new LinearLayout.LayoutParams(size, size));
            if (ValueAnimator.areAnimatorsEnabled()) orbit.start();
        } else {
            launchPanel.addView(new android.widget.ProgressBar(this), new LinearLayout.LayoutParams(dp(42), dp(42)));
        }
        launchText = new TextView(this);
        launchText.setText("学海无涯");
        launchText.setTextSize(18);
        launchText.setTextColor(night ? Color.WHITE : 0xff20303b);
        launchText.setGravity(Gravity.CENTER);
        launchText.setPadding(dp(16), dp(c4 != 0 ? 4 : 12), dp(16), 0);
        launchPanel.addView(launchText);
        launchPhase = new TextView(this);
        launchPhase.setGravity(Gravity.CENTER);
        launchPhase.setTextSize(13);
        launchPhase.setTextColor(night ? 0xffb6c9d6 : 0xff596e7c);
        launchPhase.setPadding(0, dp(6), 0, 0);
        launchPhase.setText("打开本机服务");
        launchPanel.addView(launchPhase);
        retryLaunch = new Button(this);
        retryLaunch.setText("重新启动");
        retryLaunch.setVisibility(View.GONE);
        retryLaunch.setOnClickListener(v -> restartAfterError());
        launchPanel.addView(retryLaunch);
        root.addView(launchPanel, new FrameLayout.LayoutParams(-1, -1));
    }

    private void advanceLaunch(String text) {
        if (launchPanel == null || web != null) return;
        launchPhase.setText(text);
        if (orbit != null && ValueAnimator.areAnimatorsEnabled() && !orbit.isRunning()) orbit.start();
    }

    private void launchError(String message) {
        mainHandler.removeCallbacks(retryRuntime);
        mainHandler.removeCallbacks(recoveryTimeout);
        waitingForRenderer = null;
        startRequest = null;
        hostProblem = message;
        if (launchPanel == null) showLaunch();
        if (orbit != null) orbit.stop();
        if (launchPanel.getParent() == null) root.addView(launchPanel, new FrameLayout.LayoutParams(-1, -1));
        launchPanel.bringToFront();
        launchPhase.setVisibility(View.GONE);
        launchText.setText(message);
        retryLaunch.setVisibility(View.VISIBLE);
    }

    NativeVoiceInput studyVoice() { return voiceInput; }

    @Override public void onCreate(Bundle saved) {
        launchStartedMs = SystemClock.elapsedRealtime();
        night = "night".equals(getSharedPreferences("nautilus-ui", MODE_PRIVATE).getString("theme", "day"));
        String themeName = night && Build.VERSION.SDK_INT >= 31 ? "LocalWorkspaceNight" : "LocalWorkspace";
        int theme = getResources().getIdentifier(themeName, "style", getPackageName());
        setTheme(theme != 0 ? theme : android.R.style.Theme_Material_Light_NoActionBar);
        super.onCreate(saved);
        voiceInput = new NativeVoiceInput(this, detail -> {
            if (nativeRoom != null && nativeRoom.getVisible()) { nativeRoom.voiceEvent(detail); return; }
            if (onLocalPage()) web.evaluateJavascript(
                "window.dispatchEvent(new CustomEvent('nautilus-voice',{detail:" + detail + "}))", null);
        });
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
        // Set preferred high-refresh display mode ONCE before first frame so 120Hz OLED
        // devices never switch scanout modes mid-launch (which causes a visible screen flash).
        applyPreferredDisplayModeOnce();
        current = new java.lang.ref.WeakReference<>(this);
        if (Build.VERSION.SDK_INT >= 28) {
            WindowManager.LayoutParams params = getWindow().getAttributes();
            params.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            getWindow().setAttributes(params);
        }
        if (Build.VERSION.SDK_INT >= 30) getWindow().setDecorFitsSystemWindows(false);
        if (Build.VERSION.SDK_INT >= 29) {
            getWindow().setStatusBarContrastEnforced(false);
            getWindow().setNavigationBarContrastEnforced(false);
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            getSplashScreen().setOnExitAnimationListener(splashView -> {
                if (isFinishing() || isDestroyed() || firstContentRevealed || launchPanel != null) {
                    splashView.remove();
                    return;
                }
                heldSplashView = splashView;
                View iconView = splashView.getIconView();
                if (iconView != null && ValueAnimator.areAnimatorsEnabled()) {
                    android.graphics.drawable.Drawable bg = iconView.getBackground();
                    if (bg instanceof android.graphics.drawable.Animatable
                            && !((android.graphics.drawable.Animatable) bg).isRunning()) {
                        ((android.graphics.drawable.Animatable) bg).start();
                    }
                    if (iconView instanceof ImageView) {
                        android.graphics.drawable.Drawable img = ((ImageView) iconView).getDrawable();
                        if (img instanceof android.graphics.drawable.Animatable
                                && !((android.graphics.drawable.Animatable) img).isRunning()) {
                            ((android.graphics.drawable.Animatable) img).start();
                        }
                    }
                }
            });
        }
        root = new FrameLayout(this);
        nativeRoom = new ComposeHostBridge(this, root, night);
        getOnBackPressedDispatcher().addCallback(this, new androidx.activity.OnBackPressedCallback(true) {
            @Override public void handleOnBackPressed() {
                if (nativeRoom.getVisible()) nativeRoom.closeNativeRoom(false);
                else if (web != null) handleWebBack();
                else {
                    setEnabled(false);
                    try { getOnBackPressedDispatcher().onBackPressed(); }
                    finally { setEnabled(true); }
                }
            }
        });
        root.setBackgroundColor(canvasColor());
        root.setOnApplyWindowInsetsListener(this::applyInsets);
        if (Build.VERSION.SDK_INT >= 30) registerImeAnimation();
        // Keep an opaque themed mask over the WebView until the first pixel-final home frame
        // (real data + decoded artwork on canvas) has been uploaded to the GPU compositor.
        // On Android 8-11 (API < 31, without system SplashScreen AVD), display C4 directly on the mask.
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) {
            FrameLayout maskBox = new FrameLayout(this);
            maskBox.setBackgroundColor(canvasColor());
            int c4 = getResources().getIdentifier("nautilus_splash_c4", "drawable", getPackageName());
            if (c4 != 0) {
                ImageView mark = new ImageView(this);
                maskOrbit = (AnimatedVectorDrawable) getDrawable(c4);
                mark.setImageDrawable(maskOrbit);
                FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(dp(240), dp(240), Gravity.CENTER);
                maskBox.addView(mark, lp);
                if (ValueAnimator.areAnimatorsEnabled()) maskOrbit.start();
            }
            launchMask = maskBox;
        } else {
            launchMask = new View(this);
            launchMask.setBackgroundColor(canvasColor());
        }
        root.addView(launchMask, new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);
        applyHostTheme();
        root.post(this::applyHostTheme);
        scheduleRevealWatchdog(3000);

        // Route B parallel startup at t=0ms:
        // 1. Bind native loopback gateway & check daily fast-boot readiness
        // 2. Pre-warm libharness_runner.so (Node.js bridge)
        // 3. Start Chromium WebView initialization immediately (no firstFocus or Python wait)
        // 4. Bind LocalRuntimeService so Python + Sync V3 boot asynchronously in background
        boolean useGateway = !getPackageName().equals("com.nautilus.pythonprobe");
        if (useGateway) {
            startupWorker.execute(() -> {
                String origin = null;
                boolean fast = false;
                try {
                    origin = LocalRuntimeService.ensureGateway(getApplicationContext());
                    fast = NativeFastApi.canFastBoot(getApplicationContext());
                } catch (Throwable ignored) {}
                final String gwOrigin = origin;
                final boolean fastBoot = fast;
                runOnUiThread(() -> {
                    if (isFinishing() || isDestroyed()) return;
                    gatewayOrigin = gwOrigin;
                    canFastBoot = fastBoot && gwOrigin != null;
                    gatewayChecked = true;
                    if (!canFastBoot && web == null) showLaunch();
                    maybeOpenFastWebView();
                });
            });
            harnessWorker.execute(() -> LocalRuntimeService.warmupHarness(getApplicationContext(), launchStartedMs));
        } else {
            gatewayChecked = true;
            showLaunch();
        }
        startRenderer();
        startLocalRuntime();
    }

    private int canvasColor() { return night ? NIGHT_CANVAS : Color.WHITE; }

    private void applyHostTheme() {
        int color = canvasColor();
        getWindow().setBackgroundDrawable(new ColorDrawable(color));
        getWindow().setStatusBarColor(Color.TRANSPARENT);
        getWindow().setNavigationBarColor(color);
        View decor = getWindow().getDecorView();
        WindowInsetsController controller = Build.VERSION.SDK_INT >= 30 && decor != null ? getWindow().getInsetsController() : null;
        if (Build.VERSION.SDK_INT >= 30 && controller != null) {
            int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
            controller.setSystemBarsAppearance(night ? 0 : mask, mask);
        } else if (decor != null) {
            int layout = View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN;
            int icons = View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            decor.setSystemUiVisibility(night ? layout : layout | icons);
        }
        if (root != null) root.setBackgroundColor(color);
        if (launchMask != null) launchMask.setBackgroundColor(color);
        if (launchPanel != null) launchPanel.setBackgroundColor(color);
        if (web != null) web.setBackgroundColor(color);
    }

    private final class ThemeEntry {
        @JavascriptInterface public void setTheme(String mode) {
            if (!"night".equals(mode) && !"day".equals(mode)) return;
            runOnUiThread(() -> {
                if (!onLocalPage() || isDestroyed()) return;
                night = "night".equals(mode);
                nativeRoom.theme(night);
                getSharedPreferences("nautilus-ui", MODE_PRIVATE).edit().putString("theme", mode).apply();
                if (Build.VERSION.SDK_INT >= 31) {
                    int splash = night ? getResources().getIdentifier("LocalWorkspaceNight", "style", getPackageName()) : 0;
                    getSplashScreen().setSplashScreenTheme(splash);
                }
                applyHostTheme();
            });
        }
    }

    private void setImeOverlay(boolean enabled) {
        imeOverlay = Build.VERSION.SDK_INT >= 30 && enabled;
        if (nativeRoom.getVisible()) return;
        root.setPadding(lastLeftInset, 0, lastRightInset,
            imeOverlay ? lastNavBottom : Math.max(lastNavBottom, lastImeBottom));
        publishImeInsets(true, false);
    }

    private void publishImeInsets(boolean settled, boolean notifyEnd) {
        if (nativeRoom.getVisible()) return;
        float cssPx = imeOverlay ? Math.max(0, lastImeBottom - lastNavBottom)
            / getResources().getDisplayMetrics().density : 0f;
        float value = Math.round(cssPx * 10f) / 10f;
        boolean move = value != pushedImeInset;
        boolean resize = settled && value != pushedImeSettled;
        if ((!move && !resize && !notifyEnd) || !onLocalPage()) return;
        StringBuilder script = new StringBuilder("if(document.documentElement){");
        if (move) {
            script.append("document.documentElement.style.setProperty('--nautilus-ime-inset','")
                .append(value).append("px');");
            pushedImeInset = value;
        }
        if (resize) {
            script.append("document.documentElement.style.setProperty('--nautilus-ime-settled','")
                .append(value).append("px');");
            pushedImeSettled = value;
        }
        script.append("if(window.__nautilusImeFrame)window.__nautilusImeFrame(")
            .append(value).append(',').append(settled).append(");");
        if (notifyEnd) {
            script.append("window.dispatchEvent(new CustomEvent('nautilus-ime-settled',{detail:{inset:")
                .append(value).append("}}));");
        }
        web.evaluateJavascript(script.append('}').toString(), null);
    }

    @androidx.annotation.RequiresApi(30)
    private void registerImeAnimation() {
        root.setWindowInsetsAnimationCallback(new WindowInsetsAnimation.Callback(
                WindowInsetsAnimation.Callback.DISPATCH_MODE_CONTINUE_ON_SUBTREE) {
            private WindowInsetsAnimation currentIme;

            @Override public void onPrepare(WindowInsetsAnimation animation) {
                if (!nativeRoom.getVisible() && (animation.getTypeMask() & WindowInsets.Type.ime()) != 0) {
                    currentIme = animation;
                    imeAnimating = true;
                }
            }

            @Override public WindowInsets onProgress(WindowInsets insets, List<WindowInsetsAnimation> running) {
                if (imeAnimating) {
                    lastImeBottom = insets.getInsets(WindowInsets.Type.ime()).bottom;
                    lastNavBottom = insets.getInsets(WindowInsets.Type.navigationBars()).bottom;
                    if (imeOverlay) publishImeInsets(false, false);
                }
                return insets;
            }

            @Override public void onEnd(WindowInsetsAnimation animation) {
                if (animation != currentIme) return;
                currentIme = null;
                imeAnimating = false;
                if (nativeRoom.getVisible()) return;
                WindowInsets finalInsets = root.getRootWindowInsets();
                if (finalInsets != null) {
                    lastImeBottom = finalInsets.getInsets(WindowInsets.Type.ime()).bottom;
                    lastNavBottom = finalInsets.getInsets(WindowInsets.Type.navigationBars()).bottom;
                }
                if (imeOverlay) publishImeInsets(true, true);
                else root.setPadding(lastLeftInset, 0, lastRightInset, Math.max(lastNavBottom, lastImeBottom));
            }
        });
    }

    private WindowInsets applyInsets(View view, WindowInsets insets) {
        if (nativeRoom.getVisible()) return insets;
        int top = insets.getSystemWindowInsetTop();
        int left = insets.getSystemWindowInsetLeft();
        int right = insets.getSystemWindowInsetRight();
        if (Build.VERSION.SDK_INT >= 30) {
            android.graphics.Insets nav = insets.getInsets(WindowInsets.Type.navigationBars());
            android.graphics.Insets ime = insets.getInsets(WindowInsets.Type.ime());
            left = Math.max(nav.left, ime.left);
            right = Math.max(nav.right, ime.right);
            lastNavBottom = nav.bottom;
            lastImeBottom = ime.bottom;
            top = insets.getInsets(WindowInsets.Type.statusBars()).top;
        } else {
            lastNavBottom = insets.getSystemWindowInsetBottom();
            lastImeBottom = 0;
        }
        Rect cutout = null;
        if (Build.VERSION.SDK_INT >= 28 && insets.getDisplayCutout() != null) {
            android.view.DisplayCutout display = insets.getDisplayCutout();
            top = Math.max(top, display.getSafeInsetTop());
            if (Build.VERSION.SDK_INT >= 29) {
                Rect topRect = display.getBoundingRectTop();
                if (!topRect.isEmpty()) cutout = topRect;
            }
            if (cutout == null && display.getSafeInsetTop() > 0) {
                for (Rect rect : display.getBoundingRects()) {
                    if (!rect.isEmpty() && rect.top <= Math.max(top, 24) && rect.bottom <= top + 4) {
                        cutout = rect;
                        break;
                    }
                }
            }
        }
        lastLeftInset = left;
        lastRightInset = right;
        view.setPadding(left, 0, right, imeOverlay ? lastNavBottom : Math.max(lastNavBottom, lastImeBottom));
        if (imeOverlay && !imeAnimating) publishImeInsets(true, false);
        String script = displayScript(cutout, top, getResources().getDisplayMetrics().density, left);
        if (!script.equals(displayScript)) {
            displayScript = script;
            if (onLocalPage()) web.evaluateJavascript(script, null);
        }
        // The host handles bottom insets in both modes. Leave the top available to WebView.
        if (Build.VERSION.SDK_INT >= 30) {
            return new WindowInsets.Builder(insets)
                .setInsets(WindowInsets.Type.ime() | WindowInsets.Type.navigationBars(), android.graphics.Insets.NONE)
                .build();
        }
        return insets.replaceSystemWindowInsets(0, top, 0, 0);
    }

    private static String displayScript(Rect rect, int topInset, float density, int left) {
        return "window.__NAUTILUS_DISPLAY_CUTOUT__={present:" + (rect != null)
            + ",cx:" + (rect == null ? 0 : (rect.exactCenterX() - left) / density)
            + ",top:" + (rect == null ? 0 : rect.top / density)
            + ",bottom:" + (rect == null ? 0 : rect.bottom / density)
            + ",radius:" + (rect == null ? 0 : Math.min(rect.width(), rect.height()) / (2 * density)) + "};"
            + "(function(){function apply(){document.documentElement.style.setProperty('--nautilus-safe-top','"
            + (topInset / density) + "px')}if(document.documentElement)apply();"
            + "else document.addEventListener('DOMContentLoaded',apply,{once:true})})();";
    }

    private void applyPreferredDisplayModeOnce() {
        try {
            Display display = getWindowManager().getDefaultDisplay();
            if (display == null) return;
            Display.Mode active = display.getMode(), preferred = active;
            for (Display.Mode candidate : display.getSupportedModes()) {
                if (candidate.getPhysicalWidth() == active.getPhysicalWidth()
                        && candidate.getPhysicalHeight() == active.getPhysicalHeight()
                        && candidate.getRefreshRate() <= 120.5f
                        && candidate.getRefreshRate() > preferred.getRefreshRate()) {
                    preferred = candidate;
                }
            }
            if (preferred.getModeId() != active.getModeId()) {
                WindowManager.LayoutParams params = getWindow().getAttributes();
                params.preferredDisplayModeId = preferred.getModeId();
                getWindow().setAttributes(params);
            }
        } catch (Throwable ignored) {}
    }

    private void scheduleRevealWatchdog(long delayMs) {
        if (revealWatchdog != null) mainHandler.removeCallbacks(revealWatchdog);
        revealWatchdog = () -> {
            revealWatchdog = null;
            if (!firstContentRevealed && web != null && (retryLaunch == null || retryLaunch.getVisibility() != View.VISIBLE)) {
                revealFirstContent();
            }
        };
        mainHandler.postDelayed(revealWatchdog, delayMs);
    }

    private void dismissSplashOverlay(boolean instant) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return;
        Object raw = heldSplashView;
        heldSplashView = null;
        if (!(raw instanceof android.window.SplashScreenView)) return;
        android.window.SplashScreenView splash = (android.window.SplashScreenView) raw;
        if (instant || !ValueAnimator.areAnimatorsEnabled()) {
            try { splash.remove(); } catch (Throwable ignored) {}
            return;
        }
        splash.animate().alpha(0f).setDuration(90L).withEndAction(() -> {
            try { splash.remove(); } catch (Throwable ignored) {}
        }).start();
    }

    private void onWebVisualReady(String stage) {
        if (isFinishing() || isDestroyed() || firstContentRevealed || web == null) return;
        LocalRuntimeService.recordHostTime(stage, SystemClock.elapsedRealtime() - launchStartedMs);
        scheduleRevealWatchdog(250);
        final WebView target = web;
        target.postVisualStateCallback(2, new WebView.VisualStateCallback() {
            @Override public void onComplete(long id) {
                if (target == web && !isFinishing() && !isDestroyed()) {
                    revealFirstContent();
                }
            }
        });
    }

    private void revealFirstContent() {
        if (documentFailed || awaitingRecoveryPage || hostProblem != null || firstContentRevealed || isFinishing() || isDestroyed()) return;
        firstContentRevealed = true;
        if (revealWatchdog != null) {
            mainHandler.removeCallbacks(revealWatchdog);
            revealWatchdog = null;
        }
        if (maskOrbit != null) { maskOrbit.stop(); maskOrbit = null; }
        if (launchMask != null && launchMask.getParent() == root) root.removeView(launchMask);
        if (retryLaunch == null || retryLaunch.getVisibility() != View.VISIBLE) {
            if (orbit != null) orbit.stop();
            if (launchPanel != null && launchPanel.getParent() == root) root.removeView(launchPanel);
        }
        dismissSplashOverlay(false);
        LocalRuntimeService.recordHostTime("first-reveal", SystemClock.elapsedRealtime() - launchStartedMs);
    }

    private void startRenderer() {
        if (rendererStarting || isFinishing() || isDestroyed()) return;
        rendererStarting = true;
        java.util.concurrent.Executor executor = task -> inventoryWorker.execute(() -> {
            try { task.run(); }
            catch (RuntimeException | LinkageError failure) {
                runOnUiThread(() -> {
                    if (!isFinishing() && !isDestroyed()) launchError("本机页面暂时无法打开。");
                });
            }
        });
        WebViewCompat.startUpWebView(getApplicationContext(), new WebViewStartUpConfig.Builder(executor).build(), result -> {
            if (isFinishing() || isDestroyed() || hostProblem != null) return;
            rendererReady = true;
            LocalRuntimeService.recordHostTime("webview-startup", SystemClock.elapsedRealtime() - launchStartedMs);
            Runnable action = waitingForRenderer;
            waitingForRenderer = null;
            if (action != null) action.run();
            else maybeOpenFastWebView();
        });
    }

    private void maybeOpenFastWebView() {
        if (isFinishing() || isDestroyed() || hostProblem != null) return;
        if (web != null || !gatewayChecked || !rendererReady || !canFastBoot || gatewayOrigin == null) return;
        String existing = CookieManager.getInstance().getCookie(gatewayOrigin);
        String remembered = getSharedPreferences("home-access", MODE_PRIVATE).getString("sessionHash", "");
        if (remembered.isEmpty() || !remembered.equals(homeSessionHash(existing))) {
            // Without a persisted session cookie (e.g. first open before Python issues one),
            // wait cleanly for Python instead of flashing an unauthenticated screen and reloading.
            showLaunch();
            return;
        }
        try {
            open(gatewayOrigin, null);
        } catch (RuntimeException | LinkageError failure) {
            launchError("本机页面暂时无法打开。");
        }
    }

    private void whenRendererReady(Runnable action) {
        if (isFinishing() || isDestroyed() || hostProblem != null) return;
        if (rendererReady) action.run();
        else { waitingForRenderer = action; startRenderer(); }
    }

    private void startLocalRuntime() {
        replies = new Messenger(new Handler(Looper.getMainLooper(), message -> {
            if (isFinishing() || isDestroyed()) return true;
            if (message.what == 4) { advanceLaunch(message.arg1 == 1 ? "启动运行环境" : "加载学习服务"); return true; }
            if (message.what == 2) { acceptSession(message.getData()); return true; }
            if (message.what == 5) { acceptProfileSwitch(message.getData()); return true; }
            if (message.what == 3) { acceptImport(message.getData()); return true; }
            if (startRequest == null || !startRequest.equals(message.getData().getString("requestId"))) return true;
            startRequest = null;
            try {
                if (message.getData().containsKey("error")) {
                    runtimeFailed();
                } else {
                    JSONObject launch = new JSONObject(message.getData().getString("launch"));
                    String origin = launch.getString("origin");
                    String cookie = launch.getString("cookie");
                    pythonAttached = true;
                    if (web == null || documentFailed || !origin.equals(localOrigin)
                            || (recoveryAttempts > 0 && !onLocalPage())) {
                        awaitingRecoveryPage = recoveryAttempts > 0 || documentFailed;
                        if (awaitingRecoveryPage) showRecoveryPanel();
                        whenRendererReady(() -> {
                            try { open(origin, cookie); }
                            catch (RuntimeException | LinkageError failure) { runtimeFailed(); return; }
                            if (!launch.isNull("notice")) Toast.makeText(this, launch.optString("notice"), Toast.LENGTH_LONG).show();
                        });
                    } else {
                        onPythonAttachedToLiveWebView(origin, cookie, launch.isNull("notice") ? null : launch.optString("notice"));
                        if (recoveryAttempts > 0) finishRecovery();
                    }
                }
            } catch (Exception error) {
                runtimeFailed();
            }
            return true;
        }));
        connection = new ServiceConnection() {
            @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                mainHandler.removeCallbacks(retryRuntime);
                runtime = new Messenger(binder);
                requestRuntime();
            }
            @Override public void onBindingDied(ComponentName name) { onServiceDisconnected(name); }

            @Override public void onServiceDisconnected(ComponentName name) {
                runtime = null;
                if (profileRequest != null || importRequest != null) {
                    // The identity or imported data may already have changed.
                    // Reopen with the active host's cookie after reconnection.
                    profileRequest = null;
                    importRequest = null;
                    documentFailed = true;
                    showRecoveryPanel();
                }
                runtimeFailed();
            }
        };

        legacyState = new LegacyBrowserState(this);
        legacyState.preserve(this::whenRendererReady, savedState -> {
            if (isFinishing() || isDestroyed()) return;
            if (!savedState) { launchError("旧草稿暂时无法保存，请重新打开应用重试。"); return; }
            canBindRuntime = true;
            bindRuntime();
        });
    }

    private void bindRuntime() {
        if (bound) {
            try { unbindService(connection); } catch (IllegalArgumentException alreadyUnbound) { }
            bound = false;
        }
        bound = bindService(new Intent(this, LocalRuntimeService.class), connection, BIND_AUTO_CREATE);
        if (!bound) runtimeFailed();
    }

    private void requestRuntime() {
        if (startRequest != null || isFinishing() || isDestroyed() || hostProblem != null) return;
        startRequest = UUID.randomUUID().toString();
        Message request = Message.obtain(null, 1);
        request.replyTo = replies;
        Bundle data = new Bundle();
        data.putString("requestId", startRequest);
        data.putLong("launchEpoch", launchStartedMs);
        request.setData(data);
        try {
            runtime.send(request);
        } catch (android.os.RemoteException disconnected) {
            runtime = null;
            runtimeFailed();
        }
    }

    private void showRecoveryPanel() {
        showLaunch();
        if (launchPanel.getParent() == null) root.addView(launchPanel, new FrameLayout.LayoutParams(-1, -1));
        launchPanel.setBackgroundColor(canvasColor());
        launchPanel.setClickable(true);
        launchPanel.bringToFront();
        launchText.setText("学海无涯");
        launchText.setTextColor(night ? Color.WHITE : 0xff20303b);
        launchPhase.setText("正在重新连接");
        launchPhase.setTextColor(night ? 0xffb6c9d6 : 0xff596e7c);
        launchPhase.setVisibility(View.VISIBLE);
        retryLaunch.setVisibility(View.GONE);
    }

    private void restartAfterError() {
        // Repeat legacy draft preservation / renderer startup if either prerequisite failed.
        if (!canBindRuntime || !rendererReady) { recreate(); return; }
        hostProblem = null;
        recoveryAttempts = 0;
        showRecoveryPanel();
        scheduleRecovery();
    }

    private void finishRecovery() {
        mainHandler.removeCallbacks(recoveryTimeout);
        mainHandler.removeCallbacks(retryRuntime);
        awaitingRecoveryPage = false;
        recoveryAttempts = 0;
        if (firstContentRevealed && launchPanel != null) root.removeView(launchPanel);
    }

    private void runtimeFailed() {
        nativeRoom.invalidate();
        startRequest = null;
        pythonAttached = false;
        if (awaitingRecoveryPage) documentFailed = true;
        awaitingRecoveryPage = false;
        mainHandler.removeCallbacks(recoveryTimeout);
        scheduleRecovery();
    }

    private void scheduleRecovery() {
        if (isFinishing() || isDestroyed() || hostProblem != null || !canBindRuntime) return;
        if (!voiceHostStarted && hasPausedOnce) return;
        if (recoveryAttempts >= 3) {
            launchError("本机服务暂时无法连接。");
            return;
        }
        mainHandler.removeCallbacks(retryRuntime);
        mainHandler.postDelayed(retryRuntime, 250L << recoveryAttempts);
    }

    private void retryRuntime() {
        if (isFinishing() || isDestroyed() || hostProblem != null || !voiceHostStarted || startRequest != null) return;
        recoveryAttempts++;
        // Python allows up to 120s for a first install or a large data upgrade.
        mainHandler.removeCallbacks(recoveryTimeout);
        mainHandler.postDelayed(recoveryTimeout, 130000);
        if (runtime == null || !runtime.getBinder().isBinderAlive()) {
            runtime = null;
            bindRuntime();
        } else {
            requestRuntime();
        }
    }

    private void checkResumedRuntime() {
        if (hostProblem != null) { restartAfterError(); return; }
        if (!canBindRuntime || checkingHealth || startRequest != null || awaitingRecoveryPage
                || profileRequest != null || importRequest != null) return;
        if (getPackageName().equals("com.nautilus.pythonprobe")) {
            if (runtime == null || documentFailed || web == null) scheduleRecovery();
            return;
        }
        checkingHealth = true;
        startupWorker.execute(() -> {
            String origin = null;
            boolean healthy = false;
            try {
                origin = LocalRuntimeService.ensureGateway(getApplicationContext());
                healthy = !LocalRuntimeService.needsRecovery() && LocalRuntimeService.isBackendLoopbackAlive();
            } catch (IOException unavailable) { /* Retry through the bound service. */ }
            final String liveOrigin = origin;
            final boolean backendAlive = healthy;
            runOnUiThread(() -> {
                checkingHealth = false;
                if (isFinishing() || isDestroyed() || !voiceHostStarted || startRequest != null
                        || awaitingRecoveryPage || profileRequest != null || importRequest != null) return;
                if (hostProblem != null) return;
                if (liveOrigin == null || !liveOrigin.equals(localOrigin) || !onLocalPage() || documentFailed) {
                    documentFailed = true;
                    showRecoveryPanel();
                }
                if (documentFailed || runtime == null || !pythonAttached || !backendAlive) scheduleRecovery();
            });
        });
    }

    private void onPythonAttachedToLiveWebView(String origin, String cookie, String notice) {
        if (web == null || !origin.equals(localOrigin)) return;
        if (!hadCookieAtOpen && cookie != null && !cookie.isEmpty()) {
            WebView target = web;
            final long epoch = nativeRoom.getBindingEpoch();
            CookieManager.getInstance().setCookie(origin, cookie, accepted -> {
                if (isFinishing() || isDestroyed() || web != target || documentFailed) return;
                if (accepted) {
                    hadCookieAtOpen = true;
                    rememberHomeSession(cookie);
                    if (epoch == nativeRoom.getBindingEpoch()) nativeSessionReady();
                    CookieManager.getInstance().flush();
                }
                deliverClientInventory();
                web.reload();
            });
        } else {
            nativeSessionReady();
            deliverClientInventory();
            web.evaluateJavascript("window.dispatchEvent(new Event('nautilus:runtime-ready'))", null);
        }
        if (notice != null && !notice.isEmpty()) Toast.makeText(this, notice, Toast.LENGTH_LONG).show();
    }

    private void deliverClientInventory() {
        if (web == null || profileRequest != null || !pythonAttached || isFinishing() || isDestroyed()) return;
        try {
            WebView source = web;
            source.evaluateJavascript(SyncPlatform.inventoryScript(LocalAppActivity.this), snapshot -> {
                if (source == web && profileRequest == null && !isFinishing() && !isDestroyed()) inventoryWorker.execute(() -> LocalRuntimeService.acceptInventory(snapshot));
            });
        } catch (IOException error) {
            inventoryWorker.execute(() -> LocalRuntimeService.acceptInventory("null"));
        }
    }

    private void open(String origin, String cookie) {
        nativeRoom.invalidate();
        final long epoch = nativeRoom.getBindingEpoch();
        documentFailed = false;
        localOrigin = origin;
        advanceLaunch("打开学习首页");
        if (web != null) { root.removeView(web); web.destroy(); }
        if (exports != null) exports.close();
        exports = new FileExport(this, origin);
        web = new WebView(this);
        web.setBackgroundColor(canvasColor());
        WebView.setWebContentsDebuggingEnabled((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        boolean isolatedWidgets = WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT);
        TrustedHostBridge trusted = isolatedWidgets ? new TrustedHostBridge(web) : null;
        VoiceBridge legacyVoice = isolatedWidgets ? null : new VoiceBridge(web);
        if (trusted != null) {
            web.addJavascriptInterface(trusted, "NautilusHost");
            WebViewCompat.addDocumentStartJavaScript(web, trusted.bootstrap(), Collections.singleton(origin));
            WebViewCompat.addDocumentStartJavaScript(web,
                "if(window.top!==window){['RTCPeerConnection','webkitRTCPeerConnection'].forEach(function(k){try{Object.defineProperty(window,k,{value:undefined,configurable:false});}catch(e){}});}",
                Collections.singleton("*"));
        } else {
            web.addJavascriptInterface(new DeviceDraftStore(getApplicationContext()), "NautilusDrafts");
            web.addJavascriptInterface(new VaultPicker(), "NautilusVault");
            web.addJavascriptInterface(new SessionEntry(), "NautilusSession");
            web.addJavascriptInterface(new ThemeEntry(), "NautilusTheme");
            web.addJavascriptInterface(new ImeEntry(web), "NautilusIme");
            web.addJavascriptInterface(new ExportEntry(), "NautilusFiles");
            web.addJavascriptInterface(new ClockEntry(), "NautilusClock");
            web.addJavascriptInterface(legacyVoice, "NautilusVoiceHost");
        }
        web.setDownloadListener((url, userAgent, disposition, mime, length) -> {
            if (onLocalPage()) exports.download(url, disposition, mime);
        });
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(true);
        web.getSettings().setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.getSettings().setUserAgentString(
            web.getSettings().getUserAgentString() + " NautilusAndroid/10 NautilusLocal/1 NautilusGenerative/" + (isolatedWidgets ? "1" : "0"));
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new WebViewClient() {
            @Override public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
                if (view != web) return;
                voiceInput.cancel();
                setImeOverlay(false);
            }

            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (view != web || !request.isForMainFrame() || !trustedDocument(request.getUrl().toString())
                        || !"127.0.0.1".equals(request.getUrl().getHost())) return;
                int code = error.getErrorCode();
                if (code != ERROR_CONNECT && code != ERROR_HOST_LOOKUP && code != ERROR_IO && code != ERROR_TIMEOUT) return;
                if (hostProblem != null || documentFailed) return;
                documentFailed = true;
                awaitingRecoveryPage = false;
                showRecoveryPanel();
                if (startRequest == null) scheduleRecovery();
            }

            @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                if (view == web) {
                    nativeRoom.invalidate();
                    web = null;
                    root.removeView(view);
                    view.destroy();
                    documentFailed = true;
                    awaitingRecoveryPage = false;
                    if (!isFinishing() && !isDestroyed() && hostProblem == null) {
                        showRecoveryPanel();
                        if (startRequest == null) scheduleRecovery();
                    }
                }
                return true;
            }

            @Override public void onPageFinished(WebView view, String url) {
                if (isFinishing() || isDestroyed()) return;
                Uri uri = Uri.parse(url);
                if (!origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return;
                if (view != web || documentFailed || hostProblem != null) return;
                if (awaitingRecoveryPage) finishRecovery();
                // The new document may already have opted in during startup.
                pushedImeInset = pushedImeSettled = -1f;
                publishImeInsets(!imeAnimating || !imeOverlay, false);
                view.evaluateJavascript(displayScript, null);
                if (legacyVoice != null && onLocalPage()) view.evaluateJavascript(legacyVoice.legacyBootstrap(origin), null);
                LocalRuntimeService.recordHostTime("page-finished", SystemClock.elapsedRealtime() - launchStartedMs);
                // Keep splash/launch mask up until JS reports home-visual-ready / app-visual-ready;
                // tighten fallback timer so non-home or error pages always reveal promptly.
                if (!firstContentRevealed) scheduleRevealWatchdog(750);
                if (pythonAttached) deliverClientInventory();
            }

            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if ("POST".equals(request.getMethod()) && "/api/auth/logout".equals(uri.getPath())
                        && origin.equals(uri.getScheme() + "://" + uri.getAuthority())) {
                    runOnUiThread(() -> { if (web == view) nativeRoom.invalidate(); });
                }
                if (request.isForMainFrame() || !"GET".equals(request.getMethod())
                        || !origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return null;
                String path = uri.getEncodedPath();
                if (path == null || path.contains("..") || !path.matches("/(?:assets/[A-Za-z0-9_.-]+\\.(?:js|css|woff2?|ttf|svg|png|webp)|home/[A-Za-z0-9_.-]+\\.(?:png|webp|woff2)|model-icons/[A-Za-z0-9_.-]+\\.(?:svg|png|webp)|favicon\\.svg)")) {
                    return null;
                }
                String ext = path.substring(path.lastIndexOf('.') + 1);
                String mime = ext.equals("js") ? "application/javascript"
                    : ext.equals("css") ? "text/css"
                    : ext.equals("png") ? "image/png"
                    : ext.equals("webp") ? "image/webp"
                    : ext.equals("svg") ? "image/svg+xml"
                    : "font/" + ext;
                try {
                    return new WebResourceResponse(mime, null, 200, "OK",
                        Collections.singletonMap("Cache-Control", path.startsWith("/assets/") ? "public, max-age=31536000, immutable" : "no-cache"),
                        getAssets().open("web" + path));
                } catch (IOException unavailable) {
                    return null;
                }
            }

            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (!request.isForMainFrame()) return true;
                Uri uri = request.getUrl();
                if (origin.equals(uri.getScheme() + "://" + uri.getAuthority())) return false;
                if (request.isForMainFrame() && request.hasGesture()
                        && ("https".equals(uri.getScheme()) || "http".equals(uri.getScheme()))) {
                    try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); }
                    catch (ActivityNotFoundException ignored) { Toast.makeText(LocalAppActivity.this, "无法打开链接", Toast.LENGTH_SHORT).show(); }
                }
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public boolean onJsAlert(WebView view, String url, String message, JsResult result) {
                if (!trustedDocument(url)) { result.cancel(); return true; }
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsConfirm(WebView view, String url, String message, JsResult result) {
                if (!trustedDocument(url)) { result.cancel(); return true; }
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm())
                    .setNegativeButton("取消", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public boolean onJsPrompt(WebView view, String url, String message, String value, JsPromptResult result) {
                if (!trustedDocument(url)) { result.cancel(); return true; }
                EditText input = new EditText(LocalAppActivity.this);
                input.setText(value);
                new android.app.AlertDialog.Builder(LocalAppActivity.this).setMessage(message).setView(input)
                    .setPositiveButton("确定", (dialog, which) -> result.confirm(input.getText().toString()))
                    .setNegativeButton("取消", (dialog, which) -> result.cancel())
                    .setOnCancelListener(dialog -> result.cancel()).show();
                return true;
            }
            @Override public void onPermissionRequest(android.webkit.PermissionRequest request) {
                if (!trustedDocument(request.getOrigin().toString()) || !onLocalPage()
                        || !java.util.Arrays.asList(request.getResources()).contains(android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE)) {
                    request.deny();
                    return;
                }
                if (checkSelfPermission(android.Manifest.permission.CAMERA) == android.content.pm.PackageManager.PERMISSION_GRANTED) {
                    request.grant(new String[]{android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE});
                    return;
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
                catch (ActivityNotFoundException e) {
                    files.onReceiveValue(null);
                    files = null;
                    Toast.makeText(LocalAppActivity.this, "无法打开文件选择器", Toast.LENGTH_SHORT).show();
                }
                return true;
            }
        });
        root.addView(web, 0, new FrameLayout.LayoutParams(-1, -1));
        if (cookie != null && !cookie.isEmpty()) {
            WebView target = web;
            hadCookieAtOpen = true;
            CookieManager.getInstance().setCookie(origin, cookie, accepted -> {
                if (isFinishing() || isDestroyed() || web != target) return;
                if (!accepted) { launchError("本机服务暂时无法授权。"); return; }
                CookieManager.getInstance().flush();
                rememberHomeSession(cookie);
                if (epoch == nativeRoom.getBindingEpoch()) nativeSessionReady();
                web.loadUrl(entryUrl(origin));
            });
        } else {
            String existing = CookieManager.getInstance().getCookie(origin);
            hadCookieAtOpen = existing != null && existing.contains("nautilus_session=");
            if (hadCookieAtOpen) nativeSessionReady();
            web.loadUrl(entryUrl(origin));
        }
    }

    private void rememberHomeSession(String cookie) {
        String hash = homeSessionHash(cookie);
        if (!hash.isEmpty()) getSharedPreferences("home-access", MODE_PRIVATE).edit().putString("sessionHash", hash).apply();
    }

    private static String homeSessionHash(String cookies) {
        if (cookies == null) return "";
        for (String item : cookies.split(";")) {
            String pair = item.trim();
            if (!pair.startsWith("nautilus_session=")) continue;
            String value = pair.substring("nautilus_session=".length());
            if (value.isEmpty()) return "";
            try {
                byte[] digest = java.security.MessageDigest.getInstance("SHA-256")
                    .digest(value.getBytes(java.nio.charset.StandardCharsets.UTF_8));
                StringBuilder hex = new StringBuilder(64);
                for (byte b : digest) hex.append(Character.forDigit((b >>> 4) & 15, 16)).append(Character.forDigit(b & 15, 16));
                return hex.toString();
            } catch (java.security.NoSuchAlgorithmException impossible) { throw new IllegalStateException(impossible); }
        }
        return "";
    }

    private String entryUrl(String origin) {
        try {
            long updated = getPackageManager().getPackageInfo(getPackageName(), 0).lastUpdateTime;
            return origin + "/?ui_build=" + updated;
        } catch (android.content.pm.PackageManager.NameNotFoundException e) {
            throw new IllegalStateException(e);
        }
    }

    private boolean trustedDocument(String url) {
        if (url == null || localOrigin == null || documentFailed) return false;
        Uri uri = Uri.parse(url);
        return localOrigin.equals(uri.getScheme() + "://" + uri.getAuthority());
    }

    private final class ImeEntry {
        private final WebView source;
        ImeEntry(WebView source) { this.source = source; }
        @JavascriptInterface public void setOverlay(boolean enabled) {
            runOnUiThread(() -> {
                if (source == web && !isDestroyed() && onLocalPage() && imeOverlay != enabled) {
                    setImeOverlay(enabled);
                }
            });
        }
    }

    private class VoiceBridge {
        final WebView boundView;
        final String capability = UUID.randomUUID().toString();

        VoiceBridge(WebView view) { boundView = view; }

        @JavascriptInterface public void voiceCommand(String token, String action) {
            if (!capability.equals(token) || action == null) return;
            runOnUiThread(() -> {
                if ((nativeRoom != null && nativeRoom.getVisible()) || boundView != web || !voiceHostStarted || isDestroyed() || !onLocalPage()) return;
                switch (action) {
                    case "start": voiceInput.start(); break;
                    case "stop": voiceInput.stop(); break;
                    case "cancel": voiceInput.cancel(); break;
                    case "openSettings": voiceInput.openSettings(); break;
                }
            });
        }

        @JavascriptInterface public void openNativeRoom(String token, String json, float alpha, float blur) {
            if (!capability.equals(token) || json == null) return;
            runOnUiThread(() -> {
                if (boundView == web && onLocalPage() && !isDestroyed() && !isFinishing())
                    nativeRoom.open(boundView, json, alpha, blur);
            });
        }

        @JavascriptInterface public boolean nativeRoomReady(String token) {
            return capability.equals(token) && nativeRoom.getSession().getValue().getOwnerId() != null;
        }

        String roomApi() {
            return "{get available(){return native.nativeRoomReady(cap)},open:function(json){var s=getComputedStyle(document.documentElement);"
                + "native.openNativeRoom(cap,typeof json==='string'?json:JSON.stringify(json||{}),"
                + "parseFloat(s.getPropertyValue('--glass-alpha')||'0.22'),parseFloat(s.getPropertyValue('--glass-blur'))||9)}}";
        }

        String voiceApi() {
            return "{available:true,start:function(){native.voiceCommand(cap,'start')},"
                + "stop:function(){native.voiceCommand(cap,'stop')},cancel:function(){native.voiceCommand(cap,'cancel')},"
                + "openSettings:function(){native.voiceCommand(cap,'openSettings')}}";
        }

        String legacyBootstrap(String origin) {
            return "(function(){if(window.top!==window||location.origin!==" + JSONObject.quote(origin)
                + "||window.NautilusVoice)return;var native=window.NautilusVoiceHost,cap=" + JSONObject.quote(capability)
                + ";Object.defineProperty(window,'NautilusNativeRoom',{value:Object.freeze(" + roomApi() + ")});"
                + "Object.defineProperty(window,'NautilusVoice',{value:Object.freeze(" + voiceApi() + ")});})();";
        }
    }

    private final class TrustedHostBridge extends VoiceBridge {
        private final DeviceDraftStore drafts = new DeviceDraftStore(getApplicationContext());
        private final VaultPicker vault = new VaultPicker();
        private final SessionEntry session = new SessionEntry();
        private final ExportEntry exporter = new ExportEntry();
        private final ClockEntry clock = new ClockEntry();
        private final ThemeEntry theme = new ThemeEntry();
        private final ImeEntry ime;
        private long fileGesture;

        TrustedHostBridge(WebView view) {
            super(view);
            ime = new ImeEntry(view);
        }
        private boolean allowed(String token) { return boundView == web && capability.equals(token); }
        @JavascriptInterface public String readDraft(String token, String key) { return allowed(token) ? drafts.read(key) : null; }
        @JavascriptInterface public boolean writeDraft(String token, String key, String value) { return allowed(token) && drafts.write(key, value); }
        @JavascriptInterface public boolean chooseVault(String token, String request) { return allowed(token) && vault.choose(request); }
        @JavascriptInterface public boolean enterSession(String token, String request) { return allowed(token) && session.enter(request); }
        @JavascriptInterface public boolean restartForImport(String token, String request) { return allowed(token) && session.restartForImport(request); }
        @JavascriptInterface public void setTheme(String token, String mode) { if (allowed(token)) theme.setTheme(mode); }
        @JavascriptInterface public void setImeOverlay(String token, boolean enabled) {
            if (allowed(token)) ime.setOverlay(enabled);
        }
        @JavascriptInterface public void restartForProfile(String token, String id) { if (allowed(token)) session.restartForProfile(id); }
        @JavascriptInterface public void saveJson(String token, String name, String content) { if (allowed(token)) exporter.saveJson(name, content); }
        @JavascriptInterface public boolean saveImage(String token, String name, String mime, String content) {
            return allowed(token) && exporter.exportImage(name, mime, content, true);
        }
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
        @JavascriptInterface public void startupMark(String token, String stage) {
            if (!allowed(token) || stage == null) return;
            if ("home-data-ready".equals(stage) || "home-refresh-ready".equals(stage)) {
                LocalRuntimeService.recordHostTime(stage, SystemClock.elapsedRealtime() - launchStartedMs);
            } else if ("home-visual-ready".equals(stage) || "app-visual-ready".equals(stage)) {
                runOnUiThread(() -> onWebVisualReady(stage));
            }
        }
        @JavascriptInterface public synchronized void armFilePicker(String token) { if (allowed(token)) fileGesture = SystemClock.elapsedRealtime(); }
        synchronized boolean consumeFileGesture() {
            long saved = fileGesture;
            fileGesture = 0;
            return saved > 0 && SystemClock.elapsedRealtime() - saved < 1500;
        }
        String bootstrap() {
            return "(function(){if(window.top!==window)return;var native=window.NautilusHost,cap=" + JSONObject.quote(capability) + ";"
                + displayScript
                + "function expose(name,value){Object.defineProperty(window,name,{value:Object.freeze(value),configurable:false});}"
                + "expose('NautilusNativeRoom'," + roomApi() + ");"
                + "expose('NautilusVoice'," + voiceApi() + ");"
                + "expose('NautilusDrafts',{read:function(k){return native.readDraft(cap,k)},write:function(k,v){return native.writeDraft(cap,k,v)}});"
                + "expose('NautilusVault',{choose:function(r){return native.chooseVault(cap,r)}});"
                + "expose('NautilusSession',{enter:function(r){return native.enterSession(cap,r)},restartForImport:function(r){return native.restartForImport(cap,r)},restartForProfile:function(id){native.restartForProfile(cap,id)}});"
                + "expose('NautilusTheme',{setTheme:function(m){native.setTheme(cap,m)}});"
                + "expose('NautilusIme',{setOverlay:function(enabled){native.setImeOverlay(cap,Boolean(enabled))}});"
                + "expose('NautilusProviderShare',{send:function(c){if(navigator.userActivation.isActive)native.shareProvider(cap,c)}});"
                + "expose('NautilusFiles',{saveJson:function(n,c){native.saveJson(cap,n,c)},saveImage:function(n,m,c){return native.saveImage(cap,n,m,c)}});"
                + "expose('NautilusClock',{tick:function(){native.tick(cap)},notifications:function(){native.notifications(cap)}});"
                + "expose('NautilusStartup',{mark:function(s){native.startupMark(cap,s)}});"
                + "var last=0;document.addEventListener('click',function(e){if(e.isTrusted)last=performance.now();"
                + "if(e.target instanceof HTMLInputElement&&e.target.type==='file'&&(e.isTrusted||performance.now()-last<1000))native.armFilePicker(cap);},true);"
                + "})();";
        }
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code == NativeVoiceInput.REQUEST_MIC) {
            if (!onLocalPage()) voiceInput.cancel();
            voiceInput.onPermission(permissions.length > 0 && android.Manifest.permission.RECORD_AUDIO.equals(permissions[0])
                && grants.length > 0 && grants[0] == android.content.pm.PackageManager.PERMISSION_GRANTED);
            return;
        }
        if (code != 54 || pendingCamera == null) return;
        android.webkit.PermissionRequest request = pendingCamera;
        pendingCamera = null;
        if (grants.length > 0 && grants[0] == android.content.pm.PackageManager.PERMISSION_GRANTED
                && trustedDocument(request.getOrigin().toString()) && web != null && trustedDocument(web.getUrl())) {
            request.grant(new String[]{android.webkit.PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        } else request.deny();
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == NativeVoiceInput.REQUEST_SPEECH) {
            if (!onLocalPage()) voiceInput.cancel();
            voiceInput.onActivityResult(result, data);
            return;
        }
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
        return web != null && trustedDocument(web.getUrl());
    }

    private synchronized void acceptSession(Bundle data) {
        String token = data.getString("requestId");
        if (token == null || !token.equals(sessionRequest)) return;
        try {
            if (data.containsKey("error") || !onLocalPage()) throw new IllegalStateException();
            JSONObject launch = new JSONObject(data.getString("launch"));
            if (!localOrigin.equals(launch.getString("origin"))) throw new SecurityException();
            CookieManager.getInstance().setCookie(localOrigin, launch.getString("cookie"), accepted -> {
                if (accepted) rememberHomeSession(launch.optString("cookie"));
                CookieManager.getInstance().flush();
                finishSessionEntry(token, accepted);
            });
        } catch (Exception failure) { finishSessionEntry(token, false); }
    }

    private synchronized void finishSessionEntry(String token, boolean ready) {
        if (!token.equals(sessionRequest)) return;
        sessionRequest = null;
        if (ready) nativeSessionReady();
        if (isFinishing() || isDestroyed() || !onLocalPage()) return;
        try {
            JSONObject detail = new JSONObject().put("requestId", token).put("ready", ready);
            web.evaluateJavascript("window.dispatchEvent(new CustomEvent('nautilus-session-ready',{detail:" + detail + "}))", null);
        } catch (Exception ignored) { /* No session credential is exposed to JavaScript. */ }
    }

    private final class ExportEntry {
        @JavascriptInterface public boolean saveImage(String name, String mime, String content) {
            return exportImage(name, mime, content, false);
        }
        boolean exportImage(String name, String mime, String content, boolean direct) {
            if (name == null || !FileExport.acceptsImage(mime, content)) return false;
            runOnUiThread(() -> { if (onLocalPage() && exports != null) exports.image(name, mime, content, direct); });
            return true;
        }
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

    private void acceptProfileSwitch(Bundle data) {
        if (profileRequest == null || !profileRequest.equals(data.getString("requestId"))) return;
        profileRequest = null;
        try {
            if (data.containsKey("error")) throw new IllegalStateException();
            JSONObject launch = new JSONObject(data.getString("launch"));
            pythonAttached = true;
            // open installs the returned cookie and remembers its hash before loading the new page.
            open(launch.getString("origin"), launch.getString("cookie"));
            if (!launch.isNull("notice")) Toast.makeText(this, launch.getString("notice"), Toast.LENGTH_LONG).show();
        } catch (Exception error) { profileSwitchFailed(); }
    }

    private void profileSwitchFailed() {
        if (onLocalPage()) web.evaluateJavascript("window.dispatchEvent(new Event('nautilus-profile-restart-failed'))", null);
        Toast.makeText(this, "无法切换用户，请重新打开应用后重试。", Toast.LENGTH_LONG).show();
    }

    private final class SessionEntry {
        @JavascriptInterface public void restartForProfile(String id) {
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed() || !onLocalPage()) return;
                if (profileRequest != null) return;
                if (runtime == null || id == null || !id.matches("[A-Za-z0-9_-]{1,64}")) {
                    profileSwitchFailed();
                    return;
                }
                nativeRoom.invalidate();
                profileRequest = UUID.randomUUID().toString();
                try {
                    Message request = Message.obtain(null, 5);
                    request.replyTo = replies;
                    Bundle data = new Bundle();
                    data.putString("requestId", profileRequest);
                    data.putString("profileId", id);
                    request.setData(data);
                    runtime.send(request);
                } catch (Exception failed) {
                    profileRequest = null;
                    profileSwitchFailed();
                }
            });
        }

        @JavascriptInterface public boolean restartForImport(String token) {
            synchronized (LocalAppActivity.this) {
                if (token == null || !token.matches("[a-f0-9]{32}") || importRequest != null || isFinishing() || isDestroyed()) return false;
                importRequest = token;
            }
            runOnUiThread(() -> {
                try {
                    if (runtime == null || !onLocalPage()) throw new IllegalStateException();
                    nativeRoom.invalidate();
                    Message request = Message.obtain(null, 3);
                    request.replyTo = replies;
                    Bundle data = new Bundle();
                    data.putString("requestId", token);
                    request.setData(data);
                    runtime.send(request);
                } catch (Exception error) {
                    importRequest = null;
                    Toast.makeText(LocalAppActivity.this, "无法重新打开，请退出应用后重试。", Toast.LENGTH_LONG).show();
                }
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
                    nativeRoom.invalidate();
                    Message request = Message.obtain(null, 2);
                    request.replyTo = replies;
                    Bundle data = new Bundle();
                    data.putString("requestId", token);
                    request.setData(data);
                    runtime.send(request);
                } catch (Exception failure) { finishSessionEntry(token, false); }
            });
            return true;
        }
    }

    private synchronized void finishVaultChoice(String path, String error) {
        String token = vaultRequest;
        vaultRequest = null;
        if (token == null || isFinishing() || isDestroyed() || !onLocalPage()) return;
        try {
            JSONObject detail = new JSONObject().put("requestId", token)
                .put("path", path == null ? JSONObject.NULL : path)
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

    @Override protected void onStart() {
        super.onStart();
        voiceHostStarted = true;
    }

    @Override protected void onStop() {
        voiceHostStarted = false;
        if (!voiceInput.awaitingSystemResult()) voiceInput.cancel();
        super.onStop();
    }

    @Override protected void onDestroy() {
        nativeRoom.destroy();
        mainHandler.removeCallbacks(recoveryTimeout);
        mainHandler.removeCallbacks(retryRuntime);
        voiceInput.release();
        if (legacyState != null) legacyState.close();
        if (current.get() == this) current.clear();
        if (files != null) files.onReceiveValue(null);
        if (web != null) { root.removeView(web); web.destroy(); }
        if (exports != null) exports.close();
        startupWorker.shutdown();
        harnessWorker.shutdown();
        inventoryWorker.shutdown();
        if (bound) unbindService(connection);
        if (orbit != null) orbit.stop();
        if (maskOrbit != null) { maskOrbit.stop(); maskOrbit = null; }
        if (revealWatchdog != null) {
            mainHandler.removeCallbacks(revealWatchdog);
            revealWatchdog = null;
        }
        dismissSplashOverlay(true);
        waitingForRenderer = null;
        super.onDestroy();
    }

    /** Called on the UI thread only, by the in-process study device tools. */
    public static Activity studyDeviceHost() {
        LocalAppActivity activity = current.get();
        return activity != null && !activity.isFinishing() && !activity.isDestroyed()
                && activity.hasWindowFocus() && activity.onLocalPage() ? activity : null;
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
                    if (current.get() == activity && !activity.isFinishing() && !activity.isDestroyed()) {
                        activity.inventoryWorker.execute(() -> LocalRuntimeService.deliverInventory(token, snapshot));
                    }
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
        if (hasPausedOnce) checkResumedRuntime();
        if (LocalRuntimeService.generating()) getWindow().getDecorView().post(LocalAppActivity::requestGenerationNotifications);
    }

    private void handleWebBack() {
        WebView target = web;
        target.evaluateJavascript(
            "(()=>{if(!document.dispatchEvent(new Event('nautilus:study-back',{cancelable:true})))return true;if(document.querySelector('.composer-drawer-layer:not(.is-closing)')){document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));return true;}"
            + "if(document.querySelector('.clock-veil')){window.dispatchEvent(new Event('nautilus:clock-back'));return true;}"
            + "const dialogs=[...document.querySelectorAll('[role=dialog]')].filter(e=>e.getClientRects().length);const dialog=dialogs.at(-1);"
            + "if(dialog){const branch=dialog.querySelector('[data-branch-back]');if(branch){branch.click();return true;}const close=dialog.querySelector('button[aria-label^=关闭]');if(close){close.click();return true;}}"
            + "const editor=document.querySelector('.scene-composer.is-expanded .composer-expand');if(editor){editor.click();return true;}"
            + "if(document.querySelector('.scene-detail')){window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));return true;}const back=[...document.querySelectorAll('[data-room-back]')].find(e=>e.getClientRects().length);if(back){back.click();return true;}return false;})()",
            handled -> {
                if (target != web) return;
                if (!"true".equals(handled)) {
                    if (web.canGoBack()) web.goBack();
                    else if (!isTaskRoot() || !moveTaskToBack(false)) finish();
                }
            });
    }

    @Override protected void onPause() {
        hasPausedOnce = true;
        if (web != null) CookieManager.getInstance().flush();
        super.onPause();
    }
}
