package com.nautilus.pythonprobe;

import android.app.Service;
import android.content.Intent;
import android.os.*;
import android.system.Os;
import android.system.OsConstants;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import org.json.JSONObject;
import java.io.FileInputStream;
import java.util.concurrent.Executors;

public class IsolationProbe extends Service {
    private final Messenger messenger = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        Messenger reply = message.replyTo;
        String marker = message.getData().getString("marker");
        Executors.newSingleThreadExecutor().execute(() -> {
            JSONObject result = new JSONObject();
            try {
                result.put("uid", android.os.Process.myUid());
                try (FileInputStream stream = new FileInputStream(marker)) { stream.read(); result.put("private_file_denied", false); }
                catch (Exception denied) { result.put("private_file_denied", true); }
                try { Os.close(Os.socket(OsConstants.AF_INET, OsConstants.SOCK_STREAM, 0)); result.put("network_socket_denied", false); }
                catch (Exception denied) { result.put("network_socket_denied", true); }
                try {
                    java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
                    result.put("parent_keystore_denied", !keys.containsAlias("nautilus.s5.synthetic.probe"));
                } catch (Exception denied) { result.put("parent_keystore_denied", true); }
                try {
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    result.put("python_started", true);
                    result.put("calculation", Python.getInstance().getBuiltins().callAttr("eval", "6 * 7").toInt());
                } catch (Throwable error) {
                    result.put("python_started", false);
                    result.put("python_error", error.toString());
                }
                Message response = Message.obtain(null, 1); Bundle data = new Bundle(); data.putString("result", result.toString()); response.setData(data); reply.send(response);
            } catch (Exception ignored) { stopSelf(); }
        });
        return true;
    }));
    @Override public IBinder onBind(Intent intent) { return messenger.getBinder(); }
}
