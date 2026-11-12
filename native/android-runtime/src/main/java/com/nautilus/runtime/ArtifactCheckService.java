package com.nautilus.runtime;

import android.app.Service;
import android.content.Intent;
import android.os.*;
import android.webkit.WebView;
import androidx.webkit.ProcessGlobalConfig;
import androidx.webkit.WebViewFeature;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Private verifier process, with no chat page, app cookies or native JavaScript bridge. */
public final class ArtifactCheckService extends Service {
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private boolean available;
    private final Messenger endpoint = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        Messenger receiver = message.replyTo;
        ParcelFileDescriptor input = message.getData().getParcelable("input");
        if (input != null && receiver != null) worker.execute(() -> run(input, receiver));
        return true;
    }));

    @Override public void onCreate() {
        super.onCreate();
        if (Build.VERSION.SDK_INT >= 28) {
            WebView.setDataDirectorySuffix("artifact-check");
            available = true;
        } else if (WebViewFeature.isStartupFeatureSupported(this, WebViewFeature.STARTUP_FEATURE_SET_DATA_DIRECTORY_SUFFIX)) {
            ProcessGlobalConfig.apply(new ProcessGlobalConfig().setDataDirectorySuffix(this, "artifact-check"));
            available = true;
        }
        File[] stale = getCacheDir().listFiles((dir, name) -> name.startsWith("artifact-view-") && name.endsWith(".mht"));
        if (stale != null) for (File file : stale) file.delete();
    }

    private void run(ParcelFileDescriptor input, Messenger receiver) {
        String result = "";
        try (InputStream reader = new ParcelFileDescriptor.AutoCloseInputStream(input);
             ByteArrayOutputStream data = new ByteArrayOutputStream()) {
            if (!available) throw new IOException("Isolated WebView profile unavailable");
            byte[] chunk = new byte[8192];
            int count;
            while ((count = reader.read(chunk)) != -1) {
                if (data.size() + count > 1_100_000) throw new IOException("Check exceeds input limit");
                data.write(chunk, 0, count);
            }
            if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
            try (ArtifactView view = new ArtifactView(this)) {
                view.setProgressReceiver(receiver);
                result = Python.getInstance().getModule("android_artifact_view").callAttr("check",
                    view, data.toString(StandardCharsets.UTF_8.name())).toString();
            }
        } catch (Exception error) { /* The caller records a failed host receipt. */ }
        Message response = Message.obtain(null, 1);
        response.getData().putString("result", result);
        try { receiver.send(response); } catch (RemoteException ignored) { }
    }
    @Override public IBinder onBind(Intent intent) { return endpoint.getBinder(); }
    @Override public void onDestroy() {
        worker.shutdownNow();
        super.onDestroy();
        // This process owns only the verifier. A canceled runaway script must stop with the binding.
        android.os.Process.killProcess(android.os.Process.myPid());
    }
}
