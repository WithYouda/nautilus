package com.nautilus.runtime;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.app.Activity;
import android.app.KeyguardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityNodeInfo.AccessibilityAction;
import android.view.accessibility.AccessibilityWindowInfo;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONObject;
import java.util.List;

/** Acts on one identified accessible control. No coordinate injection, screen export or action sequences. */
public final class StudyPhoneService extends AccessibilityService {
    private static volatile StudyPhoneService instance;
    private StudyDeviceBridge.Request pending;
    private LinearLayout overlay;
    private AccessibilityNodeInfo shown;
    private List<String> shownIdentity;
    private AccessibilityNodeInfo settling;
    private List<String> settlingIdentity;
    private final Rect settlingBounds = new Rect();
    private final Rect shownBounds = new Rect();
    private boolean checkQueued;
    private final Runnable settledWindowCheck = () -> {
        checkQueued = false;
        observeTarget();
    };

    @Override protected void onServiceConnected() {
        instance = this;
        listen(false);
    }

    private void listen(boolean enabled) {
        AccessibilityServiceInfo info = getServiceInfo();
        info.eventTypes = enabled ? AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED | AccessibilityEvent.TYPE_WINDOWS_CHANGED
                | AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED : 0;
        setServiceInfo(info);
    }

    static boolean connected() { return instance != null; }

    static String description(JSONObject args) {
        String action;
        switch (args.optString("action")) {
            case "tap": action = "点击"; break;
            case "swipe":
                String direction = args.optString("direction");
                action = "向" + ("up".equals(direction) ? "上" : "down".equals(direction) ? "下" : "left".equals(direction) ? "左" : "右") + "滚动";
                break;
            default: action = "输入";
        }
        String body = "目标应用\n" + args.optString("package") + "\n\n" + action + "控件\n" + args.optString("target");
        return "input".equals(args.optString("action")) ? body + "\n\n写入文字\n" + args.optString("text") : body;
    }

    static boolean open(Activity host, StudyDeviceBridge.Request request) {
        StudyPhoneService service = instance;
        String pkg = request.args.optString("package");
        PackageManager pm = host.getPackageManager();
        Intent launch = pm.getLaunchIntentForPackage(pkg);
        if (service == null || launch == null || pkg.equals(host.getPackageName())
                || pm.checkSignatures("android", pkg) == PackageManager.SIGNATURE_MATCH
                || pkg.endsWith(".permissioncontroller")) {
            request.fail("phone_target_unavailable", "请选择可独立打开的普通应用，系统授权界面不支持代操作。");
            return false;
        }
        service.pending = request;
        service.listen(true);
        host.startActivity(launch);
        service.queueWindowCheck();
        return true;
    }

    static void release(StudyDeviceBridge.Request request) {
        if (instance != null && instance.pending == request) {
            instance.pending = null;
            StudyDeviceBridge.MAIN.removeCallbacks(instance.settledWindowCheck);
            instance.checkQueued = false;
            instance.hide();
            instance.listen(false);
        }
    }

    private void hide() {
        if (overlay != null) {
            getSystemService(WindowManager.class).removeViewImmediate(overlay);
            overlay = null;
        }
        shown = null;
        shownIdentity = null;
        settling = null;
        settlingIdentity = null;
    }

    private AccessibilityNodeInfo focusedRoot() {
        if (getSystemService(KeyguardManager.class).isKeyguardLocked()) return null;
        for (AccessibilityWindowInfo window : getWindows()) {
            if (window.isFocused()) {
                if (window.getType() != AccessibilityWindowInfo.TYPE_APPLICATION) return null;
                AccessibilityNodeInfo root = window.getRoot();
                return root != null && pending.args.optString("package").contentEquals(
                        root.getPackageName() == null ? "" : root.getPackageName()) ? root : null;
            }
        }
        return null;
    }

    private AccessibilityAction action() {
        switch (pending.args.optString("action")) {
            case "tap": return AccessibilityAction.ACTION_CLICK;
            case "input": return AccessibilityAction.ACTION_SET_TEXT;
        }
        switch (pending.args.optString("direction")) {
            case "up": return AccessibilityAction.ACTION_SCROLL_UP;
            case "down": return AccessibilityAction.ACTION_SCROLL_DOWN;
            case "left": return AccessibilityAction.ACTION_SCROLL_LEFT;
            default: return AccessibilityAction.ACTION_SCROLL_RIGHT;
        }
    }

    private AccessibilityNodeInfo target(AccessibilityNodeInfo root) {
        String label = pending.args.optString("target");
        List<AccessibilityNodeInfo> hits = label.startsWith(pending.args.optString("package") + ":id/")
                ? root.findAccessibilityNodeInfosByViewId(label) : root.findAccessibilityNodeInfosByText(label);
        AccessibilityNodeInfo match = null;
        for (AccessibilityNodeInfo node : hits) {
            if (!node.isVisibleToUser() || !node.isEnabled() || node.isPassword()
                    || Build.VERSION.SDK_INT >= 34 && node.isAccessibilityDataSensitive()
                    || !root.getPackageName().equals(node.getPackageName())
                    || !node.getActionList().contains(action())) continue;
            boolean exact = label.equals(node.getViewIdResourceName()) || label.contentEquals(string(node.getText()))
                    || label.contentEquals(string(node.getContentDescription())) || label.contentEquals(string(node.getHintText()));
            if (!exact) continue;
            if (match != null) return null;
            match = node;
        }
        return match;
    }

    private static String string(CharSequence value) { return value == null ? "" : value.toString(); }

    private static List<String> identity(AccessibilityNodeInfo node) {
        return java.util.Arrays.asList(string(node.getClassName()), node.getViewIdResourceName(),
                string(node.getText()), string(node.getContentDescription()), string(node.getHintText()));
    }

    private boolean stillShown(AccessibilityNodeInfo node) {
        if (node == null || !node.equals(shown) || !identity(node).equals(shownIdentity)) return false;
        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        return bounds.equals(shownBounds);
    }

    private void queueWindowCheck() {
        if (pending == null || checkQueued) return;
        checkQueued = true;
        StudyDeviceBridge.MAIN.postDelayed(settledWindowCheck, 160);
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) {
        // Focus and the window tree can trail the initial Activity event by a rendered frame.
        queueWindowCheck();
    }

    private void observeTarget() {
        if (pending == null || !pending.live()) return;
        try {
            AccessibilityNodeInfo root = focusedRoot();
            AccessibilityNodeInfo node = root == null ? null : target(root);
            if (overlay != null) {
                if (root == null) { pending.fail("phone_target_changed", "目标应用已离开前台，本次操作已取消。"); return; }
                if (stillShown(node)) return;
                // Remove the old button before offering a fresh confirmation. A touch begun
                // on the old panel cannot invoke a subsequently created button.
                hide();
            }
            if (node == null) { settling = null; return; }
            Rect bounds = new Rect(); node.getBoundsInScreen(bounds);
            List<String> match = identity(node);
            if (node.equals(settling) && bounds.equals(settlingBounds) && match.equals(settlingIdentity)) {
                settling = null;
                show(node, bounds);
            } else {
                settling = node;
                settlingBounds.set(bounds);
                settlingIdentity = match;
                queueWindowCheck();
            }
        } catch (RuntimeException e) { pending.fail("phone_target_unavailable", "当前页面无法核对目标控件。"); }
    }

    private void show(AccessibilityNodeInfo node, Rect bounds) {
        shown = node;
        shownIdentity = identity(node);
        shownBounds.set(bounds);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(0xfffafafa);
        int pad = (int) (12 * getResources().getDisplayMetrics().density);
        panel.setPadding(pad, pad, pad, pad);
        TextView detail = new TextView(this);
        detail.setTextColor(0xff171717);
        CharSequence label = node.getContentDescription();
        if (label == null) label = node.isEditable() ? node.getHintText() : node.getText();
        String visible = label == null || pending.args.optString("target").contentEquals(label) ? "" : "\n控件名称：" + label;
        detail.setText("学习室 · 确认本次操作\n" + description(pending.args) + visible);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(detail);
        int max = Math.max(1, getResources().getDisplayMetrics().heightPixels / 3);
        detail.measure(android.view.View.MeasureSpec.makeMeasureSpec(
                getResources().getDisplayMetrics().widthPixels - 2 * pad, android.view.View.MeasureSpec.AT_MOST), 0);
        panel.addView(scroll, -1, Math.min(max, detail.getMeasuredHeight()));
        LinearLayout buttons = new LinearLayout(this);
        Button cancel = new Button(this); cancel.setText("取消");
        cancel.setOnClickListener(v -> { if (pending != null) pending.fail("device_canceled", "本人取消了手机操作。"); });
        Button approve = new Button(this); approve.setText("执行这一次");
        approve.setFilterTouchesWhenObscured(true);
        approve.setOnClickListener(v -> { if (overlay == panel) execute(); });
        buttons.addView(cancel); buttons.addView(approve); panel.addView(buttons);
        WindowManager.LayoutParams lp = new WindowManager.LayoutParams(-1, -2,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_SECURE,
                PixelFormat.TRANSLUCENT);
        lp.gravity = bounds.centerY() < getResources().getDisplayMetrics().heightPixels / 2 ? Gravity.BOTTOM : Gravity.TOP;
        getSystemService(WindowManager.class).addView(panel, lp);
        overlay = panel;
    }

    private void execute() {
        StudyDeviceBridge.Request r = pending;
        if (r == null || !r.live()) { hide(); return; }
        try {
            AccessibilityNodeInfo root = focusedRoot();
            AccessibilityNodeInfo node = root == null ? null : target(root);
            if (node == null || !node.refresh() || !stillShown(node)) {
                r.fail("phone_target_changed", "目标页面或控件已改变，本次操作已取消。"); return;
            }
            Bundle values = new Bundle();
            if ("input".equals(r.args.optString("action")))
                values.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, r.args.optString("text"));
            int actionId = action().getId();
            hide();
            if (!r.live()) return;
            r.dispatched = true;
            boolean applied = node.performAction(actionId, values);
            if (applied) r.finish(StudyDeviceBridge.json("ok", true, "message", "目标控件已接受本次操作。",
                    "package", r.args.optString("package"), "target", r.args.optString("target"), "action", r.args.optString("action")));
            else { r.dispatched = false; r.fail("phone_action_rejected", "目标控件未接受本次操作。"); }
        } catch (RuntimeException e) { r.fail("phone_action_failed", "未能取得目标控件的操作回执。"); }
    }

    @Override public void onInterrupt() {
        if (pending != null) pending.fail("phone_service_interrupted", "系统已中断手机操作。");
    }

    @Override public void onDestroy() {
        onInterrupt();
        hide();
        instance = null;
        super.onDestroy();
    }
}
