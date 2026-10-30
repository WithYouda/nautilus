package com.nautilus.pythonprobe;

import android.app.Activity;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.TextView;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import java.io.File;

/** Standalone proof WebView. Deliberately has no native JavaScript interfaces. */
final class PyodideWebProbe {
    static void open(Activity activity) {
        if (!activity.getPackageName().equals("com.nautilus.pythonprobe")) throw new SecurityException();
        TextView loading = new TextView(activity); loading.setText("正在启动 Python 跨平台检查…"); activity.setContentView(loading);
        new Thread(() -> {
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(activity.getApplicationContext()));
                Python python = Python.getInstance();
                String root = new File(activity.getFilesDir(),"pyodide-proof").getAbsolutePath();
                python.getModule("sys").get("path").callAttr("insert",0,root);
                String url = python.getModule("server").callAttr("start",root,"127.0.0.1").toString();
                activity.runOnUiThread(() -> {
                    WebView.setWebContentsDebuggingEnabled(true);
                    WebView view = new WebView(activity);
                    view.getSettings().setJavaScriptEnabled(true);
                    view.getSettings().setDomStorageEnabled(true);
                    view.getSettings().setAllowFileAccess(false);
                    view.getSettings().setAllowContentAccess(false);
                    view.setWebViewClient(new WebViewClient());
                    activity.setContentView(view); view.loadUrl(url);
                });
            } catch (Throwable failure) {
                activity.runOnUiThread(() -> loading.setText(failure.toString()));
            }
        },"pyodide-proof").start();
    }
}
