package com.nautilus.pythonprobe;

import android.app.Activity;
import android.content.ClipData;
import android.content.Intent;
import android.net.Uri;
import android.webkit.MimeTypeMap;
import java.util.LinkedHashSet;
import java.util.Locale;

/** OPEN_DOCUMENT returns either a single data URI or a ClipData selection. */
public final class FileSelection {
    private FileSelection() {}

    public static Uri[] result(int resultCode, Intent data) {
        if (resultCode != Activity.RESULT_OK || data == null) return null;
        LinkedHashSet<Uri> selected = new LinkedHashSet<>();
        ClipData clip = data.getClipData();
        if (clip != null) for (int i = 0; i < clip.getItemCount(); i++) {
            Uri uri = clip.getItemAt(i).getUri();
            if (!isDocument(uri)) return null;
            selected.add(uri);
        }
        if (selected.isEmpty() && data.getData() != null) {
            if (!isDocument(data.getData())) return null;
            selected.add(data.getData());
        }
        return selected.isEmpty() ? null : selected.toArray(new Uri[0]);
    }

    private static boolean isDocument(Uri uri) {
        // The system document picker grants content URIs, never host file paths.
        return uri != null && "content".equals(uri.getScheme())
            && uri.getAuthority() != null && !uri.getAuthority().isEmpty();
    }

    public static Intent intent(String[] acceptTypes, boolean multiple) {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT)
            .addCategory(Intent.CATEGORY_OPENABLE).setType("*/*")
            .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, multiple)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        LinkedHashSet<String> types = new LinkedHashSet<>();
        boolean unrestricted = false;
        if (acceptTypes != null) for (String accepted : acceptTypes) {
            if (accepted == null) continue;
            for (String value : accepted.split("[,;]")) {
                String type = value.trim().toLowerCase(Locale.ROOT);
                if (type.isEmpty()) continue;
                if (type.startsWith(".")) type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(type.substring(1));
                // Some supported source-code extensions have no platform MIME mapping.
                // Keep them selectable; the existing upload handler validates content.
                if (type == null || !type.contains("/") || "*/*".equals(type)) unrestricted = true;
                else types.add(type);
            }
        }
        if (!unrestricted && !types.isEmpty()) {
            String family = types.iterator().next().split("/", 2)[0];
            boolean sameFamily = true;
            for (String type : types) if (!type.startsWith(family + "/")) sameFamily = false;
            intent.setType(types.size() == 1 ? types.iterator().next() : sameFamily ? family + "/*" : "*/*");
            intent.putExtra(Intent.EXTRA_MIME_TYPES, types.toArray(new String[0]));
        }
        if (!unrestricted && !types.isEmpty() && types.stream().allMatch(t -> t.startsWith("image/"))) {
            if (android.os.Build.VERSION.SDK_INT >= 33) {
                Intent photos = new Intent(android.provider.MediaStore.ACTION_PICK_IMAGES).setType("image/*");
                if (multiple) photos.putExtra(android.provider.MediaStore.EXTRA_PICK_IMAGES_MAX,
                        android.provider.MediaStore.getPickImagesMaxLimit());
                return photos;
            }
            return new Intent(Intent.ACTION_GET_CONTENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("image/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE, multiple)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        }
        return intent;
    }
}
