package com.nautilus.runtime;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.AppOpsManager;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.os.Process;
import android.provider.Settings;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONObject;
import java.time.Instant;
import java.time.ZoneId;
import java.time.format.DateTimeFormatter;

public final class StudyDeviceApproval extends Activity {
    private static final int CALENDAR_PERMISSION = 41, SYSTEM_ACCESS = 42;
    private StudyDeviceBridge.Request request;
    private boolean phoneHandedOff;
    private Button confirm;

    static String time(long millis) {
        return DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss XXX")
                .withZone(ZoneId.systemDefault()).format(Instant.ofEpochMilli(millis));
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        request = StudyDeviceBridge.request(getIntent().getStringExtra("request"));
        if (saved != null || request == null || !request.live()) { finish(); return; }
        request.activity = this;
        showRequest();
    }

    private void showRequest() {
        JSONObject args = request.args;
        String title, body, button = "允许这一次";
        switch (request.name) {
            case "read_clipboard":
                title = "读取剪贴板";
                body = "将剪贴板中的纯文本发给本次对话的模型。";
                break;
            case "write_clipboard":
                title = "复制到剪贴板"; body = args.optString("text"); break;
            case "text_to_speech":
                title = "朗读这段文字"; body = args.optString("text"); break;
            case "get_screen_time":
                title = "查看屏幕使用时间";
                body = "将 " + args.optString("date") + " 的屏幕使用时间和应用前台使用记录发给本次对话的模型。";
                if (!usageAllowed()) button = "打开使用情况授权";
                break;
            case "calendar_query":
            case "calendar_create":
                boolean create = request.name.equals("calendar_create");
                title = create ? "新建系统日程" : "查看系统日历";
                body = (create ? args.optString("title") : "将这段时间内的日程标题与时间发给本次对话的模型。")
                        + "\n\n" + time(args.optLong("start")) + "\n至 " + time(args.optLong("end"));
                if (create) button = "选择日历";
                break;
            case "phone_use":
                title = "操作手机";
                body = StudyPhoneService.description(args) + "\n\n请打开目标页面，并在目标控件出现后确认本次操作。";
                button = StudyPhoneService.connected() ? "打开目标应用" : "打开无障碍设置";
                break;
            default: request.fail("device_unsupported", "本机不支持这项操作。"); return;
        }
        setTitle(title);
        LinearLayout content = new LinearLayout(this);
        int pad = (int) (20 * getResources().getDisplayMetrics().density);
        content.setPadding(pad, pad, pad, pad);
        content.setOrientation(LinearLayout.VERTICAL);
        ScrollView scroll = new ScrollView(this);
        TextView message = new TextView(this); message.setText(body); scroll.addView(message);
        content.addView(scroll, new LinearLayout.LayoutParams(-1, -2, 1));
        LinearLayout buttons = new LinearLayout(this);
        Button cancel = new Button(this); cancel.setText("取消");
        cancel.setOnClickListener(v -> request.fail("device_canceled", "本人取消了此次操作。"));
        confirm = new Button(this); confirm.setText(button); confirm.setFilterTouchesWhenObscured(true);
        confirm.setOnClickListener(v -> {
            if (!request.live()) { finish(); return; }
            confirm.setEnabled(false);
            try { approve(); }
            catch (SecurityException e) { request.fail("device_permission_denied", "设备没有授予这项权限。"); }
            catch (RuntimeException e) { request.fail("device_unavailable", "无法完成这项设备操作。"); }
        });
        buttons.addView(cancel); buttons.addView(confirm); content.addView(buttons);
        setContentView(content);
    }

    private boolean usageAllowed() {
        AppOpsManager ops = getSystemService(AppOpsManager.class);
        return ops != null && ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), getPackageName())
                == AppOpsManager.MODE_ALLOWED;
    }

    private void approve() {
        switch (request.name) {
            case "read_clipboard":
            case "write_clipboard":
                ClipboardManager clipboard = getSystemService(ClipboardManager.class);
                if (request.name.equals("write_clipboard")) {
                    request.dispatched = true;
                    clipboard.setPrimaryClip(ClipData.newPlainText("学习室", request.args.optString("text")));
                    request.finish(StudyDeviceBridge.json("ok", true, "message", "已复制到剪贴板。"));
                } else {
                    ClipData clip = clipboard.getPrimaryClip();
                    CharSequence text = clip == null || clip.getItemCount() == 0 ? null : clip.getItemAt(0).getText();
                    if (text == null) { request.fail("clipboard_no_text", "剪贴板中没有可读取的纯文本。"); break; }
                    if (text.length() > 32000) { request.fail("clipboard_too_large", "剪贴板文本过长，请先复制需要的部分。"); break; }
                    request.finish(StudyDeviceBridge.json("ok", true, "text", text.toString()));
                }
                break;
            case "text_to_speech": speak(); break;
            case "get_screen_time":
                if (usageAllowed()) StudyDeviceData.screenTime(this, request);
                else startActivityForResult(new Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS), SYSTEM_ACCESS);
                break;
            case "calendar_query":
            case "calendar_create":
                String[] needed = request.name.equals("calendar_create")
                        ? new String[] {Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR}
                        : new String[] {Manifest.permission.READ_CALENDAR};
                for (String permission : needed) {
                    if (checkSelfPermission(permission) != PackageManager.PERMISSION_GRANTED) {
                        requestPermissions(needed, CALENDAR_PERMISSION);
                        return;
                    }
                }
                StudyDeviceData.calendar(this, request);
                break;
            case "phone_use":
                if (!StudyPhoneService.connected()) {
                    startActivityForResult(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS), SYSTEM_ACCESS);
                    return;
                }
                if (StudyPhoneService.open(this, request)) {
                    phoneHandedOff = true;
                    finish();
                }
                break;
        }
    }

    void pickCalendar(String[] names, long[] ids) {
        if (!request.live() || isFinishing() || isDestroyed()) return;
        AlertDialog picker = new AlertDialog.Builder(this).setTitle("保存到哪个日历？").setItems(names, (dialog, index) -> {
            if (request.live()) StudyDeviceData.createEvent(this, request, ids[index]);
        }).setNegativeButton("取消", (d, w) -> request.fail("device_canceled", "本人取消了新建日程。"))
                .setOnCancelListener(d -> request.fail("device_canceled", "本人取消了新建日程。")).create();
        picker.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        picker.show();
        picker.getListView().setFilterTouchesWhenObscured(true);
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] grants) {
        super.onRequestPermissionsResult(code, permissions, grants);
        if (code != CALENDAR_PERMISSION || request == null || !request.live()) return;
        if (grants.length == 0) { request.fail("device_permission_denied", "未获得日历权限。"); return; }
        for (int grant : grants) if (grant != PackageManager.PERMISSION_GRANTED) {
            request.fail("device_permission_denied", "未获得日历权限。"); return;
        }
        StudyDeviceData.calendar(this, request);
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != SYSTEM_ACCESS || request == null || !request.live()) return;
        boolean allowed = request.name.equals("phone_use") ? StudyPhoneService.connected() : usageAllowed();
        if (allowed) showRequest();
        else request.fail("device_permission_denied", "系统授权未开启。");
    }

    private void speak() {
        String text = request.args.optString("text");
        if (text.length() > TextToSpeech.getMaxSpeechInputLength()) {
            request.fail("speech_too_long", "超过当前朗读引擎支持的文字长度。"); return;
        }
        TextToSpeech[] engine = new TextToSpeech[1];
        engine[0] = new TextToSpeech(getApplicationContext(), status -> StudyDeviceBridge.MAIN.post(() -> {
            if (!request.live()) return;
            if (status != TextToSpeech.SUCCESS) { request.fail("speech_unavailable", "设备朗读引擎无法启动。"); return; }
            engine[0].setOnUtteranceProgressListener(new UtteranceProgressListener() {
                @Override public void onStart(String id) {}
                @Override public void onDone(String id) { request.finish(StudyDeviceBridge.json("ok", true, "message", "已朗读完毕。")); }
                @Override public void onError(String id) { request.fail("speech_failed", "设备朗读失败。"); }
                @Override public void onStop(String id, boolean interrupted) { request.fail("speech_stopped", "朗读已中止。"); }
            });
            request.dispatched = true;
            if (engine[0].speak(text, TextToSpeech.QUEUE_FLUSH, null, request.token) == TextToSpeech.ERROR)
                request.fail("speech_failed", "设备未能开始朗读。");
        }));
        request.cleanup = () -> { engine[0].stop(); engine[0].shutdown(); };
    }

    @Override protected void onDestroy() {
        if (request != null && !phoneHandedOff && request.live()) request.fail("device_canceled", "设备确认窗口已关闭。");
        super.onDestroy();
    }
}
