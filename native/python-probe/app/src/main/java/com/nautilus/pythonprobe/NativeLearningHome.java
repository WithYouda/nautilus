package com.nautilus.pythonprobe;

import android.app.Activity;
import android.graphics.*;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.SystemClock;
import android.text.TextUtils;
import android.util.Log;
import android.util.TypedValue;
import android.view.*;
import android.widget.*;

import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.Locale;
import java.util.concurrent.Executor;
import java.util.function.Consumer;

/** First two local learning screens. Reads only the owner's active workspace. */
final class NativeLearningHome extends FrameLayout {
    private static final int INK = 0xff222025,
            RED = 0xffd73520,
            BLUE = 0xff385b70,
            LINE = 0xffdbe2e6;
    private static final String[] PANELS = {"records", "today", "resume", "teacher"};
    private static final int[] TOPS = {44, 242, 458, 674};
    private final Activity host;
    private final Executor reader;
    private final Consumer<String> openWorkspace;
    private HomeReadModel home;
    private HomeReadModel.Statistics stats;
    private Bitmap standing, resting;
    private final ShapedTitle[] headings = new ShapedTitle[4];
    private final TextView[] descriptions = new TextView[4], links = new TextView[4];
    private TextView taskTitle;
    private final LinearLayout[] modules = new LinearLayout[4];
    private final int[] moduleY = new int[4];
    private final PointF[] pins = {new PointF(), new PointF(), new PointF(), new PointF()};
    private int pressedPin = -1;
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG | Paint.FILTER_BITMAP_FLAG);
    private boolean records, alive = true;
    private String kind = "week";
    private LocalDate anchor, end;
    private final Runnable firstFrame;
    private boolean firstFrameSent, hostStarted, weekPrepared;

    private void startBusinessHost() {
        if (!alive || hostStarted) return;
        hostStarted = true;
        firstFrame.run();
    }

    private final Runnable startWhenIdle = this::startBusinessHost;
    private int generation;
    private LinearLayout bar;
    private ScrollView scroll;
    private LinearLayout detail;
    private int selectedBin = -1;
    private String lastDrawn;
    private final FrameLayout.LayoutParams fill = new FrameLayout.LayoutParams(-1, -1);

    NativeLearningHome(
            Activity host, Executor reader, Consumer<String> openWorkspace, Runnable firstFrame) {
        super(host);
        this.host = host;
        this.firstFrame = firstFrame;
        this.reader = reader;
        this.openWorkspace = openWorkspace;
        setBackgroundColor(-1);
        setWillNotDraw(false);
        getViewTreeObserver()
                .addOnPreDrawListener(
                        () -> {
                            observeDraw();
                            return true;
                        });
        showHome();
    }

    private int d(float n) {
        return Math.round(getResources().getDisplayMetrics().density * n);
    }

    private TextView text(String value, float size, int color) {
        TextView t = new TextView(host);
        t.setText(value);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, size);
        t.setTextColor(color);
        return t;
    }

    private GradientDrawable surface(int color, int edge, float radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(d(radius));
        if (edge != 0) bg.setStroke(d(1), edge);
        return bg;
    }

    private TextView action(String label, Runnable run) {
        TextView t = text(label, 14, BLUE);
        t.setGravity(Gravity.CENTER);
        t.setFocusable(true);
        t.setOnClickListener(v -> run.run());
        return t;
    }

    private void button(View v, String label, Runnable run) {
        v.setContentDescription(label);
        v.setFocusable(true);
        v.setOnClickListener(ignored -> run.run());
    }

    private void summary(LinearLayout parent, String value, boolean single) {
        if (value == null || value.isEmpty()) return;
        TextView t = text(value, 14, INK);
        t.setPadding(d(8), 0, 0, 0);
        if (single) {
            t.setSingleLine();
            t.setEllipsize(TextUtils.TruncateAt.END);
        }
        parent.addView(t);
    }

    private TextView caption(LinearLayout box) {
        TextView text = text("", 14, INK);
        text.setPadding(d(8), 0, 0, 0);
        text.setSingleLine();
        text.setEllipsize(TextUtils.TruncateAt.END);
        box.addView(text);
        return text;
    }

    private void showHome() {
        records = false;
        generation++;
        selectedBin = -1;
        lastDrawn = null;
        removePageContent();
        String[] names = {"学习记录", "今日学习", "继续学习", "老师"};
        for (int i = 0; i < 4; i++) {
            final int index = i;
            LinearLayout box = new LinearLayout(host);
            modules[i] = box;
            if (i == 0) {
                box.setOnClickListener(v -> openPanel(0));
                box.setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
            }
            box.setOrientation(LinearLayout.VERTICAL);
            headings[i] = new ShapedTitle(names[i]);
            button(headings[i], names[i], () -> openPanel(index));
            box.addView(headings[i], new LinearLayout.LayoutParams(-1, d(52)));
            descriptions[i] = caption(box);
            if (i == 1) taskTitle = caption(box);
            TextView go =
                    action(
                            "",
                            () -> {
                                if (index == 2) openWorkspace.accept("resume-action");
                                else if (index == 3 && "聊聊你的学习".equals(home.teacherSummary))
                                    openWorkspace.accept("coach");
                                else openPanel(index);
                            });
            links[i] = go;
            go.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
            go.setPadding(d(8), 0, 0, 0);
            box.addView(go, new LinearLayout.LayoutParams(-1, d(30)));
            addView(box);
        }
        addNavigation();
        if (home != null) bindLabels();
        invalidate();
    }

    private void bindLabels() {
        headings[3].value = home.teacher;
        headings[3].setContentDescription(home.teacher);
        String[] values = {
            "本周学习 " + home.week.days + " 天",
            home.todaySummary,
            home.resumeSummary,
            home.teacherSummary
        };
        String[] ctas = {
            "查看记录",
            "看安排",
            "从一个问题开始".equals(home.resumeSummary) ? "开始学习" : "继续学习",
            "聊聊你的学习".equals(home.teacherSummary) ? "找老师聊聊" : "查看建议"
        };
        for (int i = 0; i < 4; i++) {
            descriptions[i].setText(values[i]);
            descriptions[i].setVisibility(TextUtils.isEmpty(values[i]) ? GONE : VISIBLE);
            links[i].setText(ctas[i] + "  →");
        }
        taskTitle.setText(home.todayTitle);
        taskTitle.setVisibility(TextUtils.isEmpty(home.todayTitle) ? GONE : VISIBLE);
    }

    void bind(HomeReadModel data, Bitmap figure) {
        home = data;
        standing = figure;
        bindLabels();
    }

    void setResting(Bitmap figure) {
        resting = figure;
        if (records) invalidate();
    }

    private void openPanel(int i) {
        if (i != 0) {
            openWorkspace.accept(PANELS[i]);
            return;
        }
        Log.i("NautilusHome", "records tap " + SystemClock.elapsedRealtime());
        removeCallbacks(startWhenIdle);
        boolean reuseWeek = weekPrepared;
        weekPrepared = false;
        records = true;
        kind = "week";
        stats = home.week;
        anchor = today();
        end = null;
        selectedBin = -1;
        if (reuseWeek) {
            removePageContent();
            attachRecords();
        } else showRecords();
    }

    private LocalDate today() {
        return LocalDate.now(java.time.ZoneId.of(home.timezone));
    }

    void refresh(HomeReadModel data) {
        home = data;
        weekPrepared = false;
        if (!records) {
            showHome();
            return;
        }
        if (kind.equals("week") && anchor.equals(today())) {
            stats = data.week;
            selectedBin = -1;
            showRecords();
        } else query(kind, anchor, end);
    }

    boolean back() {
        if (!records) return false;
        showHome();
        return true;
    }

    void dispose() {
        alive = false;
        generation++;
    }

    private void removePageContent() {
        for (int i = getChildCount() - 1; i >= 0; i--) if (getChildAt(i) != bar) removeViewAt(i);
    }

    private void addNavigation() {
        if (bar != null) {
            bar.bringToFront();
            return;
        }
        String[] labels = {"首页", "计划", "学习室", "学习库", "我的"};
        String[] routes = {"home", "plans", "room", "library", "my"};
        bar = new LinearLayout(host);
        bar.setPadding(d(4), d(3), d(4), d(3));
        bar.setBackground(surface(-1, LINE, 8));
        for (int i = 0; i < labels.length; i++) {
            final String route = routes[i];
            LinearLayout item = new LinearLayout(host);
            item.setOrientation(LinearLayout.VERTICAL);
            item.setGravity(Gravity.CENTER);
            if (i == 0) item.setBackground(surface(0xfff3f3f3, 0, 6));
            item.addView(new NavIcon(i), new LinearLayout.LayoutParams(d(22), d(22)));
            TextView label = text(labels[i], 11, i == 0 ? RED : INK);
            label.setGravity(Gravity.CENTER);
            item.addView(label);
            button(
                    item,
                    labels[i],
                    () -> {
                        if (route.equals("home")) showHome();
                        else openWorkspace.accept(route);
                    });
            bar.addView(item, new LinearLayout.LayoutParams(0, -1, 1));
        }
        addView(bar);
    }

    @Override
    protected void onMeasure(int ws, int hs) {
        int w = MeasureSpec.getSize(ws), h = MeasureSpec.getSize(hs);
        setMeasuredDimension(w, h);
        int scene = Math.min(w, d(600));
        if (!records) {
            for (int i = 0; i < 4; i++) {
                int space = i == 3 ? h - d(80) : h;
                int boxWidth = Math.round(scene * .56f);
                modules[i].measure(
                        MeasureSpec.makeMeasureSpec(boxWidth, MeasureSpec.EXACTLY),
                        MeasureSpec.makeMeasureSpec(h, MeasureSpec.AT_MOST));
                moduleY[i] =
                        Math.max(
                                0,
                                Math.min(
                                        Math.round(h * TOPS[i] / 915f),
                                        space - modules[i].getMeasuredHeight()));
            }
        } else
            scroll.measure(
                    MeasureSpec.makeMeasureSpec(scene, MeasureSpec.EXACTLY),
                    MeasureSpec.makeMeasureSpec(Math.max(0, h - d(76)), MeasureSpec.EXACTLY));
        bar.measure(
                MeasureSpec.makeMeasureSpec(Math.min(w - d(22), d(700)), MeasureSpec.EXACTLY),
                MeasureSpec.makeMeasureSpec(d(60), MeasureSpec.EXACTLY));
    }

    @Override
    protected void onLayout(boolean change, int l, int t, int r, int b) {
        int w = r - l, h = b - t, scene = Math.min(w, d(600)), x = (w - scene) / 2;
        if (!records) {
            for (int i = 0; i < 4; i++) {
                View box = modules[i];
                int left = x + Math.round(scene * 42f / 412);
                box.layout(
                        left,
                        moduleY[i],
                        left + box.getMeasuredWidth(),
                        moduleY[i] + box.getMeasuredHeight());
            }
        } else scroll.layout(x, 0, x + scene, scroll.getMeasuredHeight());
        int left = (w - bar.getMeasuredWidth()) / 2, bottom = h - d(8);
        bar.layout(left, bottom - bar.getMeasuredHeight(), left + bar.getMeasuredWidth(), bottom);
    }

    @Override
    protected void onDraw(Canvas c) {
        super.onDraw(c);
        int width = Math.min(getWidth(), d(600));
        float s = width / 412f;
        if (s <= 0) return;
        c.save();
        c.translate((getWidth() - width) / 2f, 0);
        c.scale(s, s);
        float h = getHeight() / s, ky = h / 915f;
        if (!records) {
            float[][] rails = {
                {493.23f, 317.83f, 323.7f, -1.26f, .98f, 9},
                {486, 266, 439, -.93f, 1.02f, 2.8f},
                {546.72f, 215.79f, 536.54f, -.72f, 1.13f, 4.4f},
                {507.18f, 332.87f, 479.98f, .18f, 1.78f, 7}
            };
            for (float[] v : rails) {
                paint.setStyle(Paint.Style.STROKE);
                paint.setColor(0xffe9e9e9);
                paint.setStrokeWidth(v[5]);
                c.drawArc(
                        v[0] - v[2],
                        v[1] * ky - v[2],
                        v[0] + v[2],
                        v[1] * ky + v[2],
                        180 - (float) Math.toDegrees(v[3]),
                        -(float) Math.toDegrees(v[4] - v[3]),
                        false,
                        paint);
            }
            image(c, standing, 103, 80 * ky, 334);
            int[][] leads = {
                {230, 28, 220, 28},
                {28, -4, 28, 32, 35, 32},
                {28, -8, 28, 32, 35, 32},
                {174, -17, 174, 29, 160, 29}
            };
            int[] offsets = {-8, -22, -28, -33};
            for (int i = 0; i < 4; i++) {
                float y = moduleY[i] / s, py = y + offsets[i] * ky;
                float[] v = rails[i];
                float px =
                        v[0]
                                - (float)
                                        Math.sqrt(
                                                Math.max(
                                                        0,
                                                        v[2] * v[2] - Math.pow(py - v[1] * ky, 2)));
                pins[i].set((getWidth() - width) / 2f + px * s, py * s);
                paint.setStyle(Paint.Style.STROKE);
                paint.setStrokeWidth(1.2f);
                paint.setColor(RED);
                Path p = new Path();
                p.moveTo(px, py);
                for (int j = 0; j < leads[i].length; j += 2)
                    p.lineTo(leads[i][j], y + leads[i][j + 1] * ky);
                c.drawPath(p, paint);
                paint.setStyle(Paint.Style.FILL);
                paint.setColor(-1);
                c.drawCircle(px, py, 9, paint);
                paint.setStyle(Paint.Style.STROKE);
                paint.setColor(RED);
                c.drawCircle(px, py, 9, paint);
                paint.setStyle(Paint.Style.FILL);
                c.drawCircle(px, py, 4.7f, paint);
            }
        } else image(c, resting, 38, Math.max(358 * ky, detail.getMeasuredHeight() / s - 15), 300);
        c.restore();
    }

    @Override
    public boolean onTouchEvent(MotionEvent event) {
        if (records) return super.onTouchEvent(event);
        float x = event.getX(), y = event.getY(), edge = d(22);
        int hit = -1;
        for (int i = 0; i < pins.length; i++)
            if (Math.abs(x - pins[i].x) <= edge && Math.abs(y - pins[i].y) <= edge) {
                hit = i;
                break;
            }
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                pressedPin = hit;
                return hit >= 0;
            case MotionEvent.ACTION_UP:
                if (pressedPin < 0) return false;
                if (hit == pressedPin) {
                    performClick();
                    openPanel(hit);
                }
                pressedPin = -1;
                return true;
            case MotionEvent.ACTION_CANCEL:
                pressedPin = -1;
                return true;
            default:
                return pressedPin >= 0;
        }
    }

    @Override
    public boolean performClick() {
        super.performClick();
        return true;
    }

    private void image(Canvas c, Bitmap b, float x, float y, float width) {
        if (b == null) return;
        paint.setColor(-1);
        paint.setStyle(Paint.Style.FILL);
        c.drawBitmap(
                b,
                null,
                new RectF(x, y, x + width, y + width * b.getHeight() / b.getWidth()),
                paint);
    }

    private void observeDraw() {
        if (!isHardwareAccelerated() || home == null || (records && resting == null)) return;
        String stage = records ? "records" : "home";
        if (stage.equals(lastDrawn)) return;
        lastDrawn = stage;
        if (Build.VERSION.SDK_INT >= 29)
            getViewTreeObserver().registerFrameCommitCallback(() -> presented(stage));
        else post(() -> presented(stage));
    }

    @Override
    protected void dispatchDraw(Canvas canvas) {
        super.dispatchDraw(canvas);
        if (canvas.isHardwareAccelerated() || home == null || (records && resting == null)) return;
        final String stage = records ? "records" : "home";
        if (stage.equals(lastDrawn)) return;
        lastDrawn = stage;
        // After this traversal the software renderer has posted the buffer to the window surface.
        post(() -> presented(stage));
    }

    private void presented(String stage) {
        if (!alive) return;
        Log.i("NautilusHome", stage + " committed " + SystemClock.elapsedRealtime());
        if (!firstFrameSent) {
            firstFrameSent = true;
            host.reportFullyDrawn();
            if (!records) post(this::prepareWeek);
        }
        if (!hostStarted) {
            removeCallbacks(startWhenIdle);
            if (records) post(startWhenIdle);
            else postDelayed(startWhenIdle, ViewConfiguration.getDoubleTapTimeout());
        }
    }

    // Prepare the one already-read page while the launcher's window gains input focus.
    // Its data is invalidated on foreground revalidation. Other periods remain on demand.
    private void prepareWeek() {
        if (!alive || records || weekPrepared || home == null) return;
        kind = "week";
        stats = home.week;
        anchor = today();
        end = null;
        selectedBin = -1;
        buildRecords();
        int width = Math.min(getWidth(), d(600)), height = Math.max(0, getHeight() - d(76));
        scroll.measure(
                MeasureSpec.makeMeasureSpec(width, MeasureSpec.EXACTLY),
                MeasureSpec.makeMeasureSpec(height, MeasureSpec.EXACTLY));
        scroll.layout(0, 0, width, height);
        weekPrepared = true;
    }

    private class ShapedTitle extends View {
        String value;

        ShapedTitle(String value) {
            super(host);
            this.value = value == null ? "老师" : value;
        }

        @Override
        protected void onDraw(Canvas c) {
            float scale = Math.min(getHeight() / 60f, getWidth() / 174f);
            c.save();
            c.scale(scale, scale);
            String label =
                    value.codePointCount(0, value.length()) > 5
                            ? value.substring(0, value.offsetByCodePoints(0, 4)) + "…"
                            : value;
            float width = Math.max(108, 108 + (label.codePointCount(0, label.length()) - 2) * 33),
                    tail = width - 174;
            Path p = new Path();
            p.moveTo(0, 50);
            p.lineTo(17, 7);
            p.lineTo(width, 0);
            p.lineTo(157 + tail, 48);
            p.lineTo(8, 59);
            p.close();
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(-1);
            c.drawPath(p, paint);
            paint.setColor(RED);
            p.reset();
            p.moveTo(0, 42);
            p.lineTo(17, 7);
            p.lineTo(158 + tail, 0);
            p.lineTo(165 + tail, 6);
            p.lineTo(20, 14);
            p.close();
            c.drawPath(p, paint);
            paint.setColor(INK);
            p.reset();
            p.moveTo(0, 49);
            p.lineTo(11, 45);
            p.lineTo(10, 52);
            p.lineTo(154 + tail, 41);
            p.lineTo(167 + tail, 21);
            p.lineTo(158 + tail, 48);
            p.lineTo(8, 59);
            p.close();
            c.drawPath(p, paint);
            paint.setTypeface(Typeface.DEFAULT_BOLD);
            paint.setTextSize(29);
            paint.setTextSkewX(-.15f);
            c.drawText(label, 14, 39, paint);
            paint.setTextSkewX(0);
            c.restore();
        }
    }

    private class NavIcon extends View {
        final int index;

        NavIcon(int index) {
            super(host);
            this.index = index;
        }

        @Override
        protected void onDraw(Canvas c) {
            c.save();
            c.scale(getWidth() / 24f, getHeight() / 24f);
            paint.setColor(index == 0 ? RED : BLUE);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(1.6f);
            paint.setStrokeJoin(Paint.Join.ROUND);
            Path p = new Path();
            switch (index) {
                case 0:
                    p.moveTo(3, 10);
                    p.lineTo(12, 3);
                    p.lineTo(21, 10);
                    p.lineTo(21, 21);
                    p.lineTo(3, 21);
                    p.close();
                    c.drawPath(p, paint);
                    c.drawRect(9, 13, 15, 21, paint);
                    break;
                case 1:
                    c.drawRoundRect(3, 5, 21, 21, 2, 2, paint);
                    c.drawLine(3, 10, 21, 10, paint);
                    c.drawLine(8, 2, 8, 7, paint);
                    c.drawLine(16, 2, 16, 7, paint);
                    break;
                case 2:
                    p.moveTo(12, 6);
                    p.quadTo(7, 3, 2, 5);
                    p.lineTo(2, 20);
                    p.quadTo(7, 18, 12, 21);
                    p.quadTo(16, 18, 22, 20);
                    p.lineTo(22, 5);
                    p.quadTo(16, 3, 12, 6);
                    p.lineTo(12, 21);
                    c.drawPath(p, paint);
                    break;
                case 3:
                    for (int x = 4; x < 16; x += 5) c.drawLine(x, 4, x, 21, paint);
                    c.drawLine(17, 5, 21, 21, paint);
                    break;
                default:
                    c.drawCircle(12, 7, 4, paint);
                    c.drawArc(4, 13, 20, 25, 180, 180, false, paint);
            }
            paint.setStyle(Paint.Style.FILL);
            c.restore();
        }
    }

    private void showRecords() {
        removePageContent();
        buildRecords();
        attachRecords();
    }

    private void attachRecords() {
        lastDrawn = null;
        addView(scroll, fill);
        addNavigation();
        invalidate();
    }

    private void buildRecords() {
        scroll = new ScrollView(host);
        scroll.setFillViewport(false);
        scroll.setVerticalScrollBarEnabled(false);
        detail = new LinearLayout(host);
        detail.setOrientation(LinearLayout.VERTICAL);
        int pad =
                Math.round(
                        Math.min(getResources().getDisplayMetrics().widthPixels, d(600)) * .0777f);
        detail.setPadding(pad, d(18), pad, d(15));
        scroll.addView(detail);
        LinearLayout header = new LinearLayout(host);
        header.setGravity(Gravity.CENTER_VERTICAL);
        ShapedTitle title = new ShapedTitle("学习记录");
        title.setContentDescription("学习记录");
        header.addView(title, new LinearLayout.LayoutParams(0, d(63), 1));
        TextView back = action("×", this::showHome);
        back.setTextSize(27);
        back.setContentDescription("返回首页");
        header.addView(back, d(44), d(44));
        detail.addView(header);
        LinearLayout periods = new LinearLayout(host);
        String[] names = {"日", "周", "月", "年"}, keys = {"day", "week", "month", "year"};
        for (int i = 0; i < 4; i++) {
            String k = keys[i];
            TextView v = action(names[i], () -> query(k, anchor, null));
            v.setBackground(surface(k.equals(kind) ? INK : -1, LINE, 6));
            if (k.equals(kind)) v.setTextColor(-1);
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(d(44), d(36));
            lp.setMargins(0, d(5), d(5), 0);
            periods.addView(v, lp);
        }
        detail.addView(periods);
        TextView calendar =
                action(
                        stats.first + "  —  " + LocalDate.parse(stats.last).minusDays(1) + "  ⌄",
                        () -> calendar());
        calendar.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        calendar.setContentDescription("选择统计日期");
        detail.addView(calendar, -1, d(39));
        FrameLayout chart = new FrameLayout(host);
        RecordDial dial = new RecordDial();
        chart.addView(dial, new FrameLayout.LayoutParams(-1, d(173), Gravity.TOP));
        LinearLayout totals = new LinearLayout(host);
        totals.setGravity(Gravity.CENTER);
        totals.setOrientation(LinearLayout.VERTICAL);
        chart.addView(totals, new FrameLayout.LayoutParams(-1, d(57), Gravity.BOTTOM));
        detail.addView(chart, -1, d(185));
        TextView days = text(stats.days + " 天", 27, INK);
        days.setTypeface(Typeface.DEFAULT_BOLD);
        days.setGravity(Gravity.CENTER);
        totals.addView(days);
        String total =
                "累计学习 "
                        + (long) stats.seconds / 60
                        + " 分钟"
                        + ((long) stats.seconds % 60 == 0 ? "" : " · " + (long) stats.seconds % 60 + " 秒");
        TextView time = text(total, 15, INK);
        time.setGravity(Gravity.CENTER);
        totals.addView(time);
        android.widget.ProgressBar coverage =
                new android.widget.ProgressBar(
                        host, null, android.R.attr.progressBarStyleHorizontal);
        double ratio =
                kind.equals("day")
                        ? (double) stats.seconds / Math.max(1, stats.spanSeconds)
                        : (double) stats.days
                                / Math.max(
                                        1,
                                        ChronoUnit.DAYS.between(
                                                LocalDate.parse(stats.first),
                                                LocalDate.parse(stats.last)));
        coverage.setMax(100);
        coverage.setProgress(Math.min(100, (int) Math.round(100 * ratio)));
        coverage.setProgressTintList(android.content.res.ColorStateList.valueOf(RED));
        detail.addView(coverage, -1, d(14));
        if (stats.days == 0) summary(detail, "这段时间还没有已结束的计时。", false);
        if (selectedBin >= 0 && selectedBin < stats.bins.length) {
            summary(
                    detail,
                    binLabel(selectedBin) + " · " + duration((long) stats.bins[selectedBin]),
                    false);
            for (String segment : stats.segments.get(selectedBin)) summary(detail, segment, false);
            if (stats.segments.get(selectedBin).isEmpty()) summary(detail, "没有已结束的计时。", false);
            if (kind.equals("month") || kind.equals("range") || kind.equals("year")) {
                boolean year = kind.equals("year");
                int index = selectedBin;
                detail.addView(
                        action(
                                year ? "查看本月" : "查看当天",
                                () ->
                                        query(
                                                year ? "month" : "day",
                                                year
                                                        ? LocalDate.parse(stats.first)
                                                                .plusMonths(index)
                                                        : LocalDate.parse(stats.first)
                                                                .plusDays(index),
                                                null)));
            }
        }
    }

    private static String duration(long s) {
        return String.format(Locale.ROOT, "%02d:%02d:%02d", s / 3600, s / 60 % 60, s % 60);
    }

    private String binLabel(int i) {
        if (kind.equals("day")) return i + ":00 – " + (i + 1) + ":00";
        if (kind.equals("week"))
            return LocalDate.parse(stats.first).plusDays(i / 6)
                    + " "
                    + (i % 6 * 4)
                    + ":00 – "
                    + (i % 6 * 4 + 4)
                    + ":00";
        if (kind.equals("year"))
            return LocalDate.parse(stats.first).plusMonths(i).toString().substring(0, 7);
        return LocalDate.parse(stats.first).plusDays(i).toString();
    }

    private void calendar() {
        if (detail.findViewWithTag("dates") != null) {
            detail.removeView(detail.findViewWithTag("dates"));
            return;
        }
        LinearLayout dates = new LinearLayout(host);
        dates.setTag("dates");
        dates.setOrientation(LinearLayout.VERTICAL);
        CalendarView picker = new CalendarView(host);
        LocalDate[] start = {null};
        TextView prompt = text("选择开始日期", 14, BLUE);
        dates.addView(prompt);
        picker.setDate(
                anchor.atStartOfDay(java.time.ZoneId.systemDefault()).toInstant().toEpochMilli(),
                false,
                false);
        picker.setOnDateChangeListener(
                (view, y, m, d) -> {
                    LocalDate choice = LocalDate.of(y, m + 1, d);
                    if (start[0] == null || choice.isBefore(start[0])) {
                        start[0] = choice;
                        prompt.setText("选择结束日期");
                    } else query("range", start[0], choice);
                });
        dates.addView(picker);
        dates.addView(
                action("仅看选中日", () -> query("day", start[0] == null ? anchor : start[0], null)));
        detail.addView(dates, 3);
        scroll.post(() -> scroll.smoothScrollTo(0, dates.getTop()));
    }

    private void query(String period, LocalDate date, LocalDate last) {
        int serial = ++generation;
        String zone = home.timezone;
        reader.execute(
                () -> {
                    HomeReadModel.Statistics next = null;
                    try {
                        next = HomeReadModel.statistics(host, period, date, last, zone);
                    } catch (Exception ignored) {
                    }
                    final HomeReadModel.Statistics value = next;
                    host.runOnUiThread(
                            () -> {
                                if (!alive || generation != serial || !records) return;
                                if (value == null) {
                                    openWorkspace.accept("records-panel");
                                    return;
                                }
                                stats = value;
                                kind = period;
                                anchor = date;
                                end = last;
                                selectedBin = -1;
                                showRecords();
                            });
                });
    }

    private class RecordDial extends View {
        private final int[] colours = new int[stats.bins.length];
        private final double scaleMicros;

        RecordDial() {
            super(host);
            boolean weekly = kind.equals("week"),
                    daily = kind.equals("day"),
                    yearly = kind.equals("year");
            long[] amounts = new long[weekly ? 7 : colours.length];
            long maxSlot = 0;
            for (int i = 0; i < colours.length; i++) {
                amounts[weekly ? i / 6 : i] += stats.binMicros[i];
                maxSlot = Math.max(maxSlot, stats.binMicros[i]);
            }
            long low = Long.MAX_VALUE, high = 0;
            for (long amount : amounts)
                if (amount > 0) {
                    low = Math.min(low, amount);
                    high = Math.max(high, amount);
                }
            LocalDate now = today(), first = LocalDate.parse(stats.first);
            int current = (int) ChronoUnit.DAYS.between(first, now);
            scaleMicros =
                    Math.max(1, Math.max(maxSlot, daily ? 3600000000L : weekly ? 14400000000L : 0));
            for (int i = 0; i < colours.length; i++) {
                int pos = weekly ? i / 6 : i;
                boolean hot =
                        yearly
                                ? (now.getYear() == first.getYear() && i == now.getMonthValue() - 1)
                                : !daily && pos == current;
                double intensity =
                        high <= low ? .3 : .3 + .7 * (amounts[pos] - low) / (double) (high - low);
                colours[i] =
                        Color.argb(
                                (int) Math.round(255 * Math.max(.3, intensity)),
                                hot ? 209 : 48,
                                hot ? 54 : 99,
                                hot ? 32 : 124);
            }
            setFocusable(true);
            setContentDescription("学习时长图，" + stats.bins.length + " 个时段");
        }

        @Override
        protected void onDraw(Canvas c) {
            float scale = Math.min(getWidth() / 360f, getHeight() / 182f);
            c.save();
            c.translate((getWidth() - 360 * scale) / 2f, 0);
            c.scale(scale, scale);
            int count = stats.bins.length;
            float step = 180f / count;
            for (int i = 0; i < count; i++) {
                float angle = 180 + i * step;
                paint.setColor(i == selectedBin ? 0xffbbcbd7 : 0xffe7eaeb);
                wedge(c, angle, step, 146);
                if (stats.binMicros[i] > 0) {
                    paint.setColor(colours[i]);
                    wedge(
                            c,
                            angle,
                            step,
                            92 + (float) Math.max(2, 54 * stats.binMicros[i] / scaleMicros));
                }
            }
            paint.setColor(INK);
            paint.setTypeface(Typeface.DEFAULT);
            paint.setTextSize(12);
            paint.setTextAlign(Paint.Align.CENTER);
            int labels = kind.equals("week") ? 7 : kind.equals("year") ? 12 : Math.min(count, 7);
            for (int i = 0; i < labels; i++) {
                double a = Math.PI + Math.PI * (i + .5) / labels;
                String label =
                        kind.equals("week")
                                ? "一二三四五六日".substring(i, i + 1)
                                : kind.equals("year")
                                        ? String.valueOf(i + 1)
                                        : String.valueOf(
                                                i * (count - 1) / Math.max(1, labels - 1)
                                                        + (kind.equals("day") ? 0 : 1));
                c.drawText(
                        label,
                        180 + (float) Math.cos(a) * 163,
                        174 + (float) Math.sin(a) * 163,
                        paint);
            }
            paint.setTextAlign(Paint.Align.LEFT);
            c.restore();
        }

        void wedge(Canvas c, float a, float step, float outer) {
            double middle = Math.toRadians(a + step / 2),
                    half = Math.min(Math.toRadians(step) * .32, .09);
            double left = middle - half, right = middle + half;
            Path p = new Path();
            p.moveTo(180 + 92 * (float) Math.cos(left), 174 + 92 * (float) Math.sin(left));
            p.lineTo(180 + outer * (float) Math.cos(left), 174 + outer * (float) Math.sin(left));
            p.lineTo(180 + outer * (float) Math.cos(right), 174 + outer * (float) Math.sin(right));
            p.lineTo(180 + 92 * (float) Math.cos(right), 174 + 92 * (float) Math.sin(right));
            p.close();
            paint.setStyle(Paint.Style.FILL);
            c.drawPath(p, paint);
        }

        @Override
        public boolean onTouchEvent(android.view.MotionEvent e) {
            if (e.getAction() == android.view.MotionEvent.ACTION_UP) {
                float scale = Math.min(getWidth() / 360f, getHeight() / 182f),
                        x = (e.getX() - (getWidth() - 360 * scale) / 2) / scale - 180,
                        y = e.getY() / scale - 174;
                if (y < 0 && Math.hypot(x, y) >= 78 && Math.hypot(x, y) <= 172) {
                    selectedBin =
                            Math.min(
                                    stats.bins.length - 1,
                                    (int)
                                            ((Math.atan2(y, x) + Math.PI)
                                                    / Math.PI
                                                    * stats.bins.length));
                    performClick();
                    showRecords();
                }
            }
            return true;
        }

        @Override
        public boolean performClick() {
            super.performClick();
            return true;
        }

        @Override
        public boolean onKeyDown(int code, android.view.KeyEvent e) {
            int offset =
                    code == android.view.KeyEvent.KEYCODE_DPAD_RIGHT
                            ? 1
                            : code == android.view.KeyEvent.KEYCODE_DPAD_LEFT ? -1 : 0;
            if (offset != 0) {
                selectedBin = (selectedBin + offset + stats.bins.length) % stats.bins.length;
                showRecords();
                return true;
            }
            return super.onKeyDown(code, e);
        }
    }
}
