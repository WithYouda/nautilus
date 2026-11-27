package com.nautilus.pythonprobe;

import android.content.Context;
import android.content.SharedPreferences;
import android.webkit.JavascriptInterface;

/** Synchronous disk acknowledgement for device drafts only, never credentials. */
public final class DeviceDraftStore {
    private final SharedPreferences drafts;
    private final String missing;
    DeviceDraftStore(Context context) {
        SharedPreferences selected = null;
        boolean legacy = false;
        try {
            String profile = HomeReadModel.activeProfileId(context.getFilesDir().getCanonicalFile());
            legacy = "default".equals(profile);
            String file = legacy ? "device-drafts" : "device-drafts-" + profile;
            selected = context.getSharedPreferences(file, Context.MODE_PRIVATE);
        } catch (Exception invalidRegistry) { /* Keep drafts inaccessible until the registry recovers. */ }
        drafts = selected;
        // Only the original profile can import an unpartitioned legacy WebView draft.
        missing = legacy ? null : "null";
    }

    String inventory() {
        return drafts == null ? "null" : new org.json.JSONObject(drafts.getAll()).toString();
    }
    private boolean allowed(String key) { return drafts != null && key != null && key.startsWith("nautilus.device-draft:"); }
    @JavascriptInterface public String read(String key) { return allowed(key) ? drafts.getString(key, missing) : missing; }
    @JavascriptInterface public boolean write(String key, String value) {
        return allowed(key) && value != null && drafts.edit().putString(key, value).commit();
    }
}
