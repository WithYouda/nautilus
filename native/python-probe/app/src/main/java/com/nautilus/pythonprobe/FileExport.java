package com.nautilus.pythonprobe;

import android.app.Activity;
import android.content.Intent;
import android.content.ContentValues;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.widget.Toast;
import java.io.*;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Copies one explicitly selected export into a document created by the system picker. */
final class FileExport {
    static final int SAVE_FILE = 44;
    private final Activity activity;
    private final String origin;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private Job pending;
    private static final class Job {
        String url;
        byte[] text;
    }
    FileExport(Activity activity, String origin) { this.activity = activity; this.origin = origin; }
    void download(String url, String disposition, String mime) {
        Uri uri = Uri.parse(url);
        if (!origin.equals(uri.getScheme() + "://" + uri.getAuthority())
                || !uri.getPath().startsWith("/api/materials/") || !uri.getPath().endsWith("/original")) {
            notice("无法保存此文件"); return;
        }
        String name = URLUtil.guessFileName(url, disposition, mime);
        if (disposition != null) {
            java.util.regex.Matcher match = java.util.regex.Pattern.compile("filename\\*=UTF-8''([^;]+)", java.util.regex.Pattern.CASE_INSENSITIVE).matcher(disposition);
            if (match.find()) name = Uri.decode(match.group(1));
        }
        Job job = new Job(); job.url = url;
        choose(job, name, mime == null ? "application/octet-stream" : mime);
    }
    void json(String name, String content) {
        Job job = new Job(); job.text = content.getBytes(StandardCharsets.UTF_8);
        choose(job, name, "application/json");
    }
    static boolean acceptsImage(String mime, String encoded) {
        return mime != null && mime.matches("image/(png|jpeg|gif|webp|avif)")
            && encoded != null && !encoded.isEmpty() && encoded.length() <= 4 * ((32 * 1024 * 1024 + 2) / 3);
    }
    void image(String filename, String mime, String encoded, boolean direct) {
        if (!acceptsImage(mime, encoded)) return;
        worker.execute(() -> {
            Uri created = null;
            try {
                byte[] bytes = Base64.decode(encoded, Base64.NO_WRAP);
                String ext = mime.substring("image/".length()).replace("jpeg", "jpg");
                String base = filename.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_").replaceFirst("(?i)\\.(png|jpe?g|gif|webp|avif)$", "");
                String name = (base.trim().isEmpty() ? "图片" : base.substring(0, Math.min(170, base.length()))) + "." + ext;
                if (!direct || Build.VERSION.SDK_INT < 29) {
                    Job job = new Job(); job.text = bytes;
                    activity.runOnUiThread(() -> { if (!activity.isDestroyed()) choose(job, name, mime); });
                    return;
                }
                ContentValues values = new ContentValues();
                values.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
                values.put(MediaStore.MediaColumns.MIME_TYPE, mime);
                values.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
                values.put(MediaStore.MediaColumns.IS_PENDING, 1);
                created = activity.getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                if (created == null) throw new IOException("download unavailable");
                try (OutputStream stream = activity.getContentResolver().openOutputStream(created, "w")) {
                    if (stream == null) throw new IOException("download unavailable");
                    stream.write(bytes);
                }
                values.clear(); values.put(MediaStore.MediaColumns.IS_PENDING, 0);
                if (activity.getContentResolver().update(created, values, null, null) != 1) throw new IOException("download not published");
                activity.runOnUiThread(() -> notice("图片已保存到下载"));
            } catch (IOException | RuntimeException error) {
                if (created != null) {
                    try { activity.getContentResolver().delete(created, null, null); } catch (RuntimeException ignored) {}
                }
                activity.runOnUiThread(() -> notice("图片保存失败，请重试"));
            }
        });
    }
    private void choose(Job job, String name, String mime) {
        if (pending != null) { notice("请先完成当前保存"); return; }
        pending = job;
        String safe = name.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_");
        if (safe.trim().isEmpty()) safe = "Nautilus-export";
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
            .setType(mime).putExtra(Intent.EXTRA_TITLE, safe);
        try { activity.startActivityForResult(intent, SAVE_FILE); }
        catch (android.content.ActivityNotFoundException error) { pending = null; notice("无法打开保存位置"); }
    }
    void result(int result, Intent data) {
        Job job = pending;
        if (job == null) return;
        if (result != Activity.RESULT_OK || data == null || data.getData() == null) { pending = null; return; }
        Uri destination = data.getData();
        String cookie = job.url == null ? null : CookieManager.getInstance().getCookie(origin);
        worker.execute(() -> {
            HttpURLConnection connection = null;
            boolean success = false;
            try {
                InputStream source;
                if (job.text != null) source = new ByteArrayInputStream(job.text);
                else {
                    connection = (HttpURLConnection) new URL(job.url).openConnection();
                    connection.setInstanceFollowRedirects(false); connection.setConnectTimeout(15000); connection.setReadTimeout(30000);
                    if (cookie != null) connection.setRequestProperty("Cookie", cookie);
                    if (connection.getResponseCode() != 200) throw new IOException("export unavailable");
                    source = connection.getInputStream();
                }
                try (InputStream input = source; OutputStream output = activity.getContentResolver().openOutputStream(destination, "wt")) {
                    if (output == null) throw new IOException("destination unavailable");
                    byte[] buffer = new byte[32768]; int count;
                    while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                }
                success = true;
            } catch (Exception error) {
                try { DocumentsContract.deleteDocument(activity.getContentResolver(), destination); } catch (Exception ignored) { }
            } finally { if (connection != null) connection.disconnect(); }
            boolean saved = success;
            activity.runOnUiThread(() -> { pending = null; notice(saved ? "文件已保存" : "保存失败，请重试"); });
        });
    }
    private void notice(String text) {
        if (!activity.isFinishing() && !activity.isDestroyed()) Toast.makeText(activity, text, Toast.LENGTH_SHORT).show();
    }
    void close() { worker.shutdown(); }
}
