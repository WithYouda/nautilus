package com.nautilus.runtime;

import android.app.Activity;
import android.content.Intent;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import com.nautilus.pythonprobe.LocalAppActivity;
import org.json.JSONException;
import org.json.JSONObject;

/** Private bridge called from embedded Python, never registered with WebView or an HTTP router. */
public final class StudyDeviceBridge {
    static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static Request current;

    static JSONObject json(Object... pairs) {
        JSONObject object = new JSONObject();
        try {
            for (int i = 0; i < pairs.length; i += 2) object.put((String) pairs[i], pairs[i+1]);
        } catch (JSONException impossible) { throw new IllegalArgumentException(impossible); }
        return object;
    }

    static JSONObject error(String code, String message) {
        return json("ok", false, "code", code, "message", message);
    }

    static final class Request {
        final String token;
        final String name;
        final JSONObject args;
        final long deadline = SystemClock.elapsedRealtime() + 180_000;
        volatile JSONObject result;
        volatile boolean dispatched;
        Runnable cleanup;
        StudyDeviceApproval activity;
        final Runnable timeout = () -> fail("device_timeout", "等待设备确认或系统回执超时。");

        Request(String token, String name, JSONObject args) {
            this.token = token;
            this.name = name;
            this.args = args;
        }

        boolean live() {
            return request(token) == this && SystemClock.elapsedRealtime() < deadline;
        }

        void fail(String code, String message) {
            finish(json("ok", false, "code", code, "message", message, "unknown", dispatched));
        }

        void finish(JSONObject reply) {
            synchronized (StudyDeviceBridge.class) {
                if (result != null) return;
                result = reply;
            }
            MAIN.removeCallbacks(timeout);
            MAIN.post(() -> {
                if (cleanup != null) { cleanup.run(); cleanup = null; }
                StudyPhoneService.release(this);
                if (activity != null && !activity.isFinishing()) activity.finish();
            });
        }
    }

    static synchronized Request request(String token) {
        return current != null && current.token.equals(token) && current.result == null ? current : null;
    }

    public static synchronized String begin(String token, String name, String raw) throws JSONException {
        if (current != null) return error("device_busy", "设备上已有一个操作等待处理。").toString();
        Request r = new Request(token, name, new JSONObject(raw));
        current = r;
        MAIN.postDelayed(r.timeout, 180_000);
        MAIN.post(() -> {
            if (!r.live()) return;
            Activity host = LocalAppActivity.studyDeviceHost();
            if (host == null) { r.fail("device_foreground_required", "请先打开本机学习室，再发起操作。"); return; }
            try {
                host.startActivity(new Intent(host, StudyDeviceApproval.class).putExtra("request", token));
            } catch (RuntimeException e) { r.fail("device_unavailable", "无法打开本次设备确认。"); }
        });
        return null;
    }

    public static synchronized String poll(String token) {
        if (current == null || !current.token.equals(token)) return error("device_canceled", "本次设备操作已结束。").toString();
        if (current.result == null && SystemClock.elapsedRealtime() >= current.deadline) current.timeout.run();
        return current.result == null ? null : current.result.toString();
    }

    public static synchronized void cancel(String token) {
        if (current == null || !current.token.equals(token)) return;
        current.fail("device_canceled", "本次设备操作已取消。");
        current = null;
    }

    private StudyDeviceBridge() {}
}
