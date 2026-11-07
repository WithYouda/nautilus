package com.nautilus.runtime;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.os.Bundle;
import com.chaquo.python.Python;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

/** Explicit device recovery and artifact checks. Included only in the instrumentation APK. */
public final class HarnessRecoveryCheck extends Instrumentation {
    private String checkName;
    @Override public void onCreate(Bundle args) {
        checkName = args.getString("check");
        super.onCreate(args);
        start();
    }

    @Override public void onStart() {
        Bundle report = new Bundle();
        try {
            String app = getTargetContext().getPackageName();
            if (!app.equals("com.nautilus.homepreview.harnesscheck")) throw new IllegalStateException("wrong target");
            if ("archive".equals(checkName) || "network".equals(checkName) || "repair".equals(checkName) || "range".equals(checkName)) {
                BoardArchiveProbe.run(this, report, checkName);
                finish(Activity.RESULT_OK, report);
                return;
            }
            Intent launch = new Intent().setClassName(app, "com.nautilus.pythonprobe.LocalAppActivity")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivitySync(launch);
            long deadline = android.os.SystemClock.elapsedRealtime() + 30000;
            while (!Python.isStarted() && android.os.SystemClock.elapsedRealtime() < deadline) Thread.sleep(100);
            if (!Python.isStarted()) throw new IllegalStateException("Python startup failed");
            String source;
            String script = ("coach-start".equals(checkName) || "coach-resume".equals(checkName)) ? "coach_recovery.py" :
                    "n11-arm".equals(checkName) ? "n11_arm.py"
                    : "n11-resume".equals(checkName) ? "n11_resume.py" : "resume_synthetic.py";
            try (InputStream input = getContext().getAssets().open(script);
                 ByteArrayOutputStream output = new ByteArrayOutputStream()) {
                byte[] buffer = new byte[4096];
                int count;
                while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                source = output.toString(StandardCharsets.UTF_8.name());
            }
            Python python = Python.getInstance();
            com.chaquo.python.PyObject globals = python.getBuiltins().callAttr("dict");
            globals.callAttr("__setitem__", "check_name", checkName == null ? "" : checkName);
            python.getBuiltins().callAttr("exec", source, globals);
            report.putString("recovery", globals.callAttr("__getitem__", "report").toString());
            finish(Activity.RESULT_OK, report);
        } catch (Exception error) {
            report.putString("failure", error.toString());
            finish(Activity.RESULT_CANCELED, report);
        }
    }
}
