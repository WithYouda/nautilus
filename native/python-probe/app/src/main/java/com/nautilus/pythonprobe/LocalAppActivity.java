package com.nautilus.pythonprobe;

import android.Manifest;
import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.RemoteException;
import android.os.SystemClock;
import android.view.Display;
import android.view.WindowManager;
import android.widget.Toast;
import androidx.activity.ComponentActivity;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import java.lang.ref.WeakReference;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.RejectedExecutionException;
import org.json.JSONArray;
import org.json.JSONObject;

/** Android lifecycle, permissions and private service binding for the native workspace. */
public class LocalAppActivity extends ComponentActivity {
    private static volatile WeakReference<LocalAppActivity> current = new WeakReference<>(null);
    private static boolean notificationsAsked;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService background = Executors.newSingleThreadExecutor();
    private final ExecutorService inventory = Executors.newSingleThreadExecutor();
    private final Runnable retry = this::connect;
    private final Runnable timeout = this::sessionFailed;
    private boolean night, started, pausedOnce, bound, preserved, checkingHealth, authenticating;
    private int retries;
    private long launchStartedMs;
    private Messenger runtime, replies;
    private String requestId;
    private int requestKind;
    private ComposeHostBridge host;
    private LegacyBrowserState legacy;
    private NativeVoiceInput voice;

    private final ServiceConnection connection = new ServiceConnection() {
        @Override public void onServiceConnected(ComponentName name, IBinder binder) {
            if (!bound || !live()) return;
            runtime = new Messenger(binder);
            send(1, UUID.randomUUID().toString(), null);
        }
        @Override public void onServiceDisconnected(ComponentName name) {
            if (!bound || !live()) return;
            runtime = null;
            sessionFailed();
        }
        @Override public void onBindingDied(ComponentName name) { onServiceDisconnected(name); }
        @Override public void onNullBinding(ComponentName name) { onServiceDisconnected(name); }
    };

    @Override public void onCreate(Bundle saved) {
        launchStartedMs = SystemClock.elapsedRealtime();
        night = "night".equals(getSharedPreferences("nautilus-ui", MODE_PRIVATE).getString("theme", "day"));
        String themeName = night && Build.VERSION.SDK_INT >= 31 ? "LocalWorkspaceNight" : "LocalWorkspace";
        int theme = getResources().getIdentifier(themeName, "style", getPackageName());
        setTheme(theme != 0 ? theme : android.R.style.Theme_Material_Light_NoActionBar);
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
        if (Build.VERSION.SDK_INT >= 28) {
            WindowManager.LayoutParams params = getWindow().getAttributes();
            params.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
            getWindow().setAttributes(params);
        }
        if (Build.VERSION.SDK_INT >= 29) {
            getWindow().setNavigationBarContrastEnforced(false);
            getWindow().setStatusBarContrastEnforced(false);
        }
        applyPreferredDisplayModeOnce();
        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        applyWindowColors();

        voice = new NativeVoiceInput(this, event -> host.voiceEvent(event));
        host = new ComposeHostBridge(this, night);
        current = new WeakReference<>(this);

        boolean useGateway = !getPackageName().equals("com.nautilus.pythonprobe");
        boolean legacyPending = LegacyBrowserState.hasPendingMigration(this);
        if (useGateway && !legacyPending) {
            // Kick off Chaquopy + local_runtime boot immediately without waiting for bindService IPC.
            LocalRuntimeService.prewarm(getApplicationContext(), launchStartedMs);
        }
        // Start fast-boot gateway + authenticated Home snapshot prefetch in parallel BEFORE Compose mounts.
        CompletableFuture<String> prefetchedSnapshot = startFastBootPrefetch(useGateway && !legacyPending);

        host.mount(prefetchedSnapshot);
        replies = new Messenger(new Handler(Looper.getMainLooper(), this::onReply));
        // Existing remote-host installations may have drafts requiring the one-time isolated archive.
        // Its callback runs immediately when no archive is pending; ordinary launches never start a renderer.
        legacy = new LegacyBrowserState(this);
        preserveThenConnect();
    }

    private CompletableFuture<String> startFastBootPrefetch(boolean allowFastAuth) {
        CompletableFuture<String> future = new CompletableFuture<>();
        android.content.Context app = getApplicationContext();
        long startedAt = launchStartedMs;
        background.execute(() -> {
            String snapshotJson = null;
            try {
                if (allowFastAuth) {
                    String origin = LocalRuntimeService.ensureGateway(app);
                    String sealed = app.getSharedPreferences("home-access", MODE_PRIVATE).getString("sessionSealed", "");
                    String token = ProtectedCredentials.unwrapText(sealed);
                    if (token != null && !token.isEmpty()) {
                        String cookie = "nautilus_session=" + token;
                        NativeFastApi.FastBootResult fast = new NativeFastApi(app).readFastBoot(cookie);
                        if (fast != null) {
                            snapshotJson = fast.bootJson;
                            LocalRuntimeService.recordHostTime("fast-boot-ready", SystemClock.elapsedRealtime() - startedAt);
                            main.post(() -> {
                                if (live()) host.bindFastBoot(origin, cookie, fast.profileId, fast.ownerId);
                            });
                        }
                    }
                }
                if (snapshotJson == null) {
                    HomeReadModel home = HomeReadModel.read(app);
                    if (home != null) {
                        HomeReadModel.Statistics week = home.week;
                        snapshotJson = new JSONObject()
                            .put("teacher", home.teacher).put("timezone", home.timezone)
                            .put("todaySummary", home.todaySummary).put("todayTitle", home.todayTitle)
                            .put("resumeSummary", home.resumeSummary).put("teacherSummary", home.teacherSummary)
                            .put("week", new JSONObject().put("first", week.first).put("last", week.last)
                                .put("seconds", week.seconds).put("days", week.days)
                                .put("bins", new JSONArray(week.bins))
                                .put("segments", new JSONArray(week.segments)))
                            .toString();
                    }
                }
            } catch (Throwable ignored) {
                // Cold-start fallback stays silent; live binding resolves full home data.
            } finally {
                future.complete(snapshotJson);
            }
        });
        return future;
    }

    private void preserveThenConnect() {
        legacy.preserve(task -> main.post(task), ok -> {
            if (!live()) return;
            preserved = ok;
            if (ok) connect();
            else {
                host.failed();
                Toast.makeText(this, "旧草稿暂时无法保存，请重新打开应用重试。", Toast.LENGTH_LONG).show();
            }
        });
    }

    private void applyWindowColors() {
        int canvas = night ? 0xff0f1722 : Color.WHITE;
        getWindow().setBackgroundDrawable(new ColorDrawable(canvas));
        getWindow().setStatusBarColor(canvas);
        getWindow().setNavigationBarColor(canvas);
        WindowInsetsControllerCompat bars = WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        bars.setAppearanceLightStatusBars(!night);
        bars.setAppearanceLightNavigationBars(!night);
    }

    void applyNativeTheme(boolean isNight) {
        night = isNight;
        getSharedPreferences("nautilus-ui", MODE_PRIVATE).edit().putString("theme", night ? "night" : "day").apply();
        if (Build.VERSION.SDK_INT >= 31) {
            int id = getResources().getIdentifier(night ? "LocalWorkspaceNight" : "LocalWorkspace", "style", getPackageName());
            if (id != 0) getSplashScreen().setSplashScreenTheme(id);
        }
        applyWindowColors();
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

    private boolean live() { return current.get() == this && !isFinishing() && !isDestroyed(); }

    private void connect() {
        if (!live() || !preserved || authenticating || requestId != null) return;
        main.removeCallbacks(retry);
        if (runtime != null && runtime.getBinder().isBinderAlive()) {
            send(1, UUID.randomUUID().toString(), null);
            return;
        }
        unbind();
        bound = bindService(new Intent(this, LocalRuntimeService.class), connection, BIND_AUTO_CREATE);
        if (!bound) sessionFailed();
        else armTimeout();
    }

    private void unbind() {
        runtime = null;
        if (!bound) return;
        bound = false;
        unbindService(connection);
    }

    private void armTimeout() {
        main.removeCallbacks(timeout);
        // First install and large workspace upgrades are allowed 120 seconds by the runtime.
        main.postDelayed(timeout, 130000);
    }

    private boolean send(int kind, String id, String profile) {
        if (runtime == null || requestId != null) return false;
        requestId = id;
        requestKind = kind;
        Message message = Message.obtain(null, kind);
        message.replyTo = replies;
        Bundle data = new Bundle();
        data.putString("requestId", id);
        data.putLong("launchEpoch", launchStartedMs);
        if (profile != null) data.putString("profileId", profile);
        message.setData(data);
        try {
            armTimeout();
            runtime.send(message);
            return true;
        } catch (RemoteException disconnected) {
            runtime = null;
            sessionFailed();
            return false;
        }
    }

    private boolean onReply(Message reply) {
        if (!live() || requestId == null || reply.what != requestKind) return true;
        Bundle result = reply.getData();
        if (!requestId.equals(result.getString("requestId"))) return true;
        requestId = null;
        try {
            if (result.containsKey("error")) throw new IllegalStateException();
            JSONObject launch = new JSONObject(result.getString("launch"));
            authenticating = true;
            String profileId = launch.isNull("profile_id") ? null : launch.optString("profile_id", null);
            String ownerId = launch.isNull("owner_id") ? null : launch.optString("owner_id", null);
            host.bindLaunch(launch.getString("origin"), launch.getString("cookie"), profileId, ownerId);
            if (!launch.isNull("notice")) Toast.makeText(this, launch.getString("notice"), Toast.LENGTH_LONG).show();
        } catch (Exception failure) { sessionFailed(); }
        return true;
    }

    void sessionReady() {
        authenticating = false;
        retries = 0;
        main.removeCallbacks(timeout);
        main.removeCallbacks(retry);
        submitInventory(null);
    }

    void sessionFailed() {
        if (!live()) return;
        invalidateBinding();
        if (retries >= 3) {
            host.failed();
        } else if (started || !pausedOnce) {
            main.postDelayed(retry, 250L << retries++);
        }
    }

    private void invalidateBinding() {
        requestId = null;
        authenticating = false;
        main.removeCallbacks(timeout);
        main.removeCallbacks(retry);
        host.invalidate();
    }

    // Authentication recovery reauthorizes through the private binder, including a changed loopback port.
    void recoverSession() {
        if (!live() || requestId != null || authenticating) return;
        invalidateBinding();
        retries = 0;
        if (preserved) connect();
        else preserveThenConnect();
    }

    void switchProfile(String profileId) {
        if (!live() || !host.getConnected() || requestId != null || runtime == null ||
                profileId == null || !profileId.matches("[A-Za-z0-9_-]{1,64}")) return;
        invalidateBinding();
        NativeSyncInventory.clearSession();
        send(5, UUID.randomUUID().toString(), profileId);
    }

    boolean restartForImport(String token) {
        if (!live() || !host.getConnected() || runtime == null || requestId != null ||
                token == null || !token.matches("[a-f0-9]{32}")) return false;
        invalidateBinding();
        NativeSyncInventory.clearSession();
        return send(3, token, null);
    }

    void restartRuntime() {
        if (!live() || requestId != null || authenticating) return;
        invalidateBinding();
        retries = 0;
        if (!preserved) { preserveThenConnect(); return; }
        unbind();
        stopService(new Intent(this, LocalRuntimeService.class));
        main.post(retry);
    }

    void rememberHomeSession(String cookie) {
        String token = homeSessionToken(cookie);
        String hash = homeSessionHash(cookie);
        android.content.SharedPreferences.Editor edit = getSharedPreferences("home-access", MODE_PRIVATE).edit();
        if (hash.isEmpty()) {
            edit.remove("sessionHash").remove("sessionSealed");
        } else {
            edit.putString("sessionHash", hash);
            String sealed = ProtectedCredentials.wrapText(token);
            if (!sealed.isEmpty()) edit.putString("sessionSealed", sealed);
            else edit.remove("sessionSealed");
        }
        edit.apply();
    }

    private static String homeSessionToken(String cookies) {
        if (cookies == null) return "";
        for (String item : cookies.split(";")) {
            String pair = item.trim();
            if (pair.startsWith("nautilus_session=")) return pair.substring("nautilus_session=".length()).trim();
        }
        return "";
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

    private boolean submitInventory(String token) {
        if (!live() || !host.getConnected()) return false;
        long generation = host.getGeneration();
        try {
            inventory.execute(() -> {
                String snapshot = "null";
                try { snapshot = NativeSyncInventory.collect(getApplicationContext()); }
                catch (Exception unavailable) { /* The runtime rejects missing evidence. */ }
                if (!live() || !host.getConnected() || host.getGeneration() != generation) return;
                if (token == null) LocalRuntimeService.acceptInventory(snapshot);
                else LocalRuntimeService.deliverInventory(token, snapshot);
            });
            return true;
        } catch (RejectedExecutionException stopping) { return false; }
    }

    public static boolean requestInventory(String token) {
        LocalAppActivity activity = current.get();
        return activity != null && activity.submitInventory(token);
    }

    /** Existing study-device tools still require a foreground, authenticated Activity with window focus. */
    public static Activity studyDeviceHost() {
        LocalAppActivity activity = current.get();
        return activity != null && activity.live() && activity.host != null && activity.host.getConnected()
            && activity.hasWindowFocus() ? activity : null;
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

    NativeVoiceInput studyVoice() { return voice; }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code == NativeVoiceInput.REQUEST_MIC) {
            voice.onPermission(permissions.length > 0 && Manifest.permission.RECORD_AUDIO.equals(permissions[0])
                && grants.length > 0 && grants[0] == PackageManager.PERMISSION_GRANTED);
        }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == NativeVoiceInput.REQUEST_SPEECH) voice.onActivityResult(result, data);
    }

    @Override protected void onStart() {
        super.onStart();
        started = true;
    }

    @Override protected void onStop() {
        started = false;
        if (!voice.awaitingSystemResult()) voice.cancel();
        super.onStop();
    }

    @Override protected void onPause() {
        pausedOnce = true;
        super.onPause();
    }

    @Override protected void onResume() {
        super.onResume();
        if (pausedOnce && preserved && !authenticating && requestId == null && !checkingHealth) {
            if (!host.getConnected()) {
                if (retries < 3) connect();
            } else if (!getPackageName().equals("com.nautilus.pythonprobe")) {
                checkingHealth = true;
                long generation = host.getGeneration();
                background.execute(() -> {
                    boolean healthy = !LocalRuntimeService.needsRecovery() && LocalRuntimeService.isBackendLoopbackAlive();
                    main.post(() -> {
                        checkingHealth = false;
                        if (live() && started && !healthy && host.getGeneration() == generation) sessionFailed();
                    });
                });
            }
        }
        if (LocalRuntimeService.generating()) getWindow().getDecorView().post(LocalAppActivity::requestGenerationNotifications);
    }

    @Override protected void onDestroy() {
        if (current.get() == this) current.clear();
        main.removeCallbacksAndMessages(null);
        host.destroy();
        voice.release();
        legacy.close();
        unbind();
        background.shutdown();
        inventory.shutdown();
        super.onDestroy();
    }
}
