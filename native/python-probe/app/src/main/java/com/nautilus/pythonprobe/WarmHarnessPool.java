package com.nautilus.pythonprobe;

import android.content.Context;
import android.os.SystemClock;
import java.io.BufferedInputStream;
import java.io.EOFException;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.SecureRandom;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

/** Pre-warms one libharness_runner.so Node.js child at t=0ms and hands it off via authenticated loopback relay. */
final class WarmHarnessPool {
    private static final String[] ALLOWED_ENV = {
        "PATH", "TMP", "TEMP", "TMPDIR", "LANG", "LC_ALL",
        "LD_LIBRARY_PATH", "ANDROID_ROOT", "ANDROID_DATA"
    };
    private static final SecureRandom RANDOM = new SecureRandom();
    private static final ExecutorService POOL = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r, "nautilus-warm-harness");
        t.setDaemon(true);
        return t;
    });

    private static final Object LOCK = new Object();
    private static Standby standby;
    private static volatile boolean closed;
    private static volatile long firstReadyElapsedMs = -1;
    private static File lastExecutable;
    private static File lastBridge;
    private static File lastCompileCache;

    private WarmHarnessPool() {}

    private static final class Standby {
        final Process process;
        final CountDownLatch readyLatch = new CountDownLatch(1);
        final long startedAtMs;
        volatile byte[] readyFrame;
        volatile Throwable error;
        volatile boolean claimed;

        Standby(Process process, long startedAtMs) {
            this.process = process;
            this.startedAtMs = startedAtMs;
        }
    }

    static void warmup(Context context, File bridgeScript, long processLaunchMs) {
        if (closed) return;
        try {
            String execPath = LocalRuntimeService.harnessExecutable();
            if (execPath == null || bridgeScript == null || !bridgeScript.isFile()) return;
            File execFile = new File(execPath);
            File cacheDir = ensureCompileCache(context);
            synchronized (LOCK) {
                lastExecutable = execFile;
                lastBridge = bridgeScript;
                lastCompileCache = cacheDir;
                if (standby != null && standby.process.isAlive() && standby.error == null) return;
                spawnLocked(execFile, bridgeScript, cacheDir, processLaunchMs);
            }
        } catch (Throwable failure) {
            android.util.Log.w("NautilusRuntime", "warm harness spawn skipped (" + failure.getClass().getSimpleName() + ")");
        }
    }

    static File ensureCompileCache(Context context) {
        File dir = new File(context.getNoBackupFilesDir(), "node-compile-cache");
        try {
            Files.createDirectories(dir.toPath());
            android.system.Os.chmod(dir.getAbsolutePath(), 0700);
        } catch (Throwable ignored) {}
        return dir;
    }

    static boolean isReady() {
        Standby current;
        synchronized (LOCK) { current = standby; }
        return current != null && current.readyFrame != null && current.process.isAlive();
    }

    static long firstReadyMs() {
        return firstReadyElapsedMs;
    }

    static String claimRelay() {
        Standby taken;
        File execFile, bridgeFile, cacheDir;
        synchronized (LOCK) {
            taken = standby;
            if (taken == null || !taken.process.isAlive() || taken.error != null) {
                standby = null;
                return null;
            }
            taken.claimed = true;
            standby = null;
            execFile = lastExecutable;
            bridgeFile = lastBridge;
            cacheDir = lastCompileCache;
        }
        try {
            ServerSocket server = new ServerSocket(0, 1, InetAddress.getByAddress(new byte[]{127, 0, 0, 1}));
            server.setSoTimeout(5000);
            int port = server.getLocalPort();
            String token = randomToken();
            POOL.execute(() -> serveRelay(server, token, taken));
            // Replenish standby in background after a short yield so active turn gets full CPU.
            if (!closed && execFile != null && bridgeFile != null) {
                POOL.execute(() -> {
                    try { Thread.sleep(1500); } catch (InterruptedException ignored) { return; }
                    synchronized (LOCK) {
                        if (!closed && standby == null) {
                            try { spawnLocked(execFile, bridgeFile, cacheDir, SystemClock.elapsedRealtime()); }
                            catch (Throwable ignored) {}
                        }
                    }
                });
            }
            return new JSONObject().put("port", port).put("token", token).toString();
        } catch (Throwable failure) {
            destroyQuietly(taken.process);
            return null;
        }
    }

    static void shutdown() {
        closed = true;
        Standby current;
        synchronized (LOCK) {
            current = standby;
            standby = null;
        }
        if (current != null) destroyQuietly(current.process);
    }

    private static void spawnLocked(File execFile, File bridgeFile, File cacheDir, long launchBaseMs) throws IOException {
        ProcessBuilder pb = new ProcessBuilder(execFile.getAbsolutePath(), bridgeFile.getAbsolutePath());
        Map<String, String> env = pb.environment();
        Map<String, String> hostEnv = System.getenv();
        env.clear();
        for (String name : ALLOWED_ENV) {
            String value = hostEnv.get(name);
            if (value != null) env.put(name, value);
        }
        if (cacheDir != null) env.put("NODE_COMPILE_CACHE", cacheDir.getAbsolutePath());
        long spawnMs = SystemClock.elapsedRealtime();
        Process proc = pb.start();
        Standby entry = new Standby(proc, spawnMs);
        standby = entry;

        // Always drain stderr without retaining arbitrary third-party text.
        POOL.execute(() -> {
            byte[] sink = new byte[8192];
            try (InputStream err = proc.getErrorStream()) {
                while (err.read(sink) != -1) { /* discard */ }
            } catch (IOException ignored) {}
        });

        // Read the single initial length-prefixed {"op":"ready","protocol":1} frame.
        POOL.execute(() -> {
            try {
                InputStream stdout = proc.getInputStream();
                byte[] header = readExact(stdout, 4);
                int len = ((header[0] & 0xff) << 24) | ((header[1] & 0xff) << 16)
                        | ((header[2] & 0xff) << 8) | (header[3] & 0xff);
                if (len <= 0 || len > 65536) throw new IOException("Invalid harness ready frame");
                byte[] body = readExact(stdout, len);
                JSONObject frame = new JSONObject(new String(body, StandardCharsets.UTF_8));
                if (!"ready".equals(frame.optString("op")) || frame.optInt("protocol", -1) != 1) {
                    throw new IOException("Unexpected harness startup frame");
                }
                byte[] full = new byte[4 + len];
                System.arraycopy(header, 0, full, 0, 4);
                System.arraycopy(body, 0, full, 4, len);
                entry.readyFrame = full;
                long now = SystemClock.elapsedRealtime();
                long elapsedFromSpawn = now - spawnMs;
                long elapsedFromLaunch = now - launchBaseMs;
                if (firstReadyElapsedMs < 0) firstReadyElapsedMs = elapsedFromLaunch;
                LocalRuntimeService.recordHostTime("harness-ready", elapsedFromLaunch);
                LocalRuntimeService.recordHostTime("harness-spawn", elapsedFromSpawn);
            } catch (Throwable failure) {
                entry.error = failure;
                destroyQuietly(proc);
                synchronized (LOCK) {
                    if (standby == entry) standby = null;
                }
            } finally {
                entry.readyLatch.countDown();
            }
        });
    }

    private static void serveRelay(ServerSocket server, String expectedToken, Standby entry) {
        Socket client = null;
        try (ServerSocket srv = server) {
            client = srv.accept();
            client.setTcpNoDelay(true);
            client.setSoTimeout(3000);
            BufferedInputStream sockIn = new BufferedInputStream(client.getInputStream());
            StringBuilder line = new StringBuilder(64);
            int ch;
            while ((ch = sockIn.read()) != -1) {
                if (ch == '\n') break;
                if (line.length() > 128) throw new SecurityException("Token too long");
                line.append((char) ch);
            }
            if (!expectedToken.equals(line.toString().trim())) {
                throw new SecurityException("Invalid warm harness relay token");
            }
            client.setSoTimeout(0);
            if (!entry.readyLatch.await(15, TimeUnit.SECONDS) || entry.readyFrame == null) {
                throw new IOException("Warm harness did not become ready");
            }
            OutputStream sockOut = client.getOutputStream();
            sockOut.write(entry.readyFrame);
            sockOut.flush();

            Socket finalClient = client;
            Thread up = new Thread(() -> {
                try (OutputStream procIn = entry.process.getOutputStream()) {
                    byte[] buf = new byte[16384];
                    int n;
                    while ((n = sockIn.read(buf)) != -1) {
                        procIn.write(buf, 0, n);
                        procIn.flush();
                    }
                } catch (IOException ignored) {}
            }, "nautilus-harness-in");
            up.setDaemon(true);
            up.start();

            try (InputStream procOut = entry.process.getInputStream()) {
                byte[] buf = new byte[16384];
                int n;
                while ((n = procOut.read(buf)) != -1) {
                    sockOut.write(buf, 0, n);
                    sockOut.flush();
                }
            } catch (IOException ignored) {}

            try { finalClient.shutdownOutput(); } catch (IOException ignored) {}
            up.join(1000);
        } catch (Throwable ignored) {
        } finally {
            if (client != null) {
                try { client.close(); } catch (IOException ignored) {}
            }
            reapChild(entry.process);
        }
    }

    private static void reapChild(Process process) {
        try { process.getOutputStream().close(); } catch (IOException ignored) {}
        try {
            if (!process.waitFor(2, TimeUnit.SECONDS)) {
                process.destroy();
                if (!process.waitFor(2, TimeUnit.SECONDS)) process.destroyForcibly();
            }
        } catch (InterruptedException ignored) {
            process.destroyForcibly();
        }
    }

    private static void destroyQuietly(Process process) {
        try { process.destroyForcibly(); } catch (Throwable ignored) {}
    }

    private static byte[] readExact(InputStream in, int count) throws IOException {
        byte[] out = new byte[count];
        int offset = 0;
        while (offset < count) {
            int n = in.read(out, offset, count - offset);
            if (n < 0) throw new EOFException();
            offset += n;
        }
        return out;
    }

    private static String randomToken() {
        byte[] bytes = new byte[16];
        RANDOM.nextBytes(bytes);
        StringBuilder sb = new StringBuilder(32);
        for (byte b : bytes) {
            sb.append(Character.forDigit((b >>> 4) & 0xf, 16));
            sb.append(Character.forDigit(b & 0xf, 16));
        }
        return sb.toString();
    }
}
