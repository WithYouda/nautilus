package com.nautilus.pythonprobe;

import android.app.Service;
import android.content.Intent;
import android.os.*;
import java.util.concurrent.Executors;

/** Isolated UID supervisor. Arbitrary code runs only after native fork/exec. */
public class PythonWorkerService extends Service {
    private static native int execute(String directory, int input, int output, int memory, int seconds);
    private static native int executeMuslProbe(String directory, int input, int output, int memory, int seconds, int mode);
    private static native void cancel();
    private boolean started;
    private final Messenger requests = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        if (message.what == 2) { cancel(); return true; }
        if (started) return true;
        started = true;
        Bundle data = message.getData(); Messenger reply = message.replyTo;
        ParcelFileDescriptor input = data.getParcelable("input"), output = data.getParcelable("output");
        String directory = data.getString("directory"); int memory = data.getInt("memory"), seconds = data.getInt("seconds");
        int muslProbe = data.getInt("muslProbe");
        Executors.newSingleThreadExecutor().execute(() -> {
            int status = 125;
            try { status = muslProbe != 0 ? executeMuslProbe(directory, input.getFd(), output.getFd(), memory, seconds, muslProbe)
                                    : execute(directory, input.getFd(), output.getFd(), memory, seconds); }
            finally {
                try { input.close(); } catch (Exception ignored) {}
                try { output.close(); } catch (Exception ignored) {}
                try { Message result = Message.obtain(null, 1, status, android.os.Process.myUid()); reply.send(result); } catch (Exception ignored) {}
            }
        });
        return true;
    }));
    @Override public void onCreate() { super.onCreate(); System.loadLibrary("nautilus_execution_bridge"); }
    @Override public IBinder onBind(Intent intent) { return requests.getBinder(); }
    @Override public void onDestroy() { cancel(); super.onDestroy(); android.os.Process.killProcess(android.os.Process.myPid()); }
}
