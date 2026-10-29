package com.nautilus.pythonprobe;

import android.content.*;
import android.os.*;
import org.json.JSONObject;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;

/** Private host-side pipe transport. Only bounded output files cross back to Python. */
public final class PythonProcessHost {
    private static Context context;
    private static final ConcurrentHashMap<String, Job> jobs = new ConcurrentHashMap<>();
    public static synchronized void initialize(Context value) {
        if (context != null) return;
        context = value.getApplicationContext();
        File directory = new File(context.getCacheDir(), "python-executions");
        File[] stale = directory.listFiles();
        if (stale != null) for (File file : stale) if (file.getName().startsWith("output-") && file.getName().endsWith(".json")) file.delete();
    }
    private static final class Job {
        volatile Messenger remote; volatile ServiceConnection connection;
        volatile boolean bound, canceled, resourceExceeded;
        final CompletableFuture<Integer> result = new CompletableFuture<>();
        int uid;
    }
    public static void stop(String id) {
        Job job = jobs.get(id); if (job == null) return; job.canceled = true;
        Messenger remote = job.remote;
        if (remote != null) try { remote.send(Message.obtain(null, 2)); } catch (Exception ignored) {}
    }
    public static String run(String id, String payload, int memory, int seconds) throws Exception {
        return run(id, payload, memory, seconds, 0);
    }
    public static String runMuslProbe(String id, int memory, int seconds) throws Exception {
        if (context == null || !context.getPackageName().equals("com.nautilus.pythonprobe")) throw new SecurityException();
        return run(id, "", memory, seconds, 1);
    }
    public static String runMuslScienceProbe(String id, int memory, int seconds) throws Exception {
        if (context == null || !context.getPackageName().equals("com.nautilus.pythonprobe")) throw new SecurityException();
        return run(id, "", memory, seconds, 2);
    }
    private static String run(String id, String payload, int memory, int seconds, int muslProbe) throws Exception {
        Job job = new Job();
        if (context == null || jobs.putIfAbsent(id, job) != null) throw new IllegalStateException("执行器尚未准备好。");
        File directory = new File(context.getCacheDir(), "python-executions"); directory.mkdirs();
        File outputFile = File.createTempFile("output-", ".json", directory);
        ParcelFileDescriptor[] input = ParcelFileDescriptor.createPipe(), output = ParcelFileDescriptor.createPipe();
        ExecutorService io = Executors.newFixedThreadPool(2);
        long deadline = SystemClock.elapsedRealtime() + seconds * 1000L;
        try {
            Messenger reply = new Messenger(new Handler(Looper.getMainLooper(), message -> {
                job.uid = message.arg2; job.result.complete(message.arg1); return true;
            }));
            job.connection = new ServiceConnection() {
                @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                    job.remote = new Messenger(binder);
                    if (job.canceled) { job.result.complete(143); return; }
                    try {
                        Bundle data = new Bundle(); data.putParcelable("input", input[0]); data.putParcelable("output", output[1]);
                        data.putString("directory", context.getApplicationInfo().nativeLibraryDir); data.putInt("memory", memory); data.putInt("seconds", seconds);
                        data.putInt("muslProbe", muslProbe);
                        Message request = Message.obtain(null, 1); request.setData(data); request.replyTo = reply;
                        job.remote.send(request); input[0].close(); output[1].close();
                    } catch (Exception failure) { job.result.completeExceptionally(failure); }
                }
                @Override public void onServiceDisconnected(ComponentName name) { job.result.complete(137); }
            };
            job.bound = context.bindService(new Intent(context, PythonWorkerService.class), job.connection, Context.BIND_AUTO_CREATE);
            if (!job.bound) throw new IllegalStateException("无法启动隔离执行器。");
            Future<?> writer = io.submit(() -> {
                try (OutputStream stream = new ParcelFileDescriptor.AutoCloseOutputStream(input[1])) { stream.write(payload.getBytes(StandardCharsets.UTF_8)); }
                catch (IOException ignored) { /* A failed or canceled child may stop reading. */ }
            });
            Future<Long> reader = io.submit(() -> {
                long total = 0;
                try (InputStream stream = new ParcelFileDescriptor.AutoCloseInputStream(output[0]); OutputStream file = new FileOutputStream(outputFile)) {
                    byte[] buffer = new byte[65536]; int count;
                    while ((count = stream.read(buffer)) >= 0) {
                        total += count;
                        if (total > memory * 1024L * 1024L) { job.resourceExceeded = true; stop(id); throw new IOException("执行输出超过内存预算。"); }
                        file.write(buffer, 0, count);
                    }
                }
                return total;
            });
            int status;
            try { status = job.result.get(Math.max(1, deadline-SystemClock.elapsedRealtime()), TimeUnit.MILLISECONDS); }
            catch (TimeoutException timeout) { stop(id); status = 124; }
            if (status == 124 || job.canceled) { output[1].close(); input[0].close(); input[1].close(); }
            try { reader.get(Math.max(1, deadline-SystemClock.elapsedRealtime()), TimeUnit.MILLISECONDS); }
            catch (Exception failure) { stop(id); if (status == 0) status = 137; }
            if (job.resourceExceeded) status = 137;
            else if (job.canceled && status != 124) status = 143;
            return new JSONObject().put("status", status).put("output", outputFile.getAbsolutePath()).put("uid", job.uid).toString();
        } catch (Exception failure) {
            outputFile.delete(); throw failure;
        } finally {
            stop(id);
            if (job.bound) context.unbindService(job.connection);
            for (ParcelFileDescriptor descriptor : new ParcelFileDescriptor[] {input[0], input[1], output[0], output[1]}) try { descriptor.close(); } catch (Exception ignored) {}
            io.shutdownNow(); jobs.remove(id, job);
        }
    }
}
