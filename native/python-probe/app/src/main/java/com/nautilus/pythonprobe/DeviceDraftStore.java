package com.nautilus.pythonprobe;

import android.content.Context;
import android.content.SharedPreferences;
import android.webkit.JavascriptInterface;

/** Synchronous disk acknowledgement for device drafts only, never credentials. */
public final class DeviceDraftStore {
    private final SharedPreferences drafts;
    DeviceDraftStore(Context context) { drafts = context.getSharedPreferences("device-drafts", Context.MODE_PRIVATE); }
    private boolean allowed(String key) { return key != null && key.startsWith("nautilus.device-draft:"); }
    @JavascriptInterface public String read(String key) { return allowed(key) ? drafts.getString(key, null) : null; }
    @JavascriptInterface public boolean write(String key, String value) {
        return allowed(key) && value != null && drafts.edit().putString(key, value).commit();
    }
}
