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
        if (getIntent().getBooleanExtra("dependencies", false)) {
            try { result = new JSONObject(new String(Files.readAllBytes(new File(getFilesDir(), "probe-result.json").toPath()), StandardCharsets.UTF_8)); }
            catch (Exception error) { output.setText("先运行基础检查。"); return; }
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr("dependencies").toString());
                    main.post(() -> { try { result.put("dependency_checks", checked); result.remove("dependency_error"); } catch (Exception ignored) {} publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("dependency_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("native_python", false)) {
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
                            Message request = Message.obtain(null, 1); request.replyTo = reply;
                            Bundle data = new Bundle();
                            data.putString("marker", new File(getFilesDir(), "synthetic-private-marker").getAbsolutePath()); request.setData(data);
                            new Messenger(binder).send(request);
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
