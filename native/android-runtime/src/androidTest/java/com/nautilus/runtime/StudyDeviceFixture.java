package com.nautilus.runtime;

import android.app.Activity;
import android.os.Bundle;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** A separate public test application exposes one harmless control to verify the confirmed target. */
public final class StudyDeviceFixture extends Activity {
    @Override public void onCreate(Bundle saved) {
        setTheme(android.R.style.Theme_Material_Light_NoActionBar);
        super.onCreate(saved);
        Button action = new Button(this);
        action.setText("打开练习");
        action.setOnClickListener(v -> action.setText("练习已打开"));
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setFocusableInTouchMode(true);
        content.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        content.addView(action);
        EditText answer = new EditText(this);
        answer.setContentDescription("习题答案"); content.addView(answer);
        TextView state = new TextView(this); state.setText("未滚动"); content.addView(state);
        ScrollView questions = new ScrollView(this); questions.setContentDescription("题目列表");
        TextView items = new TextView(this);
        StringBuilder rows = new StringBuilder();
        for (int i = 1; i <= 100; i++) rows.append("题目 ").append(i).append("\n");
        items.setText(rows.toString()); questions.addView(items);
        questions.setOnScrollChangeListener((v, x, y, oldX, oldY) -> { if (y > 0) state.setText("已滚动"); });
        content.addView(questions); setContentView(content);
    }
}
