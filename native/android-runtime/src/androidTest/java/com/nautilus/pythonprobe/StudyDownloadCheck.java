package com.nautilus.pythonprobe;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.ContentResolver;
import android.content.Intent;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.SystemClock;
import android.provider.MediaStore;
import android.util.Base64;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.util.Arrays;
import java.util.UUID;

/** Exercise the native destination of the study-room download button on an isolated installation. */
public final class StudyDownloadCheck {
    public static void run(Instrumentation test, Bundle result) throws Exception {
        Intent open = new Intent(test.getTargetContext(), LocalAppActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        Activity activity = test.startActivitySync(open);
        FileExport exporter = new FileExport(activity, "http://127.0.0.1");
        String name = "课堂标注-" + UUID.randomUUID() + ".png";
        String encoded = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aXioAAAAASUVORK5CYII=";
        ContentResolver resolver = activity.getContentResolver();
        Uri created = null;
        try {
            test.runOnMainSync(() -> exporter.image(name, "image/png", encoded, true));
            long end = SystemClock.elapsedRealtime() + 8000;
            while (created == null && SystemClock.elapsedRealtime() < end) {
                try (Cursor c = resolver.query(MediaStore.Downloads.EXTERNAL_CONTENT_URI, new String[]{"_id", "is_pending"},
                        "_display_name=? AND is_pending=0", new String[]{name}, null)) {
                    if (c != null && c.moveToFirst()) created = Uri.withAppendedPath(MediaStore.Downloads.EXTERNAL_CONTENT_URI, c.getString(0));
                }
                if (created == null) SystemClock.sleep(100);
            }
            if (created == null) throw new AssertionError("download did not arrive");
            try (InputStream in = resolver.openInputStream(created); ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[256]; int count;
                while ((count = in.read(buffer)) != -1) out.write(buffer, 0, count);
                if (!Arrays.equals(out.toByteArray(), Base64.decode(encoded, Base64.NO_WRAP))) throw new AssertionError("download bytes changed");
            }
            result.putString("picture_download", "PNG bytes preserved in Android Downloads");
        } finally {
            if (created != null) resolver.delete(created, null, null);
            exporter.close();
            test.runOnMainSync(activity::finish);
        }
    }
    private StudyDownloadCheck() {}
}
