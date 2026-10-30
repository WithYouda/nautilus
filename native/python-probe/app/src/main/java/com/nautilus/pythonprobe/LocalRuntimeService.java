package com.nautilus.pythonprobe;

import android.app.Service;
import android.content.Intent;
import android.content.Context;
import android.os.*;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.*;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** A bound application host. No exported binder and no permanent notification. */
public class LocalRuntimeService extends Service {
    private static Context application;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Messenger requests = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        Messenger reply = message.replyTo;
        int kind = message.what;
        if (kind != 1 && kind != 2) return true;
        String requestId = message.getData().getString("requestId");
        worker.execute(() -> {
            Bundle data = new Bundle();
            data.putString("requestId", requestId);
            try {
                if (kind == 2) {
                    if (!Python.isStarted()) throw new IllegalStateException();
                    data.putString("launch", Python.getInstance().getModule("local_runtime").callAttr("reauthorize").toString());
                } else {
                    File assets = new File(getCacheDir(), "shared-web"); copyAssets("web", assets);
                    copyAssets("pyodide", new File(getFilesDir(), "pyodide-runtime"));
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
    @Override public void onCreate() { super.onCreate(); application = getApplicationContext(); }
    @Override public IBinder onBind(Intent intent) { return requests.getBinder(); }
    public static void acceptInventory(String browser) {
        if (application == null || !Python.isStarted()) return;
        String module = application.getPackageName().equals("com.nautilus.pythonprobe") ? "device_app" : "local_runtime";
        Python.getInstance().getModule(module).callAttr("accept_inventory", browser, SyncPlatform.draftValues(application));
    }
    public static PyodideExecutor pythonExecutor() {
        if (application == null) throw new IllegalStateException();
        return new PyodideExecutor(application);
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
        worker.execute(() -> { if (Python.isStarted()) try { Python.getInstance().getModule(hostModule()).callAttr("stop"); } catch (Exception ignored) {} });
        worker.shutdown(); super.onDestroy();
    }
}
