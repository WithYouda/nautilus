package com.nautilus.runtime;

import android.content.Context;
import android.os.*;
import android.view.*;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputConnection;
import android.webkit.*;
import java.io.*;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/** The Python grader calls these methods from the verifier's worker thread. */
public final class ArtifactView implements AutoCloseable {
    public final String origin = "https://" + UUID.randomUUID() + ".artifact-check.invalid";
    private final Context context;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ParcelFileDescriptor archive;
    private final String archivePath;
    private volatile Messenger progressReceiver;
    private WebView view;
    private volatile boolean gone;
    private final int width, height;
    private long lastTap;
    private float lastX, lastY;

    ArtifactView(Context context) throws Exception {
        this.context = context;
        float density = context.getResources().getDisplayMetrics().density;
        width = Math.round(390 * density);
        height = Math.round(844 * density);
        File file = File.createTempFile("artifact-view-", ".mht", context.getCacheDir());
        try {
            archive = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_WRITE);
        } finally {
            if (!file.delete()) throw new IOException("Cannot unlink private verification snapshot");
        }
        // The browser and grader run in the same process. Even a force-stop
        // releases the last descriptor without leaving a recoverable cache file.
        archivePath = "/proc/self/fd/" + archive.getFd();
        try { this.<Boolean>onUI(done -> { open(); done.accept(true); }); }
        catch (Exception error) { close(); throw error; }
    }
    private <T> T onUI(Consumer<Consumer<T>> action) throws Exception {
        CompletableFuture<T> future = new CompletableFuture<>();
        main.post(() -> {
            try { action.accept(future::complete); }
            catch (RuntimeException error) { future.completeExceptionally(error); }
        });
        return future.get(6, TimeUnit.SECONDS);
    }
    private void open() {
        view = new WebView(context);
        view.getSettings().setJavaScriptEnabled(true);
        view.getSettings().setDomStorageEnabled(true);
        view.getSettings().setAllowFileAccess(false);
        view.getSettings().setAllowContentAccess(false);
        view.getSettings().setBlockNetworkLoads(true);
        view.getSettings().setSupportZoom(false);
        view.getSettings().setCacheMode(WebSettings.LOAD_NO_CACHE);
        CookieManager.getInstance().setAcceptCookie(false); // Dedicated process/profile.
        view.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView web, WebResourceRequest request) { return true; }
            @Override public boolean onRenderProcessGone(WebView web, RenderProcessGoneDetail detail) {
                gone = true; web.destroy(); view = null; return true;
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView web, WebResourceRequest request) {
                String url = request.getUrl().toString(), name = null, type = null;
                if (url.equals(origin + "/")) { name = "artifact-check/index.html"; type = "text/html"; }
                if (url.equals(origin + "/host.js") || url.equals(origin + "/observer.js")) {
                    name = "artifact-check" + request.getUrl().getPath(); type = "text/javascript";
                }
                if (url.equals(origin + "/style.css")) { name = "artifact-check/style.css"; type = "text/css"; }
                String path = request.getUrl().getPath();
                if (path != null && url.equals(origin + path) &&
                    path.matches("/generative-libraries/(three|orbit-controls|d3|chart-js|gsap)\\.js")) {
                    name = path.substring(1); type = "text/javascript";
                }
                if (name != null && request.getMethod().equals("GET")) {
                    try { return new WebResourceResponse(type,"UTF-8",context.getAssets().open(name)); }
                    catch (IOException ignored) { }
                }
                return new WebResourceResponse("text/plain","UTF-8",403,"Blocked",null,new ByteArrayInputStream(new byte[0]));
            }
        });
        view.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                     View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY));
        view.layout(0, 0, width, height);
        view.loadUrl(origin + "/");
    }
    public String evaluate(String script) throws Exception {
        if (gone) throw new IOException("Renderer stopped");
        return onUI(done -> view.evaluateJavascript(script, done::accept));
    }
    public void setProgressReceiver(Messenger receiver) { progressReceiver = receiver; }
    public void reportProgress(String event) {
        Messenger receiver = progressReceiver;
        if (receiver == null) return;
        Message message = Message.obtain(null, 2);
        message.getData().putString("progress", event);
        try { receiver.send(message); } catch (RemoteException ignored) { }
    }
    public String snapshot() throws Exception {
        if (gone) throw new IOException("Renderer stopped");
        String path = onUI(done -> view.saveWebArchive(archivePath, false, done::accept));
        if (path == null) throw new IOException("Could not observe work");
        return path;
    }
    public void reload() throws Exception {
        this.<Boolean>onUI(done -> { view.reload(); done.accept(true); });
    }
    public void tap(double fx, double fy) throws Exception {
        float x = (float)(fx * width), y = (float)(fy * width);
        if (!(x >= 0 && x < width && y >= 0 && y < height)) throw new IOException("Target outside viewport");
        // Check plans specify separate taps. A second tap on the same control
        // must not become a system double-tap/zoom, even across a fast reload.
        int slop = ViewConfiguration.get(context).getScaledDoubleTapSlop();
        long pause = lastTap + ViewConfiguration.getDoubleTapTimeout() + 1 - SystemClock.uptimeMillis();
        if (pause > 0 && Math.abs(x-lastX) <= slop && Math.abs(y-lastY) <= slop) Thread.sleep(pause);
        this.<Boolean>onUI(done -> view.postVisualStateCallback(0, new WebView.VisualStateCallback() {
            @Override public void onComplete(long ignored) { done.accept(true); }
        }));
        this.<Boolean>onUI(done -> {
            long start = SystemClock.uptimeMillis();
            for (int action : new int[]{MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP}) {
                MotionEvent event = MotionEvent.obtain(start,SystemClock.uptimeMillis(),action,x,y,0);
                event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
                view.dispatchTouchEvent(event); event.recycle();
            }
            lastTap = SystemClock.uptimeMillis(); lastX = x; lastY = y;
            done.accept(true);
        });
    }
    public boolean fill(String text) throws Exception {
        return onUI(done -> {
            InputConnection input = view.onCreateInputConnection(new EditorInfo());
            if (input == null) { done.accept(false); return; }
            input.performContextMenuAction(android.R.id.selectAll);
            done.accept(input.commitText(text, 1));
        });
    }
    @Override public void close() {
        try { archive.close(); } catch (IOException ignored) { }
        main.post(() -> { if (view != null) { view.destroy(); view = null; } });
    }
}
