package com.nautilus.pythonprobe;

import android.app.Activity;
import android.content.Intent;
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
