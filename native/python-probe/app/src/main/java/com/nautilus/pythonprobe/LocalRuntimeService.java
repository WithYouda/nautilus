package com.nautilus.pythonprobe;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.Message;
import android.os.Messenger;
import android.os.SystemClock;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.BufferedInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.StandardCopyOption;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONObject;

/** Private application host; foreground only while accepted answers are running. */
public class LocalRuntimeService extends Service {
    private static volatile Context application;
    private static volatile LocalRuntimeService instance;
    private static volatile NativeGatewayServer gateway;
    private static final Object GATEWAY_LOCK = new Object();
    private static final Object PYODIDE_LOCK = new Object();
    private static final String HOLD = "com.nautilus.KEEP_GENERATING";
    private static final String STOP = "com.nautilus.STOP_GENERATING";
    private static final String CHANNEL = "learning-generation";
    private static final int NOTIFICATION = 17;
    private final Handler main = new Handler(Looper.getMainLooper());
    private String generations = "[]";
    private boolean foreground;
    private static volatile boolean pythonServing;
    private static volatile String prewarmedLaunchJson;
    private static volatile long prewarmedEpoch = -1L;
    private static final ExecutorService harnessWarmup = Executors.newSingleThreadExecutor(r -> {
        Thread t = new Thread(r, "nautilus-harness-warmup");
        t.setDaemon(true);
        return t;
    });

    // Service instances share one embedded interpreter. Finish a previous instance's
    // queued stop before a replacement instance attaches a new listener.
    private static final ExecutorService worker = Executors.newSingleThreadExecutor();

    /**
     * Start gateway + Chaquopy + local_runtime immediately from LocalAppActivity.onCreate()
     * in the same process, avoiding ~100ms bindService/Messenger IPC latency before Python starts.
     */
    public static void prewarm(Context context, long launchEpochMs) {
        if (context == null) return;
        Context app = context.getApplicationContext();
        if (application == null) application = app;
        if (app.getPackageName().equals("com.nautilus.pythonprobe")) return;
        worker.execute(() -> {
            try {
                NativeGatewayServer gw = ensureGatewayInstance(app);
                gw.prepareRetry();
                if (pythonServing && gw.isBackendAttached() && loopbackAlive(gw.backendPort())) return;
                String launchJson = startBackendOnWorker(app, gw, null, launchEpochMs);
                prewarmedLaunchJson = launchJson;
                prewarmedEpoch = launchEpochMs;
            } catch (Throwable failure) {
                android.util.Log.w("NautilusRuntime", "prewarm failed (" + failure.getClass().getSimpleName() + ")");
                prewarmedLaunchJson = null;
                prewarmedEpoch = -1L;
            }
        });
    }

    private static String startBackendOnWorker(Context ctx, NativeGatewayServer gw, Messenger reply, long launchEpoch) throws Exception {
        boolean lostListener = gw != null && pythonServing && gw.isBackendAttached();
        if (lostListener) {
            gw.detachBackend();
            pythonServing = false;
        }
        long started = SystemClock.elapsedRealtime();
        File assets = prepareBundledAssets(ctx);
        started = recordStartupTimeStatic("assets", started);
        if (reply != null) notifyLaunchPhaseStatic(reply, 1);
        if (!Python.isStarted()) Python.start(new AndroidPlatform(ctx));
        started = recordStartupTimeStatic("python-start", started);
        if (reply != null) notifyLaunchPhaseStatic(reply, 2);
        String moduleName = ctx.getPackageName().equals("com.nautilus.pythonprobe") ? "device_app" : "local_runtime";
        com.chaquo.python.PyObject host = Python.getInstance().getModule(moduleName);
        started = recordStartupTimeStatic("host-module", started);
        if (lostListener) host.callAttr("stop");
        String launchJson = gw != null
            ? host.callAttr("start", ctx.getFilesDir().getAbsolutePath(), assets.getAbsolutePath(), null, gw.origin()).toString()
            : host.callAttr("start", ctx.getFilesDir().getAbsolutePath(), assets.getAbsolutePath()).toString();
        if (gw != null && !gw.origin().equals(new JSONObject(launchJson).getString("origin"))) {
            // Python can outlive a replaced gateway and retain its former public origin.
            host.callAttr("stop");
            launchJson = host.callAttr("start", ctx.getFilesDir().getAbsolutePath(),
                assets.getAbsolutePath(), null, gw.origin()).toString();
        }
        recordStartupTimeStatic("host-start-total", started);
        attachPythonBackendStatic(ctx, gw, launchJson, launchEpoch);
        return launchJson;
    }

    private final Messenger requests = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        if (instance != this) return true;
        Messenger reply = message.replyTo;
        int kind = message.what;
        if (kind != 1 && kind != 2 && kind != 3 && kind != 5) return true;
        String requestId = message.getData().getString("requestId");
        String profileId = message.getData().getString("profileId");
        long launchEpoch = message.getData().getLong("launchEpoch", SystemClock.elapsedRealtime());
        worker.execute(() -> {
            Bundle data = new Bundle();
            data.putString("requestId", requestId);
            String stage = "assets";
            try {
                boolean useGateway = !getPackageName().equals("com.nautilus.pythonprobe");
                NativeGatewayServer gw = useGateway ? ensureGatewayInstance(this) : null;
                if (kind == 1 && gw != null) gw.prepareRetry();
                if (kind == 1 && pythonServing && gw != null && gw.isBackendAttached()
                        && loopbackAlive(gw.backendPort())) {
                    stage = "existing-host";
                    String cached = (prewarmedLaunchJson != null && prewarmedEpoch == launchEpoch)
                        ? prewarmedLaunchJson : null;
                    prewarmedLaunchJson = null;
                    prewarmedEpoch = -1L;
                    data.putString("launch", cached != null ? cached
                        : Python.getInstance().getModule(hostModule()).callAttr("reauthorize").toString());
                } else if (kind == 5) {
                    stage = "profile-switch";
                    prewarmedLaunchJson = null;
                    prewarmedEpoch = -1L;
                    File assets = prepareBundledAssets(this);
                    // A kill between changing the registry and installing the new cookie must wait for Python.
                    if (!getSharedPreferences("home-access", MODE_PRIVATE).edit()
                            .remove("sessionHash").remove("sessionSealed").commit()) {
                        throw new IOException("Could not invalidate fast boot session");
                    }
                    if (gw != null) gw.detachBackend();
                    pythonServing = false;
                    NativeFastApi.resetForProfileSwitch();
                    com.chaquo.python.PyObject host = Python.getInstance().getModule("local_runtime");
                    String launchJson;
                    try {
                        launchJson = host.callAttr("switch_profile", getFilesDir().getAbsolutePath(),
                            assets.getAbsolutePath(), profileId, gw != null ? gw.origin() : null).toString();
                    } catch (Exception rejected) {
                        // A stale request may fail before Python stops the original workspace.
                        JSONObject restored = new JSONObject(host.callAttr("reauthorize").toString());
                        launchJson = restored.put("notice", "用户切换失败，已重新打开当前用户。").toString();
                    }
                    attachPythonBackendStatic(this, gw, launchJson, launchEpoch);
                    data.putString("launch", launchJson);
                } else if (kind == 3) {
                    prewarmedLaunchJson = null;
                    prewarmedEpoch = -1L;
                    getSharedPreferences("home-access", MODE_PRIVATE).edit()
                        .remove("sessionHash").remove("sessionSealed").commit();
                    if (gw != null) gw.detachBackend();
                    pythonServing = false;
                    File assets = prepareBundledAssets(this);
                    stage = "import-restart";
                    String launchJson = gw != null
                        ? Python.getInstance().getModule("local_runtime").callAttr("restart_for_import",
                            getFilesDir().getAbsolutePath(), assets.getAbsolutePath(), requestId, gw.origin()).toString()
                        : Python.getInstance().getModule("local_runtime").callAttr("restart_for_import",
                            getFilesDir().getAbsolutePath(), assets.getAbsolutePath(), requestId).toString();
                    attachPythonBackendStatic(this, gw, launchJson, launchEpoch);
                    data.putString("launch", launchJson);
                } else if (kind == 2) {
                    stage = "reauthorize";
                    if (!Python.isStarted()) throw new IllegalStateException();
                    data.putString("launch", Python.getInstance().getModule("local_runtime").callAttr("reauthorize").toString());
                } else {
                    stage = "host";
                    prewarmedLaunchJson = null;
                    prewarmedEpoch = -1L;
                    String launchJson = startBackendOnWorker(this, gw, reply, launchEpoch);
                    data.putString("launch", launchJson);
                }
            } catch (Throwable failure) {
                android.util.Log.w("NautilusRuntime", stage + " failed (" + failure.getClass().getSimpleName() + ")");
                NativeGatewayServer gw = gateway;
                if (gw != null && !gw.isBackendAttached()) {
                    gw.markBackendFailed("本机服务启动失败，请重新打开应用。");
                }
                data.putString("error", "本机服务启动失败，请重新打开应用。");
            }
            try {
                Message response = Message.obtain(null, kind);
                response.setData(data);
                reply.send(response);
            } catch (Exception ignored) { /* Closing the page does not publish a token elsewhere. */ }
        });
        return true;
    }));

    private static void attachPythonBackendStatic(Context ctx, NativeGatewayServer gw, String launchJson, long launchEpoch) throws Exception {
        NativeFastApi.backendAttached();
        pythonServing = true;
        flushPendingNativeData();
        if (gw != null) {
            JSONObject obj = new JSONObject(launchJson);
            int backendPort = obj.optInt("backend_port", 0);
            if (backendPort > 0) {
                gw.attachBackend(backendPort);
                recordHostTime("python-attached", SystemClock.elapsedRealtime() - launchEpoch);
            }
            // Pre-warm Node.js harness AFTER Python attaches so cold-start CPU stays uncontended.
            Context app = ctx.getApplicationContext();
            harnessWarmup.execute(() -> warmupHarness(app, launchEpoch));
        }
    }

    private static void flushPendingNativeData() {
        if (!Python.isStarted()) return;
        try {
            com.chaquo.python.PyObject mod = Python.getInstance().getModule("local_runtime");
            for (NativeFastApi.PendingBalance b : NativeFastApi.pendingBalances()) {
                try {
                    mod.callAttr("record_native_balance", b.providerId, b.binding, b.snapshotJson);
                } catch (Throwable ignored) {}
            }
            for (NativeFastApi.FastRun run : NativeFastApi.completedUncommittedRuns()) {
                try {
                    boolean ok = mod.callAttr("commit_native_run", run.commitPayloadJson().toString()).toBoolean();
                    if (ok) NativeFastApi.markRunCommitted(run.runId);
                } catch (Throwable ignored) {}
            }
        } catch (Throwable ignored) {}
    }

    static void notifyFastRunFinished(NativeFastApi.FastRun run) {
        LocalRuntimeService svc = instance;
        if (svc == null || !svc.pythonServing || !Python.isStarted()) return;
        worker.execute(() -> {
            if (!svc.pythonServing || !NativeFastApi.ownsRun(run) || run.committed) return;
            try {
                com.chaquo.python.PyObject mod = Python.getInstance().getModule("local_runtime");
                boolean ok = mod.callAttr("commit_native_run", run.commitPayloadJson().toString()).toBoolean();
                if (ok) NativeFastApi.markRunCommitted(run.runId);
            } catch (Throwable ignored) {}
        });
    }

    public static String ensureGateway(Context context) throws IOException {
        if (application == null && context != null) application = context.getApplicationContext();
        return ensureGatewayInstance(context.getApplicationContext()).origin();
    }

    private static NativeGatewayServer ensureGatewayInstance(Context context) throws IOException {
        NativeGatewayServer current = gateway;
        if (current != null && current.isRunning()) return current;
        synchronized (GATEWAY_LOCK) {
            if (gateway == null || !gateway.isRunning()) {
                if (gateway != null) gateway.close();
                gateway = new NativeGatewayServer(context);
            }
            return gateway;
        }
    }

    static boolean isPythonServing() {
        return pythonServing;
    }

    static boolean needsRecovery() {
        NativeGatewayServer gw = gateway;
        return gw == null || !gw.isRunning() || gw.hasBackendFailure()
            || !gw.isBackendAttached() || !isPythonServing();
    }

    static boolean isBackendLoopbackAlive() {
        NativeGatewayServer gw = gateway;
        return gw != null && loopbackAlive(gw.backendPort());
    }

    private static boolean loopbackAlive(int port) {
        if (port <= 0) return false;
        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress("127.0.0.1", port), 300);
            return true;
        } catch (IOException unavailable) {
            return false;
        }
    }

    public static void warmupHarness(Context context, long launchEpochMs) {
        if (application == null && context != null) application = context.getApplicationContext();
        try {
            File assetsWeb = prepareBundledAssets(context.getApplicationContext());
            File bridge = new File(assetsWeb.getParentFile(), "harness-core/bridge.mjs");
            if (bridge.isFile()) {
                WarmHarnessPool.warmup(context.getApplicationContext(), bridge, launchEpochMs);
            }
        } catch (Throwable ignored) {}
    }

    public static String claimWarmHarness() {
        return WarmHarnessPool.claimRelay();
    }

    public static boolean isHarnessReady() {
        return WarmHarnessPool.isReady();
    }

    public static String nodeCompileCacheDir() {
        if (application == null) return "";
        return WarmHarnessPool.ensureCompileCache(application).getAbsolutePath();
    }

    public static void ensurePyodideAssets() throws Exception {
        Context ctx = application;
        if (ctx == null) throw new IllegalStateException("Runtime context unavailable");
        File current = currentBundledDir(ctx);
        File pyodide = new File(current, "pyodide");
        File marker = new File(pyodide, ".complete");
        if (marker.isFile()) return;
        synchronized (PYODIDE_LOCK) {
            if (marker.isFile()) return;
            File staging = new File(current, "pyodide-staging");
            deleteAssetTree(staging);
            byte[] buffer = new byte[65536];
            copyAssets(ctx, "pyodide", staging, buffer);
            Files.write(new File(staging, ".complete").toPath(), new byte[]{'1'});
            deleteAssetTree(pyodide);
            Files.move(staging.toPath(), pyodide.toPath(), StandardCopyOption.ATOMIC_MOVE);
        }
    }

    private static void notifyLaunchPhaseStatic(Messenger reply, int phase) {
        try { reply.send(Message.obtain(null, 4, phase, 0)); }
        catch (android.os.RemoteException ignored) { /* Activity closed during startup. */ }
    }

    private static long recordStartupTimeStatic(String stage, long started) {
        long now = SystemClock.elapsedRealtime();
        recordHostTime(stage, now - started);
        return now;
    }

    public static void recordHostTime(String stage, long milliseconds) {
        if (application != null && ((application.getApplicationInfo().flags & android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
                || android.util.Log.isLoggable("NautilusRuntime", android.util.Log.DEBUG))) {
            android.util.Log.i("NautilusRuntime", "startup " + stage + " " + milliseconds + "ms");
        }
    }

    private String hostModule() { return getPackageName().equals("com.nautilus.pythonprobe") ? "device_app" : "local_runtime"; }

    @Override public void onCreate() {
        super.onCreate();
        application = getApplicationContext();
        instance = this;
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL, "回答生成", NotificationManager.IMPORTANCE_LOW));
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && STOP.equals(intent.getAction())) stopAnswers(intent.getStringExtra("runs"));
        else if (!foreground) stopSelf(startId);
        return START_NOT_STICKY;
    }

    private void stopAnswers(String snapshot) {
        if (snapshot == null) return;
        worker.execute(() -> {
            if (Python.isStarted()) {
                try { Python.getInstance().getModule("local_runtime").callAttr("stop_generations", snapshot); }
                catch (Exception ignored) { /* Shutdown preserves partial answers through the existing runtime. */ }
            }
        });
    }

    public static void generationState(String value) {
        LocalRuntimeService service = instance;
        if (service != null) service.main.post(() -> { if (instance == service) service.showGeneration(value); });
    }

    public static void clockState(String value) {
        if (application != null) StudyClockAlarm.update(application, value);
    }

    public static boolean generating() { return instance != null && !"[]".equals(instance.generations); }

    private void showGeneration(String value) {
        if (generations.equals(value)) return;
        generations = value;
        final int count;
        try { count = new JSONArray(value).length(); } catch (Exception error) { return; }
        if (count == 0) {
            if (foreground) stopForeground(STOP_FOREGROUND_REMOVE);
            foreground = false;
            stopSelf();
            return;
        }
        LocalAppActivity.requestGenerationNotifications();
        Intent open = new Intent(this, LocalAppActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent entry = PendingIntent.getActivity(this, 0, open, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getService(this, 1, new Intent(this, LocalRuntimeService.class)
            .setAction(STOP).putExtra("runs", value), PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification notification = new Notification.Builder(this, CHANNEL).setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle(count == 1 ? "正在生成回答" : "正在生成 " + count + " 个回答")
            .setContentIntent(entry).setOngoing(true).setOnlyAlertOnce(true).setCategory(Notification.CATEGORY_PROGRESS)
            .addAction(new Notification.Action.Builder(null, count == 1 ? "停止生成" : "停止全部回答", stop).build()).build();
        try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(NOTIFICATION, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
            else startForeground(NOTIFICATION, notification);
            if (!foreground) { foreground = true; startService(new Intent(this, LocalRuntimeService.class).setAction(HOLD)); }
        } catch (RuntimeException error) {
            stopAnswers(value);
            android.widget.Toast.makeText(this, "暂时无法继续后台生成，请重新打开后重试", android.widget.Toast.LENGTH_LONG).show();
        }
    }

    @Override public void onTimeout(int startId, int foregroundServiceType) {
        stopAnswers(generations);
        stopForeground(STOP_FOREGROUND_REMOVE);
        foreground = false;
        stopSelf();
    }

    @Override public IBinder onBind(Intent intent) { return requests.getBinder(); }

    public static void acceptInventory(String browser) {
        if (application == null || !Python.isStarted()) return;
        String module = application.getPackageName().equals("com.nautilus.pythonprobe") ? "device_app" : "local_runtime";
        Python.getInstance().getModule(module).callAttr("accept_inventory", browser, new DeviceDraftStore(application).inventory());
    }

    public static Context runtimeContext() { return application; }

    public static String harnessExecutable() throws IOException {
        if (application == null) return null;
        File directory = new File(application.getApplicationInfo().nativeLibraryDir).getCanonicalFile();
        File runner = new File(directory, "libharness_runner.so").getCanonicalFile();
        if (!runner.exists()) return null; // Standalone Python probes omit the core.
        if (!directory.equals(runner.getParentFile()) || directory.canWrite() || !runner.isFile()
                || !runner.canExecute() || runner.canWrite()) throw new SecurityException("Invalid installed harness runner");
        return runner.getAbsolutePath();
    }

    public static PyodideExecutor pythonExecutor() {
        if (application == null) throw new IllegalStateException();
        return new PyodideExecutor(application);
    }

    public static SearchScriptExecutor searchExecutor() {
        if (application == null) throw new IllegalStateException();
        return new SearchScriptExecutor(application);
    }

    public static boolean requestInventory(String token) { return LocalAppActivity.requestInventory(token); }

    public static SafVaultAccess vaultPlatform() {
        if (application == null) throw new IllegalStateException();
        return new SafVaultAccess(application);
    }

    public static void deliverInventory(String token, String browser) {
        if (application == null || !Python.isStarted()) return;
        Python.getInstance().getModule("local_runtime").callAttr("deliver_inventory", token, browser, new DeviceDraftStore(application).inventory());
    }

    public static String syncLaunchMetadata() throws Exception {
        if (application == null) throw new IllegalStateException();
        return SyncPlatform.launchMetadata(application);
    }

    public static boolean hasImportDrafts(String owner) {
        if (application == null) return true;
        for (java.util.Map.Entry<String, ?> entry : application.getSharedPreferences("device-drafts", MODE_PRIVATE).getAll().entrySet()) {
            if (!entry.getKey().startsWith("nautilus.device-draft:")) continue;
            try {
                JSONArray key = new JSONArray(entry.getKey().substring("nautilus.device-draft:".length()));
                if (owner.equals(key.getString(0)) && !"null".equals(String.valueOf(entry.getValue()))) return true;
            } catch (Exception error) { return true; }
        }
        return false;
    }

    public static byte[] credentialsKey(String directory) throws Exception {
        File target = new File(directory).getCanonicalFile();
        if (application == null || !target.toPath().startsWith(application.getFilesDir().getCanonicalFile().toPath())) throw new SecurityException();
        return ProtectedCredentials.load(target);
    }

    private static File currentBundledDir(Context context) throws Exception {
        File root = new File(context.getNoBackupFilesDir(), "bundled-runtime");
        long installed = context.getPackageManager().getPackageInfo(context.getPackageName(), 0).lastUpdateTime;
        return new File(root, Long.toString(installed));
    }

    // Android can evict individual cache files. Keep the tree private, outside
    // both the cache and business workspace, and publish it only after a full copy.
    // Route B serves web/ directly from APK AssetManager and extracts pyodide/ lazily on first Python execution.
    private static synchronized File prepareBundledAssets(Context context) throws Exception {
        if (application == null && context != null) application = context.getApplicationContext();
        File root = new File(context.getNoBackupFilesDir(), "bundled-runtime");
        File current = currentBundledDir(context);
        File web = new File(current, "web");
        if (current.isDirectory()) return web;
        Files.createDirectories(root.toPath());
        File staging = new File(root, "staging");
        deleteAssetTree(staging);
        byte[] buffer = new byte[65536];
        // Standalone pythonprobe still serves web/ via Python StaticFiles; Android runtime uses AssetManager directly.
        if (context.getPackageName().equals("com.nautilus.pythonprobe")) {
            copyAssets(context, "web", new File(staging, "web"), buffer);
        }
        copyAssets(context, "search-runtime", new File(staging, "search-runtime"), buffer);
        if (harnessExecutable() != null) {
            File destination = new File(staging, "harness-core");
            Files.createDirectories(destination.toPath());
            try (java.util.zip.ZipInputStream archive = new java.util.zip.ZipInputStream(
                    new BufferedInputStream(context.getAssets().open("harness-core.zip")))) {
                java.util.zip.ZipEntry entry;
                while ((entry = archive.getNextEntry()) != null) {
                    java.nio.file.Path file = destination.toPath().resolve(entry.getName()).normalize();
                    if (!file.startsWith(destination.toPath())) throw new IOException("Invalid bundled harness path");
                    if (!entry.isDirectory()) {
                        Files.createDirectories(file.getParent());
                        Files.copy(archive, file);
                    }
                }
            }
            if (!new File(destination, "bridge.mjs").isFile()) throw new IOException("Missing bundled harness");
        }
        Files.move(staging.toPath(), current.toPath(), StandardCopyOption.ATOMIC_MOVE);

        File[] versions = root.listFiles();
        if (versions != null) for (File version : versions) {
            if (!version.equals(current)) deleteOldAssets(version);
        }
        deleteOldAssets(new File(context.getCacheDir(), "shared-web"));
        deleteOldAssets(new File(context.getFilesDir(), "pyodide-runtime"));
        deleteOldAssets(new File(context.getFilesDir(), "search-runtime"));
        return web;
    }

    private static void deleteOldAssets(File path) {
        try { deleteAssetTree(path); }
        catch (IOException ignored) { /* The current assets are already installed. */ }
    }

    private static void deleteAssetTree(File path) throws IOException {
        if (Files.isDirectory(path.toPath(), LinkOption.NOFOLLOW_LINKS)) {
            File[] children = path.listFiles();
            if (children == null) throw new IOException("Cannot list bundled assets");
            for (File child : children) deleteAssetTree(child);
        }
        Files.deleteIfExists(path.toPath());
    }

    private static void copyAssets(Context context, String source, File destination, byte[] buffer) throws IOException {
        String[] children = context.getAssets().list(source);
        if (children != null && children.length > 0) {
            Files.createDirectories(destination.toPath());
            for (String child : children) copyAssets(context, source + "/" + child, new File(destination, child), buffer);
        } else {
            try (InputStream input = context.getAssets().open(source); OutputStream output = new FileOutputStream(destination)) {
                int count;
                while ((count = input.read(buffer)) > 0) output.write(buffer, 0, count);
            }
        }
    }

    @Override public void onDestroy() {
        if (instance == this) instance = null;
        pythonServing = false;
        prewarmedLaunchJson = null;
        prewarmedEpoch = -1L;
        main.removeCallbacksAndMessages(null);
        WarmHarnessPool.shutdown();
        NativeGatewayServer gw;
        synchronized (GATEWAY_LOCK) { gw = gateway; gateway = null; }
        if (gw != null) gw.close();
        worker.execute(() -> {
            if (Python.isStarted()) {
                try { Python.getInstance().getModule(hostModule()).callAttr("stop"); }
                catch (Exception ignored) {}
            }
        });
        super.onDestroy();
    }
}
