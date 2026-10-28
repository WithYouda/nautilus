package com.nautilus.pythonprobe;

import android.content.Context;
import android.content.UriPermission;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.ParcelFileDescriptor;
import android.os.storage.StorageManager;
import android.os.storage.StorageVolume;
import android.provider.DocumentsContract;
import java.io.File;
import java.io.IOException;

/** Read-only SAF bridge for a user-selected local shared-storage vault. No cloud providers. */
public final class SafVaultAccess {
    private static final String AUTHORITY = "com.android.externalstorage.documents";
    private final Context context;
    public SafVaultAccess(Context context) { this.context = context.getApplicationContext(); }

    private Uri tree(String value) {
        Uri uri = Uri.parse(value);
        if (!"content".equals(uri.getScheme()) || !AUTHORITY.equals(uri.getAuthority())
                || !DocumentsContract.isTreeUri(uri) || uri.getQuery() != null || uri.getFragment() != null)
            throw new IllegalArgumentException("local_tree_required");
        String id = DocumentsContract.getTreeDocumentId(uri);
        int split = id.indexOf(':');
        if (split < 1 || !uri.equals(DocumentsContract.buildTreeDocumentUri(AUTHORITY, id)))
            throw new IllegalArgumentException("local_tree_required");
        relative(id.substring(split + 1));
        return uri;
    }

    private static void relative(String value) {
        if (value.isEmpty()) return;
        for (String part : value.split("/", -1))
            if (part.isEmpty() || part.equals(".") || part.equals("..") || part.indexOf('\0') >= 0)
                throw new IllegalArgumentException("invalid_relative_path");
    }

    public boolean permitted(String value) {
        Uri uri = tree(value);
        for (UriPermission permission : context.getContentResolver().getPersistedUriPermissions())
            if (uri.equals(permission.getUri()) && permission.isReadPermission()) return true;
        return false;
    }

    /** Expected visible path is used only to check returned FDs, never to bypass SAF access. */
    public String expectedPath(String value) throws IOException {
        Uri uri = tree(value);
        String id = DocumentsContract.getTreeDocumentId(uri);
        int split = id.indexOf(':');
        String volumeId = id.substring(0, split);
        File directory = null;
        if (Build.VERSION.SDK_INT >= 30) {
            for (StorageVolume volume : context.getSystemService(StorageManager.class).getStorageVolumes())
                if ((volume.isPrimary() && volumeId.equals("primary"))
                        || (volume.getUuid() != null && volumeId.equalsIgnoreCase(volume.getUuid()))) {
                    directory = volume.getDirectory(); break;
                }
        } else if (volumeId.equals("primary")) directory = Environment.getExternalStorageDirectory();
        if (directory == null) throw new IOException("local_volume_unavailable");
        String path = id.substring(split + 1);
        return path.isEmpty() ? directory.getAbsolutePath() : new File(directory, path).getAbsolutePath();
    }

    /** Ownership transfers to Python; it closes the detached descriptor on every path. */
    public int open(String value, String path) throws IOException {
        Uri uri = tree(value);
        relative(path);
        if (!permitted(value)) throw new SecurityException("tree_permission_missing");
        String rootId = DocumentsContract.getTreeDocumentId(uri);
        String id = path.isEmpty() ? rootId : rootId + (rootId.endsWith(":") ? "" : "/") + path;
        Uri root = DocumentsContract.buildDocumentUriUsingTree(uri, rootId);
        Uri document = DocumentsContract.buildDocumentUriUsingTree(uri, id);
        if (!path.isEmpty() && !DocumentsContract.isChildDocument(context.getContentResolver(), root, document))
            throw new SecurityException("outside_tree");
        try (ParcelFileDescriptor descriptor = context.getContentResolver().openFileDescriptor(document, "r")) {
            if (descriptor == null) throw new IOException("document_unavailable");
            return descriptor.detachFd();
        }
    }
}
