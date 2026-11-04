package com.nautilus.pythonprobe;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import org.json.JSONObject;

/** Device-local wake-up notice. Python owns the study records and exact budget boundary. */
public final class StudyClockAlarm extends BroadcastReceiver {
    private static final String CHANNEL = "learning-countdown";
    private static final String PREFS = "study-clock-alarm";
    private static final int ID = 18;

    private static PendingIntent alarm(Context context, String period, long deadline) {
        return PendingIntent.getBroadcast(context, ID, new Intent(context, StudyClockAlarm.class)
            .putExtra("period", period).putExtra("deadline", deadline),
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }
    public static synchronized void update(Context context, String value) {
        try {
            JSONObject state = new JSONObject(value);
            SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String next = state.getString("period"), completed = state.getString("completed");
            long deadline = state.getLong("deadline");
            String previous = prefs.getString("period", "");
            if (!completed.isEmpty() && completed.equals(previous)) notifyOnce(context, prefs, completed);
            if (next.equals(previous) && deadline == prefs.getLong("deadline", 0)
                    && (next.isEmpty() || prefs.getBoolean("scheduled", false))) return;
            AlarmManager manager = context.getSystemService(AlarmManager.class);
            manager.cancel(alarm(context, "", 0));
            if (!prefs.edit().putString("period", next).putLong("deadline", deadline).putBoolean("scheduled", false).commit())
                throw new IllegalStateException("Clock alarm persistence failed");
            if (!next.isEmpty()) {
                // No exact-alarm special-access prompt. Android may defer this under power restrictions.
                manager.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, deadline, alarm(context, next, deadline));
                prefs.edit().putBoolean("scheduled", true).commit();
            }
        } catch (Exception error) {
            android.util.Log.e("NautilusClock", "Clock alarm update failed", error);
            throw new IllegalStateException("Clock alarm update failed", error);
        }
    }
    @Override public void onReceive(Context context, Intent intent) {
        synchronized (StudyClockAlarm.class) {
            SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
            String period = intent.getStringExtra("period");
            long deadline = intent.getLongExtra("deadline", 0);
            if (period == null || period.isEmpty() || !period.equals(prefs.getString("period", ""))
                    || deadline != prefs.getLong("deadline", 0) || System.currentTimeMillis() < deadline) return;
            notifyOnce(context, prefs, period);
        }
    }
    private static void notifyOnce(Context context, SharedPreferences prefs, String period) {
        if (period.equals(prefs.getString("notified", ""))) return;
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL, "学习倒计时", NotificationManager.IMPORTANCE_DEFAULT));
        if (!manager.areNotificationsEnabled()) return;
        PendingIntent entry = PendingIntent.getActivity(context, ID,
            new Intent(context, LocalAppActivity.class).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        try {
            manager.notify(ID, new Notification.Builder(context, CHANNEL).setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
                .setContentTitle("时间到").setContentText("本段学习倒计时已结束")
                .setCategory(Notification.CATEGORY_ALARM).setAutoCancel(true).setContentIntent(entry).build());
            prefs.edit().putString("notified", period).commit();
        } catch (SecurityException error) { android.util.Log.w("NautilusClock", "Notifications unavailable"); }
    }
}
