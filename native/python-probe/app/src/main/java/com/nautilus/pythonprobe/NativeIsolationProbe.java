package com.nautilus.pythonprobe;

import android.app.Service;
import android.content.Intent;
import android.os.*;
import android.system.Os;
import android.system.OsConstants;
import org.json.JSONObject;
import java.util.concurrent.Executors;

public class NativeIsolationProbe extends Service {
    private static native String probe(String marker);
    private static native String environment(int scratch, String bundle);
    private final Messenger messenger = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        Messenger reply = message.replyTo;
        boolean environmentOnly = message.what == 2;
        String bundle = message.getData().getString("bundle");
        ParcelFileDescriptor scratch = message.getData().getParcelable("scratch");
        String marker = message.getData().getString("marker");
        Executors.newSingleThreadExecutor().execute(() -> {
            JSONObject result = new JSONObject();
            try {
                result.put("uid", android.os.Process.myUid());
                try { Os.close(Os.socket(OsConstants.AF_INET, OsConstants.SOCK_STREAM, 0)); result.put("network_socket_denied", false); }
                catch (Exception denied) { result.put("network_socket_denied", true); }
                try {
                    java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
                    result.put("parent_keystore_denied", !keys.containsAlias("nautilus.s5.synthetic.probe"));
                } catch (Exception denied) { result.put("parent_keystore_denied", true); }
                System.loadLibrary("python3.13");
                System.loadLibrary("nautilus_python_probe");
                result.put("python", new JSONObject(environmentOnly ? environment(scratch == null ? -1 : scratch.getFd(), bundle) : probe(marker)));
            } catch (Throwable error) {
                try { result.put("error", error.toString()); } catch (Exception ignored) {}
            }
            if (scratch != null) try { scratch.close(); } catch (Exception ignored) {}
            try {
                Message response = Message.obtain(null, 1); Bundle data = new Bundle(); data.putString("result", result.toString()); response.setData(data); reply.send(response);
            } catch (Exception ignored) { stopSelf(); }
        });
        return true;
    }));
    @Override public IBinder onBind(Intent intent) { return messenger.getBinder(); }
}
