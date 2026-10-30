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
    private static native String proxyFile(int descriptor);
    private static native String proxyOpen(int descriptor);
    private static native String workspace(ExecutionWorkspaceBridge.Client endpoint, int mode, String directory);
    private static native void cancelWorkspace();
    private final Messenger messenger = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        if (message.what == 6) { cancelWorkspace(); return true; }
        Messenger reply = message.replyTo;
        final int workspaceMode = message.getData().getInt("workspaceMode", 0);
        final boolean workspaceOnly = message.what == 5;
        final IBinder workspaceEndpoint = message.getData().getBinder("workspace");
        boolean environmentOnly = message.what == 2;
        boolean proxyOnly = message.what == 3 || message.what == 4;
        boolean openOnly = message.what == 4;
        String bundle = message.getData().getString("bundle");
        ParcelFileDescriptor scratch = message.getData().getParcelable("scratch");
        String marker = message.getData().getString("marker");
        Executors.newSingleThreadExecutor().execute(() -> {
            JSONObject result = new JSONObject();
            try {
                result.put("uid", android.os.Process.myUid());
                if (workspaceOnly) {
                    System.loadLibrary("nautilus_execution_bridge");
                    result.put("workspace", new JSONObject(workspace(new ExecutionWorkspaceBridge.Client(workspaceEndpoint), workspaceMode, getApplicationInfo().nativeLibraryDir)));
                } else if (proxyOnly) {
                    System.loadLibrary("nautilus_execution_bridge");
                    result.put(openOnly ? "proxy_open" : "proxy_file", new JSONObject(openOnly ? proxyOpen(scratch.getFd()) : proxyFile(scratch.getFd())));
                } else {
                    try { Os.close(Os.socket(OsConstants.AF_INET, OsConstants.SOCK_STREAM, 0)); result.put("network_socket_denied", false); }
                    catch (Exception denied) { result.put("network_socket_denied", true); }
                    try {
                        java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
                        result.put("parent_keystore_denied", !keys.containsAlias("nautilus.s5.synthetic.probe"));
                    } catch (Exception denied) { result.put("parent_keystore_denied", true); }
                    System.loadLibrary("python3.13");
                    System.loadLibrary("nautilus_python_probe");
                    result.put("python", new JSONObject(environmentOnly ? environment(scratch == null ? -1 : scratch.getFd(), bundle) : probe(marker)));
                }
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
