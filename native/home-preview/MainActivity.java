package com.nautilus.homepreview;

import android.app.Activity;
import android.os.Bundle;
import android.graphics.Color;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebChromeClient;
import android.widget.LinearLayout;
import android.view.View;
import android.view.Display;
import android.view.WindowManager;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import org.json.JSONObject;
import org.json.JSONArray;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.temporal.ChronoUnit;
import java.time.format.DateTimeFormatter;
import java.util.HashSet;
import java.util.Set;

/** Offline rendering of the production frontend, with synthetic read-only responses. */
public class MainActivity extends Activity {
    private WebView web;
    private JSONObject fixtures;
    private static final String HOST = "preview.nautilus.local";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        try (InputStream in = getAssets().open("fixtures.json")) {
            java.io.ByteArrayOutputStream bytes = new java.io.ByteArrayOutputStream();
            byte[] buffer = new byte[8192]; int n;
            while ((n = in.read(buffer)) != -1) bytes.write(buffer, 0, n);
            fixtures = new JSONObject(bytes.toString("UTF-8"));
        } catch (Exception e) { throw new IllegalStateException("Preview fixtures unavailable", e); }
        Display display = getWindowManager().getDefaultDisplay();
        Display.Mode active = display.getMode(), preferred = active;
        for (Display.Mode candidate : display.getSupportedModes()) {
            if (candidate.getPhysicalWidth() == active.getPhysicalWidth() && candidate.getPhysicalHeight() == active.getPhysicalHeight()
                    && candidate.getRefreshRate() <= 120.5f && candidate.getRefreshRate() > preferred.getRefreshRate()) preferred = candidate;
        }
        WindowManager.LayoutParams parameters = getWindow().getAttributes();
        parameters.preferredDisplayModeId = preferred.getModeId(); getWindow().setAttributes(parameters);
        int paper = Color.WHITE;
        getWindow().setStatusBarColor(paper);
        getWindow().setNavigationBarColor(paper);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        LinearLayout root = new LinearLayout(this); root.setOrientation(LinearLayout.VERTICAL); root.setBackgroundColor(paper); root.setFitsSystemWindows(true);
        web = new WebView(this); web.setBackgroundColor(paper);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        web.getSettings().setAllowContentAccess(false);
        web.getSettings().setMixedContentMode(android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return !HOST.equals(request.getUrl().getHost()) || !"https".equals(request.getUrl().getScheme());
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                String path = request.getUrl().getPath();
                if (!"https".equals(request.getUrl().getScheme()) || !HOST.equals(request.getUrl().getHost()) || path == null || path.contains("..")) return denied();
                if (path.startsWith("/api/")) {
                    if (!"GET".equals(request.getMethod())) return denied();
                    String key = path;
                    if (path.endsWith("/statistics")) {
                        return statistics(request);
                    }
                    JSONObject value = fixtures.optJSONObject(key);
                    if (value == null && fixtures.optJSONArray(key) != null) return json(200, fixtures.optJSONArray(key).toString());
                    return value == null ? denied() : json(200, value.toString());
                }
                String file = path.equals("/") ? "index.html" : path.substring(1);
                String mime = file.endsWith(".js") ? "text/javascript" : file.endsWith(".css") ? "text/css" : file.endsWith(".png") ? "image/png" : file.endsWith(".svg") ? "image/svg+xml" : file.endsWith(".woff2") ? "font/woff2" : file.endsWith(".woff") ? "font/woff" : file.endsWith(".ttf") ? "font/ttf" : "text/html";
                try { return new WebResourceResponse(mime, "UTF-8", 200, "OK", Collections.singletonMap("Cache-Control", file.equals("index.html") ? "no-store" : "public, max-age=86400"), getAssets().open("web/" + file)); }
                catch (Exception e) { return new WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", Collections.emptyMap(), new ByteArrayInputStream(new byte[0])); }
            }
        });
        root.addView(web, new LinearLayout.LayoutParams(-1, 0, 1)); setContentView(root);
        web.loadUrl("https://" + HOST + "/");
    }
    // Only the five synthetic intervals bundled with this preview are aggregated here.
    private WebResourceResponse statistics(WebResourceRequest request) {
        try {
            String kind = request.getUrl().getQueryParameter("kind");
            String timezone = request.getUrl().getQueryParameter("timezone");
            if (!"Asia/Shanghai".equals(timezone)) return denied();
            LocalDate anchor = LocalDate.parse(request.getUrl().getQueryParameter("anchor"));
            LocalDate first = anchor, last;
            int count;
            if ("week".equals(kind)) { first = anchor.minusDays(anchor.getDayOfWeek().getValue()-1); last = first.plusDays(7); count = 42; }
            else if ("month".equals(kind)) { first = anchor.withDayOfMonth(1); last = first.plusMonths(1); count = first.lengthOfMonth(); }
            else if ("year".equals(kind)) { first = anchor.withDayOfYear(1); last = first.plusYears(1); count = 12; }
            else if ("range".equals(kind)) { last = LocalDate.parse(request.getUrl().getQueryParameter("end")).plusDays(1); count = (int)ChronoUnit.DAYS.between(first,last); }
            else if ("day".equals(kind)) { last = first.plusDays(1); count = 24; }
            else return denied();
            if (count < 1 || first.getYear() < 1900 || last.minusDays(1).getYear() > 9998) return denied();
            ZoneId zone = ZoneId.of(timezone);
            Instant low = first.atStartOfDay(zone).toInstant(), high = last.atStartOfDay(zone).toInstant();
            JSONArray bins = new JSONArray();
            for (int i=0;i<count;i++) bins.put(new JSONObject().put("seconds",0).put("segments",new JSONArray()));
            Set<LocalDate> dates = new HashSet<>();
            JSONArray intervals = fixtures.getJSONArray("preview_intervals");
            double total = 0;
            for (int i=0;i<intervals.length();i++) {
                JSONObject interval = intervals.getJSONObject(i);
                Instant start = Instant.parse(interval.getString("start")), end = Instant.parse(interval.getString("end"));
                if (start.isBefore(low)) start = low;
                if (end.isAfter(high)) end = high;
                while (start.isBefore(end)) {
                    ZonedDateTime local = start.atZone(zone);
                    Instant next = local.truncatedTo(ChronoUnit.HOURS).plusHours(1).toInstant();
                    if (next.isAfter(end)) next = end;
                    int day = (int)ChronoUnit.DAYS.between(first,local.toLocalDate());
                    int index = "day".equals(kind)?local.getHour():"week".equals(kind)?day*6+local.getHour()/4:"year".equals(kind)?local.getMonthValue()-1:day;
                    double seconds = (next.toEpochMilli()-start.toEpochMilli())/1000.0;
                    JSONObject bin = bins.getJSONObject(index);
                    bin.put("seconds",bin.getDouble("seconds")+seconds);
                    bin.getJSONArray("segments").put(new JSONObject().put("start",DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(local)).put("end",DateTimeFormatter.ISO_OFFSET_DATE_TIME.format(next.atZone(zone))).put("seconds",seconds));
                    total += seconds; dates.add(local.toLocalDate()); start = next;
                }
            }
            return json(200,new JSONObject().put("kind",kind).put("first",first.toString()).put("last",last.toString()).put("timezone",timezone).put("span_seconds",(high.toEpochMilli()-low.toEpochMilli())/1000.0).put("seconds",total).put("days",dates.size()).put("bins",bins).toString());
        } catch (Exception e) { return json(422,"{\"detail\":{\"message\":\"请选择有效的起止日期。\"}}"); }
    }
    private WebResourceResponse json(int status, String body) {
        return new WebResourceResponse("application/json", "UTF-8", status, status == 200 ? "OK" : "Unavailable", Collections.singletonMap("Cache-Control", "no-store"), new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)));
    }
    private WebResourceResponse denied() {
        return json(422, "{\"detail\":{\"message\":\"此操作暂不可用。\"}}");
    }
    @Override public void onBackPressed() {
        web.evaluateJavascript("(()=>{if(document.querySelector('.scene-detail')){window.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));return true;}return false;})()", new android.webkit.ValueCallback<String>() {
            @Override public void onReceiveValue(String handled) {
                if (!"true".equals(handled)) { if (web.canGoBack()) web.goBack(); else finish(); }
            }
        });
    }
    @Override protected void onDestroy() { if (web != null) web.destroy(); super.onDestroy(); }
}
