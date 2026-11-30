package com.nautilus.runtime;

import android.app.Instrumentation;
import android.app.UiAutomation;
import android.content.Intent;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;
import com.nautilus.pythonprobe.LocalAppActivity;
import org.json.JSONObject;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

final class StudyDeviceCheck {
    static void run(Instrumentation test, Bundle report, String checkName) throws Exception {
        String app = test.getTargetContext().getPackageName();
        Intent launch = new Intent().setClassName(app, LocalAppActivity.class.getName()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        test.startActivitySync(new Intent(launch).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK));
        UiAutomation ui = test.getUiAutomation(UiAutomation.FLAG_DONT_SUPPRESS_ACCESSIBILITY_SERVICES);
        android.accessibilityservice.AccessibilityServiceInfo info = ui.getServiceInfo();
        info.flags |= android.accessibilityservice.AccessibilityServiceInfo.FLAG_RETRIEVE_INTERACTIVE_WINDOWS;
        ui.setServiceInfo(info);
        if (checkName.equals("study-device-usage")) {
            StudySystemDataCheck.usage(test, ui, report);
            return;
        }
        if (checkName.equals("study-device-calendar")) {
            StudySystemDataCheck.calendar(test, ui, report);
            return;
        }
        String id;
        if (checkName.equals("study-device-data")) {
            long now = System.currentTimeMillis();
            JSONObject range = StudyDeviceBridge.json("start", now, "end", now + 86400000L);
            if (test.getTargetContext().checkSelfPermission(android.Manifest.permission.READ_CALENDAR)
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) {
                id = start(test, "calendar_query", range);
                click(ui, "允许这一次");
                click(ui, "Don’t allow");
                check(result(id).getString("code").equals("device_permission_denied"), "calendar denial");
                report.putString("calendar_permission", "system denial reached caller");
            }
            id = start(test, "calendar_query", range);
            click(ui, "允许这一次");
            if (test.getTargetContext().checkSelfPermission(android.Manifest.permission.READ_CALENDAR)
                    != android.content.pm.PackageManager.PERMISSION_GRANTED) click(ui, "Allow");
            check(result(id).getJSONArray("events") != null, "system calendar query");
            report.putString("calendar", "queried visible instances");
            id = start(test, "get_screen_time", StudyDeviceBridge.json("date", java.time.LocalDate.now().toString()));
            click(ui, "打开使用情况授权");
            long until = SystemClock.elapsedRealtime() + 10000;
            while (SystemClock.elapsedRealtime() < until) {
                ui.clearCache();
                AccessibilityNodeInfo active = ui.getRootInActiveWindow();
                if (active != null && "com.android.settings".equals(active.getPackageName())) break;
                Thread.sleep(100);
            }
            backFromSettings(ui, test);
            check(result(id).getString("code").equals("device_permission_denied"), "usage permission denial");
            report.putString("usage_permission", "returned without granting usage access");
            id = start(test, "text_to_speech", StudyDeviceBridge.json("text", "One"));
            click(ui, "允许这一次");
            JSONObject spoken = result(id);
            check(spoken.optBoolean("ok") || spoken.optString("code").startsWith("speech_"), "system speech receipt");
            report.putString("speech", spoken.toString());
            return;
        }
        if (checkName.equals("study-device-clipboard")) {
            id = start(test, "write_clipboard", StudyDeviceBridge.json("text", "设备回执检查"));
            click(ui, "允许这一次");
            check(result(id).getBoolean("ok"), "clipboard write");
            id = start(test, "read_clipboard", new JSONObject());
            click(ui, "取消");
            check(result(id).getString("code").equals("device_canceled"), "cancel");
            id = start(test, "read_clipboard", new JSONObject());
            click(ui, "允许这一次");
            check(result(id).getString("text").equals("设备回执检查"), "clipboard read");
            report.putString("clipboard", "native write, cancel, read");
            return;
        }
        String[] actions = checkName.equals("study-device-phone") ? new String[]{"tap", "input", "swipe"}
                : new String[]{"input", "swipe"};
        launch.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        for (String action : actions) {
            String label = action.equals("tap") ? "打开练习" : action.equals("input") ? "习题答案" : "题目列表";
            JSONObject args = StudyDeviceBridge.json("package", test.getContext().getPackageName(),
                    "action", action, "target", label);
            if (action.equals("input")) args.put("text", "四十二");
            if (action.equals("swipe")) args.put("direction", "down");
            id = start(test, "phone_use", args);
            enablePhoneIfNeeded(test, ui, app);
            click(ui, "打开目标应用");
            try { node(ui, "执行这一次"); }
            catch (IllegalStateException e) {
                throw new IllegalStateException(action + ": " + e.getMessage() + ", receipt=" + StudyDeviceBridge.poll(id)
                        + ", active=" + windowNames(ui) + ", service=" + serviceWindow(test, label), e);
            }
            check(StudyDeviceBridge.poll(id) == null, "action preceded confirmation");
            click(ui, "执行这一次");
            JSONObject phone = result(id);
            String expected = action.equals("tap") ? "练习已打开" : action.equals("input") ? "四十二" : "已滚动";
            check(phone.optBoolean("ok") && node(ui, expected) != null, action + " receipt " + phone);
            report.putString(action, "confirmed on target app; observed " + expected);
            test.getTargetContext().startActivity(launch);
        }
    }

    private static void enablePhoneIfNeeded(Instrumentation test, UiAutomation ui, String app) throws Exception {
        if (!StudyPhoneService.connected()) {
            click(ui, "打开无障碍设置");
            click(ui, "学习室手机操作");
            String enabled = android.provider.Settings.Secure.getString(test.getTargetContext().getContentResolver(),
                    android.provider.Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
            if (enabled != null && enabled.contains(app + "/")) {
                click(ui, "Use 学习室手机操作");
                click(ui, "Turn off");
            }
            click(ui, "Use 学习室手机操作");
            click(ui, "Allow");
            long until = SystemClock.elapsedRealtime() + 10000;
            while (!StudyPhoneService.connected() && SystemClock.elapsedRealtime() < until) Thread.sleep(100);
            check(StudyPhoneService.connected(), "system did not bind the service after Allow");
            backFromSettings(ui, test);
        }
    }

    static void backFromSettings(UiAutomation ui, Instrumentation test) throws Exception {
        long until = SystemClock.elapsedRealtime() + 8000;
        while (SystemClock.elapsedRealtime() < until) {
            ui.waitForIdle(300, 2500);
            AccessibilityNodeInfo root = ui.getRootInActiveWindow();
            if (root != null && test.getTargetContext().getPackageName().equals(root.getPackageName())) return;
            if (root != null && "com.android.settings".equals(root.getPackageName())) {
                ui.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK);
                Thread.sleep(600);
            } else Thread.sleep(100);
        }
        throw new IllegalStateException("could not return from system settings");
    }

    static String start(Instrumentation test, String name, JSONObject args) throws Exception {
        long until = SystemClock.elapsedRealtime() + 60000;
        AtomicBoolean ready = new AtomicBoolean();
        while (!ready.get() && SystemClock.elapsedRealtime() < until) {
            test.runOnMainSync(() -> ready.set(LocalAppActivity.studyDeviceHost() != null));
            if (!ready.get()) Thread.sleep(100);
        }
        check(ready.get(), "local study host not ready");
        String id = UUID.randomUUID().toString();
        check(StudyDeviceBridge.begin(id, name, args.toString()) == null, "request busy");
        return id;
    }

    static JSONObject result(String id) throws Exception {
        long until = SystemClock.elapsedRealtime() + 12000;
        while (SystemClock.elapsedRealtime() < until) {
            String raw = StudyDeviceBridge.poll(id);
            if (raw != null) { StudyDeviceBridge.cancel(id); return new JSONObject(raw); }
            Thread.sleep(80);
        }
        throw new IllegalStateException("no device receipt");
    }

    // Only the private emulator fixture is inspected here.
    private static String serviceWindow(Instrumentation test, String label) {
        String[] state = {"unavailable"};
        test.runOnMainSync(() -> {
            try {
                java.lang.reflect.Field field = StudyPhoneService.class.getDeclaredField("instance");
                field.setAccessible(true);
                StudyPhoneService service = (StudyPhoneService) field.get(null);
                if (service == null) return;
                StringBuilder value = new StringBuilder();
                for (AccessibilityWindowInfo win : service.getWindows()) {
                    AccessibilityNodeInfo root = win.getRoot();
                    value.append(win.getType()).append("/").append(win.isFocused()).append("/")
                            .append(root == null ? "-" : root.getPackageName()).append(' ');
                    if (root == null || !test.getContext().getPackageName().equals(root.getPackageName())) continue;
                    for (AccessibilityNodeInfo hit : root.findAccessibilityNodeInfosByText(label)) {
                        value.append("hit=").append(hit.isVisibleToUser()).append('/').append(hit.isAccessibilityDataSensitive())
                                .append('/').append(hit.isEditable()).append('/').append(hit.getActionList()).append(' ');
                    }
                }
                state[0] = value.toString();
            } catch (ReflectiveOperationException ignored) {}
        });
        return state[0];
    }

    private static String windowNames(UiAutomation ui) {
        StringBuilder names = new StringBuilder();
        for (AccessibilityWindowInfo w : ui.getWindows()) {
            AccessibilityNodeInfo root = w.getRoot();
            names.append(w.getType()).append("/").append(root == null ? "-" : root.getPackageName()).append(" ");
        }
        return names.toString();
    }

    private static AccessibilityNodeInfo node(UiAutomation ui, String text) throws Exception {
        long until = SystemClock.elapsedRealtime() + 12000;
        while (SystemClock.elapsedRealtime() < until) {
            ui.clearCache();
            for (AccessibilityWindowInfo win : ui.getWindows()) {
                AccessibilityNodeInfo found = match(win.getRoot(), text);
                if (found != null) return found;
            }
            Thread.sleep(120);
        }
        throw new IllegalStateException("missing control " + text);
    }

    private static AccessibilityNodeInfo match(AccessibilityNodeInfo n, String text) {
        if (n == null) return null;
        if (n.isVisibleToUser() && text.replace('’', '\'').equals(String.valueOf(n.getText()).replace('’', '\''))) return n;
        for (int i = 0; i < n.getChildCount(); i++) {
            AccessibilityNodeInfo found = match(n.getChild(i), text);
            if (found != null) return found;
        }
        return null;
    }

    static void click(UiAutomation ui, String text) throws Exception {
        android.graphics.Rect rect = new android.graphics.Rect();
        node(ui, text).getBoundsInScreen(rect);
        long t = SystemClock.uptimeMillis();
        for (int action : new int[]{android.view.MotionEvent.ACTION_DOWN, android.view.MotionEvent.ACTION_UP}) {
            android.view.MotionEvent event = android.view.MotionEvent.obtain(t, SystemClock.uptimeMillis(), action,
                    rect.centerX(), rect.centerY(), 0);
            event.setSource(android.view.InputDevice.SOURCE_TOUCHSCREEN);
            try { check(ui.injectInputEvent(event, true), "could not tap " + text); }
            finally { event.recycle(); }
        }
    }

    static void check(boolean value, String message) { if (!value) throw new IllegalStateException(message); }
}
