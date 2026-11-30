package com.nautilus.runtime;

import android.app.usage.UsageEvents;
import android.app.usage.UsageStats;
import android.app.usage.UsageStatsManager;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.net.Uri;
import android.os.Build;
import android.os.PowerManager;
import android.provider.CalendarContract.Calendars;
import android.provider.CalendarContract.Events;
import android.provider.CalendarContract.Instances;
import org.json.JSONArray;
import org.json.JSONObject;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

final class StudyDeviceData {
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();

    private static void run(StudyDeviceBridge.Request r, Runnable work) {
        IO.execute(() -> {
            if (!r.live()) return;
            try { work.run(); }
            catch (SecurityException e) { r.fail("device_permission_denied", "设备未授予所需权限。"); }
            catch (RuntimeException e) { r.fail("device_read_failed", "设备未能返回本次操作的结果。"); }
        });
    }

    static void calendar(StudyDeviceApproval activity, StudyDeviceBridge.Request r) {
        run(r, () -> {
            if (r.name.equals("calendar_query")) { queryEvents(activity, r); return; }
            List<String> names = new ArrayList<>();
            List<Long> ids = new ArrayList<>();
            String[] fields = {Calendars._ID, Calendars.CALENDAR_DISPLAY_NAME, Calendars.ACCOUNT_NAME};
            try (Cursor c = activity.getContentResolver().query(Calendars.CONTENT_URI, fields,
                    Calendars.CALENDAR_ACCESS_LEVEL + ">=?", new String[]{String.valueOf(Calendars.CAL_ACCESS_CONTRIBUTOR)},
                    Calendars.CALENDAR_DISPLAY_NAME + " ASC")) {
                if (c == null) { r.fail("calendar_unavailable", "系统日历不可用。"); return; }
                while (c.moveToNext()) { ids.add(c.getLong(0)); names.add(c.getString(1) + " · " + c.getString(2)); }
            }
            if (ids.isEmpty()) { r.fail("calendar_read_only", "设备上没有可写入的日历。"); return; }
            long[] keys = new long[ids.size()];
            for (int i = 0; i < ids.size(); i++) keys[i] = ids.get(i);
            StudyDeviceBridge.MAIN.post(() -> activity.pickCalendar(names.toArray(new String[0]), keys));
        });
    }

    private static void queryEvents(Context ctx, StudyDeviceBridge.Request r) {
        Uri.Builder uri = Instances.CONTENT_URI.buildUpon();
        ContentUris.appendId(uri, r.args.optLong("start")); ContentUris.appendId(uri, r.args.optLong("end"));
        String[] columns = {Instances.TITLE, Instances.BEGIN, Instances.END, Events.ALL_DAY};
        JSONArray rows = new JSONArray();
        boolean more;
        try (Cursor c = ctx.getContentResolver().query(uri.build(), columns, Calendars.VISIBLE + "=1 AND ("
                + Events.STATUS + " IS NULL OR " + Events.STATUS + " != " + Events.STATUS_CANCELED + ")",
                null, Instances.BEGIN + " ASC")) {
            if (c == null) { r.fail("calendar_unavailable", "系统日历不可用。"); return; }
            while (rows.length() < 50 && c.moveToNext()) {
                rows.put(StudyDeviceBridge.json("title", c.getString(0), "start", Instant.ofEpochMilli(c.getLong(1)).toString(),
                        "end", Instant.ofEpochMilli(c.getLong(2)).toString(), "all_day", c.getInt(3) == 1));
            }
            more = c.moveToNext();
        }
        r.finish(StudyDeviceBridge.json("ok", true, "events", rows, "has_more", more));
    }

    static void createEvent(Context ctx, StudyDeviceBridge.Request r, long calendarId) {
        run(r, () -> {
            ContentValues values = new ContentValues();
            values.put(Events.CALENDAR_ID, calendarId); values.put(Events.TITLE, r.args.optString("title"));
            values.put(Events.DTSTART, r.args.optLong("start")); values.put(Events.DTEND, r.args.optLong("end"));
            values.put(Events.EVENT_TIMEZONE, ZoneId.systemDefault().getId());
            if (!r.live()) return;
            r.dispatched = true;
            Uri stored = ctx.getContentResolver().insert(Events.CONTENT_URI, values);
            if (stored == null) { r.fail("calendar_write_failed", "系统日历未返回保存结果。"); return; }
            r.finish(StudyDeviceBridge.json("ok", true, "event_id", ContentUris.parseId(stored),
                    "title", r.args.optString("title"), "start", Instant.ofEpochMilli(r.args.optLong("start")).toString(),
                    "end", Instant.ofEpochMilli(r.args.optLong("end")).toString()));
        });
    }

    static void screenTime(Context ctx, StudyDeviceBridge.Request r) {
        run(r, () -> {
            LocalDate date = LocalDate.parse(r.args.optString("date"));
            ZoneId zone = ZoneId.systemDefault();
            long start = date.atStartOfDay(zone).toInstant().toEpochMilli();
            long now = System.currentTimeMillis();
            long end = Math.min(now, date.plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli());
            if (end <= start) { r.fail("usage_future_date", "这一天还没有屏幕使用记录。"); return; }
            UsageStatsManager mgr = ctx.getSystemService(UsageStatsManager.class);
            List<UsageStats> stats = mgr.queryUsageStats(UsageStatsManager.INTERVAL_DAILY, start, end);
            if (stats == null || stats.isEmpty()) { r.fail("usage_no_data", "设备没有返回这一天的使用记录。"); return; }
            stats = new ArrayList<>(stats);
            stats.sort(Comparator.comparingLong(UsageStats::getTotalTimeInForeground).reversed());
            JSONArray apps = new JSONArray();
            int total = 0;
            for (UsageStats item : stats) {
                if (item.getTotalTimeInForeground() <= 0) continue;
                total++;
                if (apps.length() < 50) apps.put(StudyDeviceBridge.json("package", item.getPackageName(),
                        "foreground_ms", item.getTotalTimeInForeground(), "bucket_start", Instant.ofEpochMilli(item.getFirstTimeStamp()).toString(),
                        "bucket_end", Instant.ofEpochMilli(item.getLastTimeStamp()).toString()));
            }
            Long interactive = interactiveTime(ctx, mgr, start, end, end == now);
            r.finish(StudyDeviceBridge.json("ok", true, "date", date.toString(), "timezone", zone.getId(),
                    "screen_interactive_ms", interactive == null ? JSONObject.NULL : interactive,
                    "apps", apps, "has_more_apps", total > apps.length(),
                    "note", "应用前台时长按系统统计区间列出；屏幕点亮时长仅在有可核对的开关屏记录时返回。"));
        });
    }

    /** Count only within the requested local day. A first OFF event establishes an initial ON state. */
    private static Long interactiveTime(Context ctx, UsageStatsManager mgr, long start, long end, boolean today) {
        if (Build.VERSION.SDK_INT < 28) return null;
        UsageEvents events = mgr.queryEvents(start, end);
        if (events == null) return null;
        UsageEvents.Event e = new UsageEvents.Event();
        long total = 0, previous = start;
        Boolean on = null;
        while (events.hasNextEvent()) {
            events.getNextEvent(e);
            boolean next;
            if (e.getEventType() == UsageEvents.Event.SCREEN_INTERACTIVE) next = true;
            else if (e.getEventType() == UsageEvents.Event.SCREEN_NON_INTERACTIVE) next = false;
            else if (e.getEventType() == UsageEvents.Event.DEVICE_SHUTDOWN || e.getEventType() == UsageEvents.Event.DEVICE_STARTUP)
                return null;
            else continue;
            if (on == null) on = !next;
            if (on == next) return null;
            long time = e.getTimeStamp();
            if (on) total += time - previous;
            previous = time;
            on = next;
        }
        if (on == null || (today && ctx.getSystemService(PowerManager.class).isInteractive() != on)) return null;
        return total + (on ? end - previous : 0);
    }

    private StudyDeviceData() {}
}
