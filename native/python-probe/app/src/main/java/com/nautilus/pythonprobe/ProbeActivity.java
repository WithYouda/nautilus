package com.nautilus.pythonprobe;

import android.app.Activity;
import android.os.*;
import android.content.*;
import android.widget.TextView;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import org.json.JSONObject;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.concurrent.Executors;

public class ProbeActivity extends Activity {
    private TextView output;
    private JSONObject result = new JSONObject();
    private ServiceConnection isolation;
    private final Handler main = new Handler(Looper.getMainLooper());
    private void publish() {
        try {
            String text = result.toString(2);
            Files.write(new File(getFilesDir(), "probe-result.json").toPath(), text.getBytes(StandardCharsets.UTF_8));
            output.setText(text);
        } catch (Exception failure) { output.setText(failure.getClass().getSimpleName()); }
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        output = new TextView(this); output.setText("正在检查手机本机运行…");
        output.setTextIsSelectable(true); output.setPadding(24, 40, 24, 24); setContentView(output);
        if (getIntent().getBooleanExtra("fresh_inventory", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) throw new IllegalStateException("Open the local check app first");
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr("fresh_inventory").toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("fresh_inventory_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("bilateral_pairing", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) throw new IllegalStateException("Open the local check app first");
                    File stage = new File(getFilesDir(), "bilateral-stage.txt");
                    Files.write(stage.toPath(), "native metadata".getBytes(StandardCharsets.UTF_8));
                    String metadata = SyncPlatform.launchMetadata(this);
                    Files.write(stage.toPath(), "native drafts".getBytes(StandardCharsets.UTF_8));
                    String drafts = SyncPlatform.draftValues(this);
                    Files.write(stage.toPath(), "python entry".getBytes(StandardCharsets.UTF_8));
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("pairing_probe").callAttr("run",
                        getFilesDir().getAbsolutePath(), metadata, drafts).toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("bilateral_pairing_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("host_binding", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) throw new IllegalStateException("Open the local check app first");
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr("host_binding").toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("host_binding_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("sync_ipc", false) || getIntent().getBooleanExtra("pairing_ipc", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    String metadata = SyncPlatform.launchMetadata(this);
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    String checkName = getIntent().getBooleanExtra("pairing_ipc", false) ? "pairing_ipc" : "sync_ipc";
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr(checkName, metadata).toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("sync_ipc_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().hasExtra("execution")) { checkExecution(getIntent().getStringExtra("execution")); return; }
        if (getIntent().getBooleanExtra("dependencies", false) || getIntent().getBooleanExtra("registry", false)) {
            final String checkName = getIntent().getBooleanExtra("registry", false) ? "registry" : "dependencies";
            final String resultName = checkName.equals("registry") ? "registry" : "dependency";
            try { result = new JSONObject(new String(Files.readAllBytes(new File(getFilesDir(), "probe-result.json").toPath()), StandardCharsets.UTF_8)); }
            catch (Exception error) { output.setText("先运行基础检查。"); return; }
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr(checkName).toString());
                    main.post(() -> { try { result.put(resultName + "_checks", checked); result.remove(resultName + "_error"); } catch (Exception ignored) {} publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put(resultName + "_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("native_python", false) || getIntent().getBooleanExtra("environment", false)) {
            try { result = new JSONObject(new String(Files.readAllBytes(new File(getFilesDir(), "probe-result.json").toPath()), StandardCharsets.UTF_8)); }
            catch (Exception error) { output.setText("先运行基础检查。"); return; }
            checkNativeIsolation(); return;
        }
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                String text = Python.getInstance().getModule("probe").callAttr("run", getFilesDir().getAbsolutePath()).toString();
                JSONObject checked = new JSONObject(text);
                checked.put("uid", android.os.Process.myUid());
                java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
                if (!keys.containsAlias("nautilus.s5.synthetic.probe")) {
                    javax.crypto.KeyGenerator generator = javax.crypto.KeyGenerator.getInstance("AES", "AndroidKeyStore");
                    generator.init(new android.security.keystore.KeyGenParameterSpec.Builder("nautilus.s5.synthetic.probe", android.security.keystore.KeyProperties.PURPOSE_ENCRYPT | android.security.keystore.KeyProperties.PURPOSE_DECRYPT).setBlockModes("GCM").setEncryptionPaddings("NoPadding").build());
                    generator.generateKey();
                }
                checked.put("keystore_key_present", keys.containsAlias("nautilus.s5.synthetic.probe"));
                main.post(() -> { result = checked; publish(); checkIsolation(); });
            } catch (Throwable error) {
                main.post(() -> { try { result.put("startup_error", error.toString()); } catch (Exception ignored) {} publish(); checkIsolation(); });
            }
        });
    }
    private void checkExecution(String mode) {
        PythonProcessHost.initialize(getApplicationContext());
        String code;
        int memory = 128, seconds = 10;
        switch (mode) {
            case "basic": code = "print(6 * 7)\nprint(input())"; break;
            case "memory": code = "data = bytearray(400 * 1024 * 1024)"; break;
            case "timeout": case "cancel": code = "while True: pass"; seconds = 3; break;
            case "isolation":
                String marker = new File(getFilesDir(), "synthetic-private-marker").getAbsolutePath();
                code = "import os, socket, json, resource\nresult = {}\n"
                    + "for name, action in [('private_file', lambda: open(" + JSONObject.quote(marker) + ", 'rb')), ('network', lambda: socket.socket()), ('fork', lambda: os.fork())]:\n"
                    + "    try:\n        action()\n        result[name] = False\n    except PermissionError:\n        result[name] = True\n"
                    + "result['memory_limit'] = resource.getrlimit(resource.RLIMIT_AS)[1]\nprint(json.dumps(result))";
                break;
            default: output.setText("未知检查项。"); return;
        }
        final String program = code, request = java.util.UUID.randomUUID().toString();
        final int budget = memory, timeout = seconds;
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                String payload = new JSONObject().put("code", program).put("stdin", "synthetic input\n").toString();
                if (mode.equals("cancel")) main.postDelayed(() -> PythonProcessHost.stop(request), 1000);
                long started = android.os.SystemClock.elapsedRealtime();
                JSONObject checked = new JSONObject(PythonProcessHost.run(request, payload, budget, timeout));
                File returned = new File(checked.getString("output"));
                String body = new String(Files.readAllBytes(returned.toPath()), StandardCharsets.UTF_8); returned.delete();
                checked.remove("output"); checked.put("body", body); checked.put("elapsed_ms", android.os.SystemClock.elapsedRealtime()-started); checked.put("mode", mode);
                checked.put("parent_uid", android.os.Process.myUid());
                main.post(() -> { result = checked; publish(); });
            } catch (Throwable error) { main.post(() -> { try { result.put("execution_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
        });
    }
    private void checkIsolation() {
        try {
            File marker = new File(getFilesDir(), "synthetic-private-marker");
            Files.write(marker.toPath(), "synthetic only".getBytes(StandardCharsets.UTF_8));
            Messenger reply = new Messenger(new Handler(Looper.getMainLooper(), message -> {
                try { result.put("isolation", new JSONObject(message.getData().getString("result"))); }
                catch (Exception error) { try { result.put("isolation_error", error.getClass().getSimpleName()); } catch (Exception ignored) {} }
                publish(); unbindService(isolation); isolation = null; return true;
            }));
            isolation = new ServiceConnection() {
                @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                    try {
                        Message request = Message.obtain(null, 1); request.replyTo = reply;
                        Bundle data = new Bundle(); data.putString("marker", marker.getAbsolutePath()); request.setData(data);
                        new Messenger(binder).send(request);
                    } catch (Exception error) { output.setText(error.getClass().getSimpleName()); }
                }
                @Override public void onServiceDisconnected(ComponentName name) {}
            };
            bindService(new Intent(this, IsolationProbe.class), isolation, BIND_AUTO_CREATE);
        } catch (Exception error) { output.setText(error.getClass().getSimpleName()); }
    }
    private void checkNativeIsolation() {
        try {
            result.remove("native_isolation"); result.put("native_isolation_pending", true);
            java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
            result.put("parent_key_present_now", keys.containsAlias("nautilus.s5.synthetic.probe")); result.put("parent_file_present_now", new File(getFilesDir(), "synthetic-private-marker").isFile()); publish();
        } catch (Exception error) { output.setText(error.toString()); return; }
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                Messenger reply = new Messenger(new Handler(Looper.getMainLooper(), message -> {
                    try { result.put("native_isolation", new JSONObject(message.getData().getString("result"))); result.remove("native_isolation_pending"); }
                    catch (Exception error) { try { result.put("native_isolation_error", error.toString()); } catch (Exception ignored) {} }
                    publish(); unbindService(isolation); isolation = null; return true;
                }));
                isolation = new ServiceConnection() {
                    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                        try {
                            Message request = Message.obtain(null, getIntent().getBooleanExtra("environment", false) ? 2 : 1); request.replyTo = reply;
                            Bundle data = new Bundle();
                            data.putString("marker", new File(getFilesDir(), "synthetic-private-marker").getAbsolutePath());
                            ParcelFileDescriptor shared = null;
                            if (getIntent().getBooleanExtra("directory_descriptor", false)) {
                                File directory = new File(getCacheDir(), "isolated-fd-check"); directory.mkdir();
                                android.system.Os.chmod(directory.getAbsolutePath(), 0777);
                                java.io.FileDescriptor descriptor = android.system.Os.open(directory.getAbsolutePath(), android.system.OsConstants.O_RDONLY, 0);
                                shared = ParcelFileDescriptor.dup(descriptor); android.system.Os.close(descriptor);
                                data.putParcelable("scratch", shared);
                            }
                            data.putString("bundle", getApplicationInfo().nativeLibraryDir + "/libnautilus_data.so");
                            request.setData(data); new Messenger(binder).send(request);
                            if (shared != null) shared.close();
                        } catch (Exception error) { output.setText(error.getClass().getSimpleName()); }
                    }
                    @Override public void onServiceDisconnected(ComponentName name) {}
                };
                bindService(new Intent(this, NativeIsolationProbe.class), isolation, BIND_AUTO_CREATE);
            } catch (Throwable error) {
                main.post(() -> { try { result.put("native_isolation_error", error.toString()); } catch (Exception ignored) {} publish(); });
            }
        });
    }

}
