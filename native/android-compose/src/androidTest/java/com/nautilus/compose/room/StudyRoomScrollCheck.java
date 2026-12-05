package com.nautilus.compose.room;

import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.graphics.Rect;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Point;
import java.util.ArrayList;
import java.util.List;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.accessibility.AccessibilityNodeInfo;

/**
 * Run on an emulator in a disposable Study Room with scrollable history and a local
 * streaming provider. Pass prompt, thought and reply as distinctive fixture strings.
 * Observes the installed Compose UI, including the real post-stream detail reload.
 */
public class StudyRoomScrollCheck extends Instrumentation {
    private Bundle args;
    private UiAutomation ui;
    private static final String APP = "com.nautilus.homepreview";

    @Override public void onCreate(Bundle arguments) {
        super.onCreate(arguments);
        args = arguments;
        start();
    }

    private AccessibilityNodeInfo find(AccessibilityNodeInfo node, String label) {
        if (node == null || !APP.contentEquals(String.valueOf(node.getPackageName()))) return null;
        if (label == null) {
            if (node.isEditable() && node.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT))
                return node;
        } else if (label.contentEquals(String.valueOf(node.getText())) ||
            label.contentEquals(String.valueOf(node.getContentDescription()))) return node;
        for (int i = 0; i < node.getChildCount(); i++) {
            AccessibilityNodeInfo hit = find(node.getChild(i), label);
            if (hit != null) return hit;
        }
        return null;
    }

    private AccessibilityNodeInfo await(String label) {
        long end = SystemClock.uptimeMillis() + 45000;
        while (SystemClock.uptimeMillis() < end) {
            AccessibilityNodeInfo node = find(ui.getRootInActiveWindow(), label);
            if (node != null) return node;
            SystemClock.sleep(100);
        }
        throw new AssertionError("Timed out waiting for " + label);
    }

    private Rect bounds(String label) {
        Rect rect = new Rect();
        await(label).getBoundsInScreen(rect);
        return rect;
    }

    private void click(String label) {
        for (AccessibilityNodeInfo n = await(label); n != null; n = n.getParent()) {
            if (n.performAction(AccessibilityNodeInfo.ACTION_CLICK)) return;
        }
        throw new AssertionError("Cannot activate " + label);
    }

    private void swipe(int x, int fromY, int toY) throws Exception {
        try (android.os.ParcelFileDescriptor command = ui.executeShellCommand(
                "input swipe " + x + " " + fromY + " " + x + " " + toY + " 450")) {
            new android.os.ParcelFileDescriptor.AutoCloseInputStream(command).read();
        }
        SystemClock.sleep(600);
    }

    private void screenshot(String name) throws java.io.IOException {
        java.io.File file = new java.io.File(getContext().getExternalFilesDir(null), name + ".png");
        try (java.io.OutputStream out = new java.io.FileOutputStream(file)) {
            android.graphics.Bitmap shot = ui.takeScreenshot();
            if (!shot.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, out))
                throw new java.io.IOException("Could not encode screenshot");
            shot.recycle();
        }
    }

    // The decorative icon child may remain in the semantics tree after fading.
    // Track the actual red slash of the centered title badge across the gesture.
    private static boolean titleRed(int color) {
        return Color.red(color) - Color.green(color) > 55 && Color.red(color) - Color.blue(color) > 55;
    }

    private List<Point> titlePixels(Rect back) {
        Bitmap frame = ui.takeScreenshot();
        List<Point> points = new ArrayList<>();
        for (int y = back.top; y < back.bottom; y++)
            for (int x = frame.getWidth() / 6; x < frame.getWidth() * 5 / 6; x++)
                if (titleRed(frame.getPixel(x, y))) points.add(new Point(x, y));
        frame.recycle();
        if (points.size() < 8) throw new AssertionError("Could not locate title badge");
        return points;
    }

    private void awaitTitle(List<Point> pixels, boolean visible) {
        long deadline = SystemClock.uptimeMillis() + 5000;
        while (SystemClock.uptimeMillis() < deadline) {
            Bitmap frame = ui.takeScreenshot();
            int matches = 0;
            for (Point p : pixels) if (titleRed(frame.getPixel(p.x, p.y))) matches++;
            frame.recycle();
            if (visible ? matches > pixels.size() * .8 : matches < pixels.size() * .1) return;
            SystemClock.sleep(100);
        }
        throw new AssertionError("Title pixels did not reach visible=" + visible);
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            ui = getUiAutomation();
            String lastLine = args.getString("historyLastLine");
            if (lastLine != null) {
                AccessibilityNodeInfo last = await(lastLine);
                Rect edge = bounds(lastLine);
                Rect composer = bounds("消息");
                if (edge.isEmpty() || edge.bottom > composer.top)
                    throw new AssertionError("Final paragraph is under composer");
                for (AccessibilityNodeInfo node = last; node != null; node = node.getParent()) {
                    List<AccessibilityNodeInfo.AccessibilityAction> actions = node.getActionList();
                    if (!actions.contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_BACKWARD)) continue;
                    if (actions.contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SCROLL_FORWARD))
                        throw new AssertionError("History can still scroll forward");
                    result.putString("opening", "backward=true, forward=false, final paragraph " + edge + ", composer " + composer);
                    finish(Activity.RESULT_OK, result);
                    return;
                }
                throw new AssertionError("Missing scrollable history");
            }
            String prompt = args.getString("prompt");
            Bundle text = new Bundle();
            text.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, prompt);
            if (!await(null).performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, text))
                throw new AssertionError("Compose editor rejected the test prompt");
            click("发送");
            await(args.getString("thought"));
            SystemClock.sleep(500);
            int during = bounds(prompt).top;
            screenshot("thinking");
            Rect header = bounds("返回");
            List<Point> title = titlePixels(header);
            int height = bounds("消息").top - header.bottom;
            if (during < header.bottom || during > header.bottom + height / 8)
                throw new AssertionError("User message was not pinned under the title: " + during);
            await(args.getString("reply"));
            await("重新生成");
            SystemClock.sleep(650);
            int after = bounds(prompt).top;
            if (Math.abs(after - during) > 1)
                throw new AssertionError("Pinned user moved from " + during + " to " + after);
            if (find(ui.getRootInActiveWindow(), args.getString("thought")) != null)
                throw new AssertionError("Thinking card remained expanded");
            screenshot("pinned");
            result.putString("pin", during + " -> " + after + " px");

            int x = bounds("消息").centerX();
            int upper = header.bottom + height / 4, lower = header.bottom + height * 3 / 4;
            swipe(x, upper, lower); // make room below the current scroll position
            swipe(x, lower, upper);
            awaitTitle(title, false);
            screenshot("header-hidden");
            swipe(x, upper, lower);
            awaitTitle(title, true);
            screenshot("header-visible");
            finish(Activity.RESULT_OK, result);
        } catch (Throwable failure) {
            result.putString("failure", failure.toString());
            finish(Activity.RESULT_CANCELED, result);
        }
    }
}
