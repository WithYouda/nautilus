package com.nautilus.pythonprobe;

import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.system.Os;
import java.io.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.zip.*;
import org.json.JSONObject;

/** Native-only launch metadata; no JavascriptInterface or exported component. */
public final class SyncPlatform {
    private static final String LIBRARY = "libnautilus_sync_v3.so";

    public static String inventoryScript(Context context) throws IOException {
        try (InputStream stream = context.getAssets().open("sync-inventory.js");
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] bytes = new byte[4096]; int count;
            while ((count = stream.read(bytes)) != -1) output.write(bytes, 0, count);
            return output.toString("UTF-8");
        }
    }

    public static String draftValues(Context context) {
        return new JSONObject(context.getSharedPreferences("device-drafts", Context.MODE_PRIVATE).getAll()).toString();
    }

    public static String launchMetadata(Context context) throws Exception {
        ApplicationInfo app = context.getApplicationInfo();
        File directory = new File(app.nativeLibraryDir).getCanonicalFile();
        File executable = new File(directory, LIBRARY).getCanonicalFile();
        if (!directory.equals(executable.getParentFile()) || !executable.isFile()
                || executable.canWrite() || directory.canWrite()) throw new SecurityException("sync package path");
        String actual;
        try (InputStream stream = new FileInputStream(executable)) { actual = digest(stream); }
        List<String> packages = new ArrayList<>();
        packages.add(app.sourceDir);
        if (app.splitSourceDirs != null) Collections.addAll(packages, app.splitSourceDirs);
        boolean matched = false;
        for (String path : packages) {
            try (ZipFile apk = new ZipFile(path)) {
                Enumeration<? extends ZipEntry> entries = apk.entries();
                while (entries.hasMoreElements()) {
                    ZipEntry entry = entries.nextElement();
                    if (!entry.getName().matches("lib/[^/]+/" + LIBRARY.replace(".", "\\."))) continue;
                    try (InputStream stream = apk.getInputStream(entry)) {
                        if (actual.equals(digest(stream))) matched = true;
                    }
                }
            }
        }
        if (!matched) throw new SecurityException("sync package digest");
        File ipc = new File(context.getCacheDir(), "s");
        if (!ipc.isDirectory() && !ipc.mkdir()) throw new IOException("sync private directory");
        ipc = ipc.getCanonicalFile();
        if (!ipc.getParentFile().equals(context.getCacheDir().getCanonicalFile())) throw new SecurityException("sync private path");
        Os.chmod(ipc.getPath(), 0700);
        return new JSONObject().put("executable", executable.getPath()).put("installed_sha256", actual)
                .put("ipc_parent", ipc.getPath()).toString();
    }

    private static String digest(InputStream stream) throws Exception {
        MessageDigest sha = MessageDigest.getInstance("SHA-256");
        byte[] buffer = new byte[65536]; int count;
        while ((count = stream.read(buffer)) != -1) sha.update(buffer, 0, count);
        StringBuilder result = new StringBuilder();
        for (byte value : sha.digest()) result.append(String.format(Locale.ROOT, "%02x", value & 255));
        return result.toString();
    }

    private SyncPlatform() {}
}
