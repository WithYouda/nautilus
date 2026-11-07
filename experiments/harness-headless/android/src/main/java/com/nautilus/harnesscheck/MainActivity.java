package com.nautilus.harnesscheck;

import android.app.Activity;
import android.os.Bundle;
import android.os.Debug;
import android.os.SystemClock;
import android.widget.TextView;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.TimeUnit;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Isolated engineering probe. It cannot read the production app's files or credentials. */
public final class MainActivity extends Activity {
    private static final AtomicBoolean started = new AtomicBoolean();
    private static native int runNode(String script, String output, String cache, String log);
    private TextView label;
    private boolean childMode;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        childMode = getIntent().getBooleanExtra("subprocess", false);
        label = new TextView(this);
        label.setPadding(24, 40, 24, 24);
        label.setText("Nautilus Harness：本机核心检查运行中");
        setContentView(label);
        if (started.compareAndSet(false, true)) new Thread(this::runProbe, "harness-probe").start();
        else label.setText("检查已启动；结果保存在本检查包内。");
    }

    private void runProbe() {
        JSONObject result = new JSONObject();
        File root = getNoBackupFilesDir();
        long start = SystemClock.elapsedRealtime();
        try {
            for (String name : new String[]{"report.json", "host.json", "host-error.txt", "native.log"}) {
                File previous = new File(root, name);
                if (previous.exists() && !previous.delete()) throw new Exception("Cannot reset prior probe result");
            }
            File codeRoot = new File(root, "headless");
            unpack(codeRoot);
            result.put("unpack_ms", SystemClock.elapsedRealtime() - start);
            File script = new File(codeRoot, "smoke.mjs");
            result.put("before_library_pss_kib", Debug.getPss());
            result.put("host_mode", childMode ? "child-process" : "jni");
            if (!childMode) {
                long loadStart = SystemClock.elapsedRealtime();
                System.loadLibrary("c++_shared");
                System.loadLibrary("node");
                System.loadLibrary("harness_probe");
                result.put("library_load_ms", SystemClock.elapsedRealtime() - loadStart);
                result.put("after_library_pss_kib", Debug.getPss());
            }
            long executionStart = SystemClock.elapsedRealtime();
            int code = childMode ? runChild(script, root) : runNode(script.getAbsolutePath(),
                new File(root, "report.json").getAbsolutePath(), getCacheDir().getAbsolutePath(),
                new File(root, "native.log").getAbsolutePath());
            result.put("exit_code", code);
            result.put("node_execution_ms", SystemClock.elapsedRealtime() - executionStart);
            result.put("after_execution_pss_kib", Debug.getPss());
            result.put("host_total_ms", SystemClock.elapsedRealtime() - start);
            result.put("pid", android.os.Process.myPid());
            result.put("product_integration", false);
            try (FileOutputStream output = new FileOutputStream(new File(root, "host.json"))) {
                output.write(result.toString(2).getBytes(StandardCharsets.UTF_8));
            }
            runOnUiThread(() -> label.setText(code == 0 ? "Nautilus Harness：本机三项检查通过" : "检查未通过，请查看结果。"));
        } catch (Throwable error) {
            try (FileOutputStream output = new FileOutputStream(new File(root, "host-error.txt"))) {
                output.write(error.toString().getBytes(StandardCharsets.UTF_8));
            } catch (Exception ignored) { /* The UI still reports the failure. */ }
            runOnUiThread(() -> label.setText("检查未通过：" + error));
        }
    }

    private int runChild(File script, File root) throws Exception {
        File directory = new File(getApplicationInfo().nativeLibraryDir).getCanonicalFile();
        File executable = new File(directory, "libharness_runner.so").getCanonicalFile();
        if (!executable.getParentFile().equals(directory) || !executable.isFile()
                || executable.canWrite() || directory.canWrite()) throw new SecurityException("Invalid installed runner");
        ProcessBuilder builder = new ProcessBuilder(executable.getAbsolutePath(), script.getAbsolutePath(),
            "--output", new File(root, "report.json").getAbsolutePath());
        builder.environment().put("TMPDIR", getCacheDir().getAbsolutePath());
        builder.redirectErrorStream(true).redirectOutput(new File(root, "native.log"));
        Process child = builder.start();
        if (!child.waitFor(30, TimeUnit.SECONDS)) {
            child.destroyForcibly();
            child.waitFor();
            throw new Exception("Probe child exceeded 30 seconds");
        }
        return child.exitValue();
    }

    private void unpack(File destination) throws Exception {
        if (!destination.isDirectory() && !destination.mkdirs()) throw new Exception("Cannot create code directory");
        String prefix = destination.getCanonicalPath() + File.separator;
        try (ZipInputStream input = new ZipInputStream(getAssets().open("headless.zip"))) {
            ZipEntry entry;
            byte[] buffer = new byte[65536];
            while ((entry = input.getNextEntry()) != null) {
                File file = new File(destination, entry.getName());
                if (!file.getCanonicalPath().startsWith(prefix)) throw new Exception("Invalid code archive path");
                if (entry.isDirectory()) {
                    if (!file.isDirectory() && !file.mkdirs()) throw new Exception("Cannot create package directory");
                } else {
                    File parent = file.getParentFile();
                    if (!parent.isDirectory() && !parent.mkdirs()) throw new Exception("Cannot create package directory");
                    try (FileOutputStream output = new FileOutputStream(file)) {
                        int count;
                        while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                    }
                }
                input.closeEntry();
            }
        }
    }
}
