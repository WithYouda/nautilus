package dev.nautilus.coldcheck;

import android.app.*;
import android.app.UiAutomation;
import android.content.*;
import android.graphics.Rect;
import android.os.*;
import android.view.*;
import android.view.accessibility.*;

import java.io.*;
import java.util.*;

public class ColdCheck extends Instrumentation {
    private Bundle args;
    private UiAutomation ui;
    private String pkg = "com.nautilus.homepreview";

    public void onCreate(Bundle b) {
        args = b;
        start();
    }

    String shell(String cmd) throws Exception {
        ParcelFileDescriptor fd = ui.executeShellCommand(cmd);
        try (BufferedReader r =
                new BufferedReader(
                        new InputStreamReader(new ParcelFileDescriptor.AutoCloseInputStream(fd)))) {
            StringBuilder s = new StringBuilder();
            String line;
            while ((line = r.readLine()) != null) s.append(line).append('\n');
            return s.toString().trim();
        }
    }

    AccessibilityNodeInfo find(String visibleText, boolean exact) {
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        if (root == null
                || root.getPackageName() == null
                || !pkg.contentEquals(root.getPackageName())) return null;
        for (AccessibilityNodeInfo n : root.findAccessibilityNodeInfosByText(visibleText)) {
            if (!n.isVisibleToUser()) continue;
            if (!exact
                    || visibleText.contentEquals(n.getText() == null ? "" : n.getText())
                    || visibleText.contentEquals(
                            n.getContentDescription() == null ? "" : n.getContentDescription()))
                return n;
        }
        return null;
    }

    AccessibilityNodeInfo await(String text, boolean exact, long deadline) {
        AccessibilityNodeInfo v;
        while ((v = find(text, exact)) == null && SystemClock.elapsedRealtime() < deadline)
            SystemClock.sleep(8);
        if (v == null) throw new AssertionError("missing " + text);
        return v;
    }

    Rect bounds(AccessibilityNodeInfo v) {
        Rect r = new Rect();
        v.getBoundsInScreen(r);
        return r;
    }

    void tap(Rect r) throws Exception {
        shell("cmd input tap " + r.centerX() + " " + r.centerY());
    }

    // UiAutomation synchronizes the window input transactions before delivering this
    // touchscreen gesture. A shell tap during a launcher transition can go to the old surface.
    void touchVisibleAction(Rect bounds) {
        long down = SystemClock.uptimeMillis();
        for (int action : new int[] {MotionEvent.ACTION_DOWN, MotionEvent.ACTION_UP}) {
            MotionEvent event =
                    MotionEvent.obtain(
                            down,
                            SystemClock.uptimeMillis(),
                            action,
                            bounds.exactCenterX(),
                            bounds.exactCenterY(),
                            0);
            event.setSource(InputDevice.SOURCE_TOUCHSCREEN);
            try {
                if (!ui.injectInputEvent(event, true))
                    throw new AssertionError("touch injection failed");
            } finally {
                event.recycle();
            }
        }
    }

    volatile long homeFrame, recordsFrame, systemHome, inputReady;
    ParcelFileDescriptor stream;

    void startTrace() throws Exception {
        stream = ui.executeShellCommand("logcat -T 1 -s NautilusHome:I ActivityTaskManager:I");
        Thread reader =
                new Thread(
                        () -> {
                            try (BufferedReader r =
                                    new BufferedReader(
                                            new InputStreamReader(
                                                    new ParcelFileDescriptor.AutoCloseInputStream(
                                                            stream)))) {
                                String line;
                                while ((line = r.readLine()) != null) {
                                    if (line.contains("Displayed " + pkg + "/"))
                                        systemHome = SystemClock.elapsedRealtime();
                                    if (line.contains("input ready "))
                                        inputReady =
                                                Long.parseLong(
                                                        line.substring(
                                                                        line.lastIndexOf(
                                                                                        "input"
                                                                                            + " ready"
                                                                                            + " ")
                                                                                + 12)
                                                                .trim());
                                    int i = line.lastIndexOf(" committed ");
                                    if (i < 0) continue;
                                    long value = Long.parseLong(line.substring(i + 11).trim());
                                    if (line.contains("home committed")) homeFrame = value;
                                    if (line.contains("records committed")) recordsFrame = value;
                                }
                            } catch (Exception ignored) {
                            }
                        });
        reader.setDaemon(true);
        reader.start();
    }

    AccessibilityNodeInfo icon() {
        AccessibilityNodeInfo root = ui.getRootInActiveWindow();
        if (root == null
                || root.getPackageName() == null
                || !root.getPackageName().toString().contains("launcher")) return null;
        for (AccessibilityNodeInfo n : root.findAccessibilityNodeInfosByText("学海无涯")) {
            if (n.isVisibleToUser() && "学海无涯".contentEquals(n.getText() == null ? "" : n.getText()))
                return n;
        }
        return null;
    }

    void swipeDrawer() throws Exception {
        android.util.DisplayMetrics metrics = getTargetContext().getResources().getDisplayMetrics();
        int x = metrics.widthPixels / 2, h = metrics.heightPixels;
        shell("cmd input swipe " + x + " " + h * 85 / 100 + " " + x + " " + h / 5 + " 220");
    }

    AccessibilityNodeInfo launcherIcon() throws Exception {
        AccessibilityNodeInfo n = icon();
        if (n != null) return n;
        swipeDrawer();
        SystemClock.sleep(400);
        for (int i = 0; i < 6; i++) {
            n = icon();
            if (n != null) return n;
            swipeDrawer();
            SystemClock.sleep(280);
        }
        throw new AssertionError("app icon was not visible");
    }

    // Optional stage check, run after the measurement. With the runtime log tag enabled
    // it also lets the full service finish starting before the next background kill.
    private void verifyServiceOrder(String pid) throws Exception {
        long until = SystemClock.elapsedRealtime() + 60000;
        while (SystemClock.elapsedRealtime() < until) {
            String log = shell("logcat -d --pid=" + pid + " -s NautilusRuntime:I NautilusHome:I");
            int service = log.indexOf("startup host-start-total");
            if (service >= 0) {
                int record = log.indexOf("records committed");
                if (record < 0 || record > service)
                    throw new AssertionError("records waited for the host");
                return;
            }
            SystemClock.sleep(450);
        }
        throw new AssertionError("runtime did not report completion");
    }

    private long verifyPixels(Rect box, boolean dial, long deadline) {
        while (SystemClock.elapsedRealtime() < deadline) {
            android.graphics.Bitmap shot = ui.takeScreenshot();
            if (shot == null) continue;
            long captured = SystemClock.elapsedRealtime();
            int count = 0;
            for (int y = Math.max(0, box.top); y < Math.min(shot.getHeight(), box.bottom); y += 5)
                for (int x = Math.max(0, box.left);
                        x < Math.min(shot.getWidth(), box.right);
                        x += 5) {
                    int pixel = shot.getPixel(x, y) & 0xffffff;
                    if (pixel == (dial ? 0xe7eaeb : 0xd73520)) count++;
                }
            shot.recycle();
            if (count > (dial ? 80 : 12)) return captured;
            SystemClock.sleep(8);
        }
        throw new AssertionError(
                "the " + (dial ? "record dial" : "home title") + " was not on the display");
    }

    public void onStart() {
        Bundle out = new Bundle();
        StringBuilder rows = new StringBuilder();
        try {
            String mode = args.getString("mode", "kill");
            if (mode.equals("access")) {
                com.nautilus.pythonprobe.HomeAccessCheck.run(getTargetContext());
                out.putString("stream", "native access boundaries verified");
                finish(Activity.RESULT_OK, out);
                return;
            }
            if (!mode.equals("kill") && !mode.equals("force-stop"))
                throw new IllegalArgumentException("choose kill, force-stop or access");
            ui = getUiAutomation();
            startTrace();
            android.graphics.Bitmap captureSetup = ui.takeScreenshot();
            if (captureSetup != null) captureSetup.recycle();
            int count = Integer.parseInt(args.getString("count", "3"));
            String total = args.getString("total", "");
            if (total.isEmpty()) throw new AssertionError("missing independent weekly total");
            String days = args.getString("days", "0");
            for (int i = 0; i < count; i++) {
                String oldPid = shell("pidof " + pkg);
                if (oldPid.isEmpty())
                    throw new AssertionError("expected a live process before backgrounding");
                shell("input keyevent KEYCODE_HOME");
                SystemClock.sleep(400);
                AccessibilityNodeInfo icon = launcherIcon();
                shell("am " + mode + " " + pkg);
                for (int j = 0; j < 60 && !shell("pidof " + pkg).isEmpty(); j++) {
                    SystemClock.sleep(200);
                    if (j % 5 == 4) shell("am " + mode + " " + pkg);
                }
                if (!shell("pidof " + pkg).isEmpty())
                    throw new AssertionError("old process is still alive");
                // Send a touch to the actual app icon on the launcher.
                if (!icon.refresh()) throw new AssertionError("launcher icon changed");
                Rect launcherTarget = bounds(icon);
                long start = SystemClock.elapsedRealtime();
                tap(launcherTarget);
                long deadline = start + 30000;
                await("本周学习 " + days + " 天", true, deadline);
                while ((homeFrame < start || systemHome < start || inputReady < start)
                        && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(4);
                if (homeFrame < start || systemHome < start || inputReady < start)
                    throw new AssertionError("home frame did not commit");
                Rect recordTarget = bounds(await("学习记录", true, deadline));
                long home = SystemClock.elapsedRealtime();
                if ("1".equals(args.getString("inspectHome")))
                    verifyPixels(recordTarget, false, deadline);
                // A launcher can still be moving its window when accessibility first publishes
                // the title. Resolve the explicit action again after confirming actual pixels.
                Rect readyAction = bounds(await("查看记录  →", true, deadline));
                touchVisibleAction(readyAction);
                await(total, true, deadline);
                long loaded = SystemClock.elapsedRealtime();
                android.util.DisplayMetrics metrics =
                        getTargetContext().getResources().getDisplayMetrics();
                // The live total is checked above. Look for the actual dial in its content area,
                // independently of its accessibility geometry or any application timestamps.
                Rect chartRegion =
                        new Rect(
                                metrics.widthPixels / 15,
                                metrics.heightPixels / 8,
                                metrics.widthPixels * 14 / 15,
                                metrics.heightPixels * 3 / 5);
                long screen = verifyPixels(chartRegion, true, deadline);
                while (recordsFrame < start && SystemClock.elapsedRealtime() < deadline)
                    SystemClock.sleep(4);
                long initial = homeFrame, painted = recordsFrame;
                if (painted < start || initial < start)
                    throw new AssertionError("missing actual frame");
                if (oldPid.equals(shell("pidof " + pkg)))
                    throw new AssertionError("process was reused");
                rows.append("sample ")
                        .append(i + 1)
                        .append(" mode=")
                        .append(mode)
                        .append(" deviceStartMs=")
                        .append(start)
                        .append(" homeFrameMs=")
                        .append(initial - start)
                        .append(" homeObservedMs=")
                        .append(home - start)
                        .append(" recordsFrameMs=")
                        .append(painted - start)
                        .append(" recordsObservedMs=")
                        .append(loaded - start)
                        .append(" screenCopyMs=")
                        .append(screen - start)
                        .append(" endMs=")
                        .append(Math.max(painted, loaded) - start)
                        .append('\n');
                Bundle sample = new Bundle();
                sample.putString("stream", rows.substring(rows.lastIndexOf("sample ")));
                sendStatus(0, sample);
                if ("1".equals(args.getString("verifyOrder")))
                    verifyServiceOrder(shell("pidof " + pkg));
            }
            out.putString("stream", "verified " + count + " cold launches\n");
            finish(Activity.RESULT_OK, out);
        } catch (Throwable e) {
            out.putString("stream", rows + e.toString() + "\n");
            finish(Activity.RESULT_CANCELED, out);
        }
    }
}
