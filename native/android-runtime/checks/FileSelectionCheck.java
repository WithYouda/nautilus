package com.nautilus.pythonprobe;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import java.util.Arrays;

/** Run on Android with app_process; uses framework Intent/ClipData/MIME objects. */
public final class FileSelectionCheck {
    private static void check(boolean value, String message) {
        if (!value) throw new AssertionError(message);
    }
    public static void main(String[] args) {
        Uri one = Uri.parse("content://synthetic.documents/one"), two = Uri.parse("content://synthetic.documents/two");
        ClipData clip = new ClipData("synthetic", new String[]{"text/plain"}, new ClipData.Item(one));
        Intent result = new Intent(); result.setClipData(clip);
        check(Arrays.equals(FileSelection.result(Activity.RESULT_OK, result), new Uri[]{one}), "ClipData-only single selection");
        clip.addItem(new ClipData.Item(two)); clip.addItem(new ClipData.Item(one));
        result.setData(one);
        check(Arrays.equals(FileSelection.result(Activity.RESULT_OK, result), new Uri[]{one, two}), "complete ordered selection without duplicates");
        check(Arrays.equals(FileSelection.result(Activity.RESULT_OK, new Intent().setData(two)), new Uri[]{two}), "legacy single data URI");
        check(FileSelection.result(Activity.RESULT_CANCELED, result) == null, "cancellation must not upload");
        check(FileSelection.result(Activity.RESULT_OK, null) == null, "missing result");
        check(FileSelection.result(Activity.RESULT_OK, new Intent()) == null, "empty result");
        check(FileSelection.result(Activity.RESULT_OK, new Intent().setData(Uri.parse("file:///data/private.txt"))) == null, "host file URI rejected");
        Intent text = new Intent(); text.setClipData(ClipData.newPlainText("text", "not a document"));
        check(FileSelection.result(Activity.RESULT_OK, text) == null, "non-URI selection rejected");
        Intent images = FileSelection.intent(new String[]{".png,.jpg,.jpeg,.webp"}, true);
        check("image/*".equals(images.getType()), "image-only primary filter");
        check(Arrays.equals(images.getStringArrayExtra(Intent.EXTRA_MIME_TYPES), new String[]{"image/png", "image/jpeg", "image/webp"}), "extension conversion and deduplication");
        check(images.getBooleanExtra(Intent.EXTRA_ALLOW_MULTIPLE, false), "multiple selection allowed");
        check((images.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION) != 0, "read grant requested");
        check(Intent.ACTION_OPEN_DOCUMENT.equals(images.getAction()) && images.hasCategory(Intent.CATEGORY_OPENABLE), "document contract retained");
        check("application/pdf".equals(FileSelection.intent(new String[]{"application/pdf"}, false).getType()), "MIME input retained");
        Intent source = FileSelection.intent(new String[]{".txt,.tsx"}, true);
        check("*/*".equals(source.getType()) && !source.hasExtra(Intent.EXTRA_MIME_TYPES), "unknown code extension remains selectable");
        System.out.println("PASS: single/ClipData/multiple/cancel/invalid results and MIME filters");
    }
}
