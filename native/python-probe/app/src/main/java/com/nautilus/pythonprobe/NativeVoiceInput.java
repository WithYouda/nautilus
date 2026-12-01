// Recognizer selection and recovery design adapted from jackwener/DSH-Android (Apache-2.0).
package com.nautilus.pythonprobe;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.provider.Settings;
import android.speech.RecognitionListener;
import android.speech.RecognitionService;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;

import org.json.JSONException;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.function.Consumer;

/** Owned by LocalAppActivity. All entry points and recognition callbacks run on its main thread. */
final class NativeVoiceInput {
    static final int REQUEST_MIC = 55;
    static final int REQUEST_SPEECH = 56;

    private final Activity activity;
    private final Consumer<JSONObject> events;
    private SpeechRecognizer recognizer;
    private String heardText = "";
    // Keep outstanding system requests distinct from a page's interest in their results.
    private int systemRequest;
    private boolean acceptResult;

    NativeVoiceInput(Activity activity, Consumer<JSONObject> events) {
        this.activity = activity;
        this.events = events;
    }

    static ComponentName bestRecognizer(Context context) {
        List<ComponentName> services = new ArrayList<>();
        try {
            for (ResolveInfo info : context.getPackageManager().queryIntentServices(
                    new Intent(RecognitionService.SERVICE_INTERFACE), 0)) {
                if (info.serviceInfo != null && !context.getPackageName().equals(info.serviceInfo.packageName)) {
                    services.add(new ComponentName(info.serviceInfo.packageName, info.serviceInfo.name));
                }
            }
        } catch (RuntimeException unavailable) { return null; }
        if (services.isEmpty()) return null;
        try {
            String setting = Settings.Secure.getString(context.getContentResolver(), "voice_recognition_service");
            ComponentName selected = setting == null ? null : ComponentName.unflattenFromString(setting);
            if (services.contains(selected)) return selected;
        } catch (RuntimeException ignored) { /* Some devices restrict secure settings. */ }
        for (String pkg : new String[]{"com.google.android.googlequicksearchbox", "com.google.android.tts", "com.google.android.as"}) {
            for (ComponentName service : services) if (pkg.equals(service.getPackageName())) return service;
        }
        return services.get(0);
    }

    void start() {
        if (systemRequest != 0) {
            if (!acceptResult) reportError(8);
            return;
        }
        destroyRecognizer();
        heardText = "";
        ComponentName service = bestRecognizer(activity);
        boolean onDevice = false;
        if (Build.VERSION.SDK_INT >= 31) {
            try { onDevice = SpeechRecognizer.isOnDeviceRecognitionAvailable(activity); }
            catch (RuntimeException ignored) { /* Try an installed recognition service. */ }
        }
        if (!onDevice && service == null) {
            systemRequest = REQUEST_SPEECH;
            acceptResult = true;
            try {
                activity.startActivityForResult(buildIntent(), REQUEST_SPEECH);
            } catch (ActivityNotFoundException | SecurityException unavailable) {
                systemRequest = 0;
                error("no_recognizer", "未找到可用的语音识别服务");
            }
        } else if (activity.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            systemRequest = REQUEST_MIC;
            acceptResult = true;
            activity.requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQUEST_MIC);
        } else {
            listen(onDevice, service);
        }
    }

    void onPermission(boolean granted) {
        if (!takeResult(REQUEST_MIC)) return;
        if (granted) start();
        else reportError(9);
    }

    void onActivityResult(int result, Intent data) {
        if (!takeResult(REQUEST_SPEECH)) return;
        if (result == Activity.RESULT_OK) {
            finishText(firstText(data == null ? null : data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)));
        } else {
            cancel();
        }
    }

    private boolean takeResult(int request) {
        if (systemRequest != request) return false;
        systemRequest = 0;
        return acceptResult;
    }

    private Intent buildIntent() {
        return new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag())
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, activity.getPackageName());
    }

    private void listen(boolean onDevice, ComponentName service) {
        destroyRecognizer();
        try {
            SpeechRecognizer session = onDevice && Build.VERSION.SDK_INT >= 31
                ? SpeechRecognizer.createOnDeviceSpeechRecognizer(activity)
                : SpeechRecognizer.createSpeechRecognizer(activity, service);
            recognizer = session;
            session.setRecognitionListener(new RecognitionListener() {
                private long lastTime;
                private float lastLevel = -1f;

                @Override public void onReadyForSpeech(Bundle params) {
                    if (recognizer == session) emit("ready", null, null, null);
                }
                @Override public void onRmsChanged(float rmsdB) {
                    if (recognizer != session || !Float.isFinite(rmsdB)) return;
                    float level = Math.max(0f, Math.min(1f, (rmsdB + 2f) / 12f));
                    long now = SystemClock.elapsedRealtime();
                    if (now - lastTime < 60 && Math.abs(level - lastLevel) < .05f) return;
                    lastTime = now;
                    lastLevel = level;
                    emit("level", "level", level, null);
                }
                @Override public void onPartialResults(Bundle results) {
                    if (recognizer != session) return;
                    String text = recognitionText(results);
                    if (!text.isEmpty()) {
                        heardText = text;
                        emit("partial", "text", text, null);
                    }
                }
                @Override public void onResults(Bundle results) {
                    if (recognizer != session) return;
                    String text = recognitionText(results);
                    finishText(text.isEmpty() ? heardText : text);
                }
                @Override public void onError(int error) {
                    if (recognizer == session) handleFailure(error, onDevice, service);
                }
                @Override public void onBeginningOfSpeech() {}
                @Override public void onEndOfSpeech() {}
                @Override public void onBufferReceived(byte[] buffer) {}
                @Override public void onEvent(int type, Bundle params) {}
            });
            session.startListening(buildIntent());
        } catch (SecurityException denied) {
            handleFailure(9, onDevice, service);
        } catch (RuntimeException unavailable) {
            handleFailure(SpeechRecognizer.ERROR_CLIENT, onDevice, service);
        }
    }

    private static String recognitionText(Bundle results) {
        return firstText(results == null ? null : results.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION));
    }

    private static String firstText(List<String> results) {
        if (results != null) {
            for (String text : results) if (text != null && !text.trim().isEmpty()) return text.trim();
        }
        return "";
    }

    private void finishText(String text) {
        destroyRecognizer();
        emit("final", "text", text, null);
    }

    private void handleFailure(int code, boolean onDevice, ComponentName service) {
        if (code != SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
            if (!heardText.isEmpty()) { finishText(heardText); return; }
            if (onDevice && service != null) { listen(false, service); return; }
        }
        destroyRecognizer();
        reportError(code);
    }

    private void reportError(int code) {
        switch (code) {
            case 9: error("permission", "请在系统设置中开启麦克风权限"); break;
            case 6: case 7: error("no_match", "没听清，请再说一次"); break;
            case 1: case 2: case 4: case 11: error("network", "语音服务连接失败，请稍后再试"); break;
            case 8: case 10: error("busy", "语音服务正忙，请稍后再试"); break;
            case 3: error("audio", "无法使用麦克风"); break;
            case 12: case 13: error("language", "语音服务暂不支持当前语言"); break;
            default: error("other", "语音识别失败，请重试");
        }
    }

    private void error(String code, String message) { emit("error", "code", code, message); }

    private void emit(String type, String key, Object value, String message) {
        JSONObject event = new JSONObject();
        try {
            event.put("type", type);
            if (key != null) event.put(key, value);
            if (message != null) event.put("message", message);
        } catch (JSONException invalid) { throw new IllegalStateException(invalid); }
        events.accept(event);
    }

    void stop() {
        if (recognizer == null || heardText.isEmpty()) { cancel(); return; }
        try { recognizer.stopListening(); }
        catch (SecurityException denied) { handleFailure(9, false, null); }
        catch (RuntimeException unavailable) { finishText(heardText); }
    }

    void cancel() {
        acceptResult = false;
        destroyRecognizer();
        heardText = "";
        emit("idle", null, null, null);
    }

    boolean awaitingSystemResult() {
        // Both system screens may cover the host. No app recognizer is active while either is open.
        return systemRequest != 0;
    }

    void release() { cancel(); }

    private void destroyRecognizer() {
        SpeechRecognizer old = recognizer;
        recognizer = null;
        if (old == null) return;
        try { old.cancel(); }
        catch (RuntimeException ignored) {}
        try { old.destroy(); }
        catch (RuntimeException ignored) {}
    }

    void openSettings() {
        try {
            activity.startActivity(new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.fromParts("package", activity.getPackageName(), null)));
        } catch (ActivityNotFoundException unavailable) {
            error("other", "无法打开应用设置");
        }
    }
}
