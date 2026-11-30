package com.nautilus.runtime;

import android.Manifest;
import android.app.AppOpsManager;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.os.Process;
import android.os.SystemClock;
import android.provider.CalendarContract;
import android.provider.CalendarContract.Calendars;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import org.json.JSONArray;
import org.json.JSONObject;
import static com.nautilus.runtime.StudyDeviceCheck.*;

/** Uses ordinary system grants and a local-only calendar in the isolated emulator package. */
final class StudySystemDataCheck {
    static void usage(Instrumentation test, UiAutomation ui, Bundle report) throws Exception {
        Context context = test.getTargetContext();
        AppOpsManager ops = context.getSystemService(AppOpsManager.class);
        String id = start(test, "get_screen_time", StudyDeviceBridge.json("date", LocalDate.now().toString()));
        if (ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.getPackageName())
                != AppOpsManager.MODE_ALLOWED) {
            click(ui, "打开使用情况授权");
            click(ui, "学海无涯");
            click(ui, "Permit usage access");
            long end = SystemClock.elapsedRealtime() + 7000;
            while (SystemClock.elapsedRealtime() < end && ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS,
                    Process.myUid(), context.getPackageName()) != AppOpsManager.MODE_ALLOWED) Thread.sleep(100);
            backFromSettings(ui, test);
        }
        click(ui, "允许这一次");
        JSONObject reply = result(id);
        check(reply.optBoolean("ok"), "usage receipt " + reply.optString("code"));
        JSONArray apps = reply.getJSONArray("apps");
        report.putString("screen_time", "interactive_ms=" + reply.get("screen_interactive_ms")
                + ", app_records=" + apps.length()
                + ", largest_foreground_ms=" + (apps.length() == 0 ? 0 : apps.getJSONObject(0).getLong("foreground_ms")));
    }

    static void calendar(Instrumentation test, UiAutomation ui, Bundle report) throws Exception {
        Context context = test.getTargetContext();
        String account = "nautilus-study-fixture", name = "学习室本地测试日历";
        long startMs = (System.currentTimeMillis() / 1000 + 3600) * 1000, endMs = startMs + 600000;
        String title = "模拟练习-" + startMs;
        JSONObject values = StudyDeviceBridge.json("title", title, "start", startMs, "end", endMs);
        if (context.checkSelfPermission(Manifest.permission.WRITE_CALENDAR) != PackageManager.PERMISSION_GRANTED) {
            String setup = start(test, "calendar_create", values);
            click(ui, "选择日历");
            // Android can automatically grant the other member of an already approved permission group.
            Thread.sleep(1000);
            if (context.checkSelfPermission(Manifest.permission.WRITE_CALENDAR) != PackageManager.PERMISSION_GRANTED)
                click(ui, "Allow");
            long end = SystemClock.elapsedRealtime() + 5000;
            while (context.checkSelfPermission(Manifest.permission.WRITE_CALENDAR) != PackageManager.PERMISSION_GRANTED
                    && SystemClock.elapsedRealtime() < end) Thread.sleep(100);
            check(context.checkSelfPermission(Manifest.permission.WRITE_CALENDAR) == PackageManager.PERMISSION_GRANTED,
                    "system write permission was not granted");
            StudyDeviceBridge.cancel(setup);
        }
        // Only the app's explicit LOCAL fixture is writable by this check. Never select a synced account.
        ContentResolver resolver = context.getContentResolver();
        try (Cursor c = resolver.query(Calendars.CONTENT_URI, new String[]{Calendars._ID}, Calendars.ACCOUNT_NAME
                + "=? AND " + Calendars.ACCOUNT_TYPE + "=?", new String[]{account, CalendarContract.ACCOUNT_TYPE_LOCAL}, null)) {
            if (c == null || !c.moveToFirst()) {
                Uri uri = Calendars.CONTENT_URI.buildUpon()
                        .appendQueryParameter(CalendarContract.CALLER_IS_SYNCADAPTER, "true")
                        .appendQueryParameter(Calendars.ACCOUNT_NAME, account)
                        .appendQueryParameter(Calendars.ACCOUNT_TYPE, CalendarContract.ACCOUNT_TYPE_LOCAL).build();
                ContentValues local = new ContentValues();
                local.put(Calendars.ACCOUNT_NAME, account); local.put(Calendars.ACCOUNT_TYPE, CalendarContract.ACCOUNT_TYPE_LOCAL);
                local.put(Calendars.NAME, name); local.put(Calendars.CALENDAR_DISPLAY_NAME, name); local.put(Calendars.OWNER_ACCOUNT, account);
                local.put(Calendars.CALENDAR_ACCESS_LEVEL, Calendars.CAL_ACCESS_OWNER); local.put(Calendars.VISIBLE, 1);
                local.put(Calendars.SYNC_EVENTS, 1); local.put(Calendars.CALENDAR_COLOR, 0xff225588);
                local.put(Calendars.CALENDAR_TIME_ZONE, ZoneId.systemDefault().getId());
                check(resolver.insert(uri, local) != null, "unable to add private emulator calendar");
            }
        }
        String id = start(test, "calendar_create", values);
        click(ui, "选择日历");
        click(ui, name + " · " + account);
        JSONObject created = result(id);
        check(created.optLong("event_id") > 0, "calendar creation receipt " + created.optString("code"));
        id = start(test, "calendar_query", StudyDeviceBridge.json("start", startMs - 1000, "end", endMs + 1000));
        click(ui, "允许这一次");
        JSONArray events = result(id).getJSONArray("events");
        for (int i = 0; i < events.length(); i++) {
            JSONObject event = events.getJSONObject(i);
            if (title.equals(event.optString("title")) && Instant.parse(event.getString("start")).toEpochMilli() == startMs
                    && Instant.parse(event.getString("end")).toEpochMilli() == endMs) {
                report.putString("calendar_create", "created id=" + created.getLong("event_id") + " and found same title/start/end");
                return;
            }
        }
        throw new IllegalStateException("created event not returned in requested interval");
    }
}
