package com.nautilus.compose.room;

import android.app.Activity;
import android.app.Instrumentation;
import android.app.UiAutomation;
import android.graphics.Bitmap;
import android.graphics.Rect;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.InputDevice;
import android.view.MotionEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;

/** Exercises the installed Compose room with real touch input. On a disposable emulator, open
 * New Conversation once to initialize the test identity, stop the app and load immersive-room.sql.
 * Open the fixture room, turn on immersive mode from its menu, then run with -e theme day or night.
 * For the night check, switch the app's actual theme before returning to the room. */
public final class ImmersiveAnswerCheck extends Instrumentation {
    private static final String TITLE = "从图像读懂运动";
    private static final String THOUGHT = "先把位移、速度与加速度按顺序排好。";
    private static final String[] BUTTONS = {"思考展示", "复制全文", "重新生成", "创建分支", "回答信息", "更多"};
    private UiAutomation ui;
    private String theme;
    private int width, height, safeTop, safeBottom;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        theme = args.getString("theme", "day");
        start();
    }

    private static void require(boolean check, String message) {
        if (!check) throw new AssertionError(message);
    }

    private AccessibilityNodeInfo find(AccessibilityNodeInfo node, String label) {
        if (node == null) return null;
        if (node.isVisibleToUser() && (label.contentEquals(String.valueOf(node.getText())) ||
                label.contentEquals(String.valueOf(node.getContentDescription())))) return node;
        for (int i = node.getChildCount() - 1; i >= 0; i--) {
            AccessibilityNodeInfo found = find(node.getChild(i), label);
            if (found != null) return found;
        }
        return null;
    }

    private AccessibilityNodeInfo node(String label) {
        return find(ui.getRootInActiveWindow(), label);
    }

    private AccessibilityNodeInfo await(String label) {
        long until = SystemClock.uptimeMillis() + 7000;
        do {
            AccessibilityNodeInfo found = node(label);
            if (found != null) return found;
            SystemClock.sleep(100);
        } while (SystemClock.uptimeMillis() < until);
        throw new AssertionError("Missing " + label);
    }

    private void awaitGone(String label) {
        long until = SystemClock.uptimeMillis() + 7000;
        while (node(label) != null) {
            require(SystemClock.uptimeMillis() < until, "Still visible after transition: " + label);
            SystemClock.sleep(100);
        }
    }

    private static Rect bounds(AccessibilityNodeInfo node) {
        Rect r = new Rect();
        node.getBoundsInScreen(r);
        return r;
    }

    private Rect scrollWindow(String label) {
        for (AccessibilityNodeInfo n = await(label); n != null; n = n.getParent())
            if (n.isScrollable()) return bounds(n);
        throw new AssertionError("Missing scroll window around " + label);
    }

    private void touch(long start, int action, int x, int y) {
        MotionEvent event = MotionEvent.obtain(start, SystemClock.uptimeMillis(), action, x, y, 0);
        event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
        try { require(ui.injectInputEvent(event, true), "Touch injection failed"); }
        finally { event.recycle(); }
    }

    private void tap(int x, int y) {
        long start = SystemClock.uptimeMillis();
        touch(start, MotionEvent.ACTION_DOWN, x, y);
        SystemClock.sleep(45);
        touch(start, MotionEvent.ACTION_UP, x, y);
    }

    private void press(String label) {
        Rect r = bounds(await(label));
        tap(r.centerX(), r.centerY());
    }

    private void swipe(int x, int y, int distance) {
        long start = SystemClock.uptimeMillis();
        touch(start, MotionEvent.ACTION_DOWN, x, y);
        for (int i = 1; i <= 16; i++) {
            SystemClock.sleep(22);
            touch(start, MotionEvent.ACTION_MOVE, x, y + distance * i / 16);
        }
        SystemClock.sleep(110); // End at rest, so reproducibility does not depend on fling velocity.
        touch(start, MotionEvent.ACTION_UP, x, y + distance);
        SystemClock.sleep(450);
    }

    private Rect positionLastAnswer() {
        int target = height * 70 / 100;
        for (int i = 0; i < 16; i++) {
            AccessibilityNodeInfo n = node(TITLE);
            int dy;
            if (n == null) {
                // Opening an existing room naturally starts at the last line of the answer.
                // At the very beginning the question above the target is visible instead.
                boolean previous = node("为什么速度表显示的是瞬时速度？") != null;
                dy = (previous ? -1 : 1) * height / 4;
            } else {
                Rect r = bounds(n);
                dy = target - r.centerY();
                if (Math.abs(dy) < height / 10) return r;
            }
            dy = Math.max(-height / 4, Math.min(height / 4, dy));
            swipe(width / 2, height / 2, dy);
        }
        throw new AssertionError("Could not position the last answer in the lower viewport");
    }

    private void screenshot(String name) throws IOException {
        Bitmap shot = ui.takeScreenshot();
        File file = new File(getContext().getExternalFilesDir(null), name + ".png");
        try (FileOutputStream output = new FileOutputStream(file)) {
            require(shot.compress(Bitmap.CompressFormat.PNG, 100, output), "PNG encoding failed");
        } finally { shot.recycle(); }
    }

    private Rect toolbar() {
        Rect group = new Rect();
        int right = 0;
        for (String button : BUTTONS) {
            Rect r = bounds(await(button));
            require(!r.isEmpty() && r.left >= 0 && r.right <= width && r.top > safeTop && r.bottom < safeBottom,
                    button + " clipped at " + r);
            require(r.centerX() > right, "Incorrect toolbar order at " + button);
            right = r.centerX();
            group.union(r);
        }
        require(Math.abs(group.centerX() - width / 2) <= 5, "Toolbar not centered: " + group);
        return group;
    }

    private static float changed(Bitmap a, Bitmap b, Rect window) {
        int changed = 0, total = 0;
        for (int y = window.top + 12; y < window.bottom - 12; y += 4) {
            for (int x = window.left + 12; x < window.right - 12; x += 4) {
                int c = a.getPixel(x, y), d = b.getPixel(x, y);
                if (Math.abs((c & 255) - (d & 255)) > 18) changed++;
                total++;
            }
        }
        return (float) changed / Math.max(1, total);
    }

    private void checkScroll(Rect moving, Rect still) {
        Bitmap before = ui.takeScreenshot();
        swipe(moving.centerX(), moving.bottom - moving.height() / 5, -moving.height() / 2);
        Bitmap after = ui.takeScreenshot();
        try {
            float scroll = changed(before, after, moving), drift = changed(before, after, still);
            require(scroll > .015f && drift < .008f, "Independent scrolling: motion=" + scroll + ", drift=" + drift);
        } finally { before.recycle(); after.recycle(); }
    }

    @Override public void onStart() {
        Bundle result = new Bundle();
        try {
            ui = getUiAutomation();
            Bitmap screen = ui.takeScreenshot();
            width = screen.getWidth(); height = screen.getHeight(); screen.recycle();
            android.content.res.Resources res = getContext().getResources();
            safeTop = res.getDimensionPixelSize(res.getIdentifier("status_bar_height", "dimen", "android"));
            safeBottom = height - res.getDimensionPixelSize(res.getIdentifier("navigation_bar_height", "dimen", "android"));
            Rect origin = positionLastAnswer();
            require(node("思考了") == null && node("重新生成") == null, "Standard actions visible at rest");
            String prefix = "immersive-" + theme + "-";
            screenshot(prefix + "rest");
            tap(origin.centerX(), origin.centerY());
            SystemClock.sleep(65);
            tap(origin.centerX(), origin.centerY());
            await("思考展示");
            SystemClock.sleep(500);
            Rect lifted = bounds(await(TITLE));
            toolbar();
            screenshot(prefix + "lifted");
            press("思考展示");
            await(THOUGHT);
            SystemClock.sleep(550);
            Rect heading = bounds(await("思考过程")), actions = toolbar();
            require(heading.top >= safeTop && heading.top < lifted.top && lifted.top < origin.top,
                    "Expected whole card to rise: rest=" + origin + ", lifted=" + lifted + ", expanded=" + heading);
            require(heading.bottom < actions.top, "Thought overlaps toolbar");
            screenshot(prefix + "expanded");
            result.putString("geometry", "rest=" + origin + ", lifted=" + lifted + ", expanded=" + heading +
                    ", toolbar=" + actions + ", system safe=" + safeTop + ".." + safeBottom);
            if ("day".equals(theme)) {
                Rect prose = scrollWindow(TITLE), thought = scrollWindow(THOUGHT);
                require(thought.bottom <= prose.top && prose.bottom < actions.top, "Windows overlap");
                checkScroll(thought, prose);
                checkScroll(prose, thought);
                result.putString("scroll", "Both windows moved independently: " + thought + " / " + prose);
                press("思考展示");
                awaitGone("思考过程");
                press("回答信息");
                await("输入（缓存）");
                ui.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_BACK);
                SystemClock.sleep(350);
                press("复制全文");
                await("已复制");
            }
            // The lateral gutter belongs to the scrim even when long content fills the height.
            tap(2, height / 2);
            await("消息");
            SystemClock.sleep(450);
            Rect restored = bounds(await(TITLE));
            require(Math.abs(restored.top - origin.top) <= 1, "Background list moved: " + origin + " -> " + restored);
            result.putString("restored", restored.toString());
            finish(Activity.RESULT_OK, result);
        } catch (Throwable error) {
            result.putString("failure", error.toString());
            try { screenshot("immersive-failure"); } catch (Exception ignored) {}
            finish(Activity.RESULT_CANCELED, result);
        }
    }
}
