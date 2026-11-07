package com.nautilus.pythonprobe;

import android.app.Service;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.pm.ServiceInfo;
import org.json.JSONArray;
import android.content.Intent;
import android.content.Context;
import android.os.*;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.*;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Private application host; foreground only while accepted answers are running. */
public class LocalRuntimeService extends Service {
    private static Context application;
    private static volatile LocalRuntimeService instance;
    private static final String HOLD = "com.nautilus.KEEP_GENERATING";
    private static final String STOP = "com.nautilus.STOP_GENERATING";
    private static final String CHANNEL = "learning-generation";
    private static final int NOTIFICATION = 17;
    private final Handler main = new Handler(Looper.getMainLooper());
    private String generations = "[]";
    private boolean foreground;

    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Messenger requests = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        Messenger reply = message.replyTo;
        int kind = message.what;
        if (kind != 1 && kind != 2 && kind != 3) return true;
        String requestId = message.getData().getString("requestId");
        worker.execute(() -> {
            Bundle data = new Bundle();
            data.putString("requestId", requestId);
            try {
                if (kind == 3) {
                    File assets = new File(getCacheDir(), "shared-web");
                    data.putString("launch", Python.getInstance().getModule("local_runtime").callAttr("restart_for_import",
                        getFilesDir().getAbsolutePath(), assets.getAbsolutePath(), requestId).toString());
                } else if (kind == 2) {
                    if (!Python.isStarted()) throw new IllegalStateException();
                    data.putString("launch", Python.getInstance().getModule("local_runtime").callAttr("reauthorize").toString());
                } else {
                    File assets = new File(getCacheDir(), "shared-web"); copyAssets("web", assets);
                    copyAssets("pyodide", new File(getFilesDir(), "pyodide-runtime"));
                    copyAssets("search-runtime", new File(getFilesDir(), "search-runtime"));
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    data.putString("launch", Python.getInstance().getModule(hostModule()).callAttr("start", getFilesDir().getAbsolutePath(), assets.getAbsolutePath()).toString());
                }
            } catch (Throwable failure) { data.putString("error", "本机服务启动失败，请重新打开应用。"); }
            try { Message response = Message.obtain(null, kind); response.setData(data); reply.send(response); }
            catch (Exception ignored) { /* Closing the page does not publish a token elsewhere. */ }
        });
        return true;
    }));
    private String hostModule() { return getPackageName().equals("com.nautilus.pythonprobe") ? "device_app" : "local_runtime"; }
    @Override public void onCreate() {
        super.onCreate(); application = getApplicationContext(); instance = this;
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
            foreground = false; stopSelf(); return;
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
        stopForeground(STOP_FOREGROUND_REMOVE); foreground = false; stopSelf();
    }
    @Override public IBinder onBind(Intent intent) { return requests.getBinder(); }
    public static void acceptInventory(String browser) {
        if (application == null || !Python.isStarted()) return;
        String module = application.getPackageName().equals("com.nautilus.pythonprobe") ? "device_app" : "local_runtime";
        Python.getInstance().getModule(module).callAttr("accept_inventory", browser, SyncPlatform.draftValues(application));
    }
    public static Context runtimeContext() { return application; }
    public static String harnessExecutable() throws IOException {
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
        Python.getInstance().getModule("local_runtime").callAttr("deliver_inventory", token, browser, SyncPlatform.draftValues(application));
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
    private void copyAssets(String source, File destination) throws IOException {
        String[] children = getAssets().list(source);
        if (children != null && children.length > 0) {
            destination.mkdirs(); for (String child : children) copyAssets(source + "/" + child, new File(destination, child));
        } else {
            try (InputStream input = getAssets().open(source); OutputStream output = new FileOutputStream(destination)) {
                byte[] buffer = new byte[65536]; int count;
                while ((count = input.read(buffer)) > 0) output.write(buffer, 0, count);
            }
        }
    }
    @Override public void onDestroy() {
        if (instance == this) instance = null;
        main.removeCallbacksAndMessages(null);
        worker.execute(() -> { if (Python.isStarted()) try { Python.getInstance().getModule(hostModule()).callAttr("stop"); } catch (Exception ignored) {} });
        worker.shutdown(); super.onDestroy();
    }
}
