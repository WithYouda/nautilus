package com.nautilus.runtime;

import android.app.Instrumentation;
import android.content.Context;
import android.os.Bundle;
import android.webkit.WebView;
import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Device-only test of the production artifact checker. */
final class BoardArchiveProbe {
    private static String asset(Context context, String name) throws IOException {
        try (InputStream input = context.getAssets().open(name);
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] block = new byte[8192];
            int count;
            while ((count = input.read(block)) != -1) output.write(block, 0, count);
            return output.toString(StandardCharsets.UTF_8.name());
        }
    }
    static void run(Instrumentation test, Bundle report, String checkName) throws Exception {
        Context context = test.getTargetContext();
        if (!Python.isStarted()) Python.start(new AndroidPlatform(context));
        Python python = Python.getInstance();
        PyObject globals = python.getBuiltins().callAttr("dict");
        globals.callAttr("__setitem__", "context", context);
        globals.callAttr("__setitem__", "check_name", checkName);
        globals.callAttr("__setitem__", "fixture",asset(test.getContext(), "repair".equals(checkName) ? "n08-broken-curve.json" : "checker-stone.json"));
        String script = asset(test.getContext(), "check_artifact_runtime.py");
        if ("noarchive".equals(checkName)) {
            try (ArtifactView view = new ArtifactView(context)) {
                globals.callAttr("__setitem__", "test_view", view);
                python.getBuiltins().callAttr("exec", script, globals);
            }
        } else {
            python.getBuiltins().callAttr("exec", script, globals);
        }
        JSONObject cases = new JSONObject(globals.callAttr("__getitem__","report").toString());
        report.putString("checks",cases.toString());
        if ("noarchive".equals(checkName) || "network".equals(checkName) || "repair".equals(checkName) || "range".equals(checkName)) {
            if (!cases.getBoolean("passed")) throw new IllegalStateException("Device check failed: " + cases);
        } else if (!"1.text".equals(cases.getJSONObject("false_claim").optString("failed_step"))
                || !"1.value".equals(cases.getJSONObject("fake_value").optString("failed_step"))
                || !cases.getJSONObject("touched").has("local_state_shape")
                || !cases.getJSONObject("touched").getBoolean("passed")
                || !cases.getJSONObject("filled").getBoolean("passed")
                || !cases.getBoolean("canceled_process_gone") || !cases.getBoolean("next_check_passed"))
            throw new IllegalStateException("Unexpected artifact check result: " + cases);
        report.putString("webview",WebView.getCurrentWebViewPackage().versionName);
    }
}
