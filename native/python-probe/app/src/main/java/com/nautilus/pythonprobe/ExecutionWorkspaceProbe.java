package com.nautilus.pythonprobe;

import android.content.Context;
import android.os.SystemClock;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import java.util.Arrays;
import org.json.JSONObject;

/** Exercises real proxy descriptors against a two-page synthetic arena. */
final class ExecutionWorkspaceProbe {
    private static native String checkLocks(int proxy);
    private interface Operation { void run() throws Exception; }
    private static boolean rejects(int code, Operation operation) throws Exception {
        try { operation.run(); return false; }
        catch (ErrnoException error) { if (error.errno != code) throw error; return true; }
    }
    private static void require(boolean value, String stage) {
        if (!value) throw new IllegalStateException(stage);
    }
    private static void waitUsed(ExecutionWorkspace workspace, long bytes) {
        long deadline = SystemClock.elapsedRealtime() + 2000;
        while (workspace.usedBytes() != bytes && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(10);
        require(workspace.usedBytes() == bytes, "released allocation");
    }
    static JSONObject locks(Context context) throws Exception {
        try (ExecutionWorkspace workspace = new ExecutionWorkspace(context, 8192);
             ExecutionWorkspace.Opened file = workspace.open("/work/file", OsConstants.O_CREAT|OsConstants.O_RDWR,0600)) {
            JSONObject result = new JSONObject(checkLocks(file.descriptor.getFd()));
            return result;
        }
    }
    static JSONObject reopen(Context context) throws Exception {
        try (ExecutionWorkspace workspace = new ExecutionWorkspace(context, 8192);
             ExecutionWorkspace.Opened file = workspace.open("/work/file", OsConstants.O_CREAT | OsConstants.O_RDWR, 0600)) {
            java.io.FileDescriptor reopened = null;
            JSONObject result = new JSONObject();
            try {
                reopened = Os.open("/proc/self/fd/" + file.descriptor.getFd(), OsConstants.O_RDONLY, 0);
                result.put("reopened", true);
            } catch (ErrnoException error) { result.put("reopened", false).put("errno", error.errno); }
            finally { if (reopened != null) Os.close(reopened); }
            return result;
        }
    }
    static JSONObject resources(Context context) throws Exception {
        if (!context.getPackageName().equals("com.nautilus.pythonprobe")) throw new SecurityException();
        ExecutionWorkspace workspace = new ExecutionWorkspace(context, 8192);
        try {
            int flags = OsConstants.O_CREAT | OsConstants.O_RDWR;
            for (int i = 0; i < 64; i++) workspace.open("/work/empty-" + i, flags, 0600).close();
            require(rejects(OsConstants.EMFILE, () -> workspace.open("/work/excess", flags, 0600)), "retained proxy limit");
            require(workspace.usedBytes() == 0, "empty files do not consume data pages");
        } finally { workspace.close(); }
        require(workspace.awaitClosed(2000), "FUSE callbacks and thread released");
        return new JSONObject().put("retained_proxy_limit", true).put("data_pages_unchanged", true).put("callbacks_released", true);
    }
    static JSONObject sparse(Context context) throws Exception {
        if (!context.getPackageName().equals("com.nautilus.pythonprobe")) throw new SecurityException();
        try (ExecutionWorkspace workspace = new ExecutionWorkspace(context, 8192)) {
            int flags = OsConstants.O_CREAT | OsConstants.O_RDWR;
            ExecutionWorkspace.Opened a = workspace.open("/work/sparse", flags, 0600);
            ExecutionWorkspace.Opened b = workspace.open("/work/other", flags, 0600);
            try {
                workspace.truncate("/work/sparse", 8192);
                require(workspace.usedBytes() == 8192 && workspace.allocatedBytes() == 0, "sparse reservation");
                require(rejects(OsConstants.ENOSPC, () -> workspace.truncate("/work/other", 1)), "sparse growth shares quota");
                byte[] byteValue = new byte[]{7};
                require(rejects(OsConstants.ENOSPC, () -> Os.pwrite(b.descriptor.getFileDescriptor(), byteValue, 0, 1, 0)), "sparse reservation blocks writes");
                workspace.truncate("/work/sparse", 4096);
                require(Os.pwrite(b.descriptor.getFileDescriptor(), byteValue, 0, 1, 4095) == 1, "released sparse space reusable");
                require(workspace.usedBytes() == 8192 && workspace.allocatedBytes() == 4096, "logical and page limits differ");
                workspace.unlink("/work/sparse", false);
                require(workspace.usedBytes() == 8192, "unlinked sparse reservation retained");
                a.close(); waitUsed(workspace, 4096);
                workspace.unlink("/work/other", false); b.close(); waitUsed(workspace, 0);
            } finally { a.close(); b.close(); }
        }
        return new JSONObject().put("sparse_reserves_quota", true).put("growth_rejected", true)
            .put("shrink_releases", true).put("unlinked_reservation_retained", true).put("last_close_releases", true);
    }
    static JSONObject run(Context context) throws Exception {
        if (!context.getPackageName().equals("com.nautilus.pythonprobe")) throw new SecurityException();
        JSONObject result = new JSONObject();
        try (ExecutionWorkspace workspace = new ExecutionWorkspace(context, 8192)) {
            workspace.mkdir("/work/nested", 0700);
            int create = OsConstants.O_CREAT | OsConstants.O_RDWR;
            ExecutionWorkspace.Opened a = workspace.open("/work/nested/a", create, 0600);
            ExecutionWorkspace.Opened b = workspace.open("/work/b", create, 0600);
            try {
                byte[] text = "abcdef".getBytes(java.nio.charset.StandardCharsets.UTF_8);
                require(Os.pwrite(a.descriptor.getFileDescriptor(), text, 0, text.length, 0) == text.length, "initial write");
                require(rejects(OsConstants.EEXIST, () -> workspace.open("/work/nested/a", create | OsConstants.O_EXCL, 0600)), "exclusive create");
                workspace.truncate("/work/nested/a", 3);
                require(Os.fstat(a.descriptor.getFileDescriptor()).st_size == 3, "truncated descriptor size");
                workspace.truncate("/work/nested/a", 4096);
                byte[] tail = new byte[]{1, 1, 1};
                int tailCount = Os.pread(a.descriptor.getFileDescriptor(), tail, 0, 3, 3);
                require(tailCount == 3 && Arrays.equals(tail, new byte[3]), "zeroed extension count=" + tailCount + " bytes=" + Arrays.toString(tail) + " kernel_size=" + Os.fstat(a.descriptor.getFileDescriptor()).st_size + " model_size=" + workspace.stat("/work/nested/a")[2]);
                byte[] page = new byte[4096]; Arrays.fill(page, (byte)7);
                require(Os.pwrite(b.descriptor.getFileDescriptor(), page, 0, page.length, 0) == page.length, "second file");
                require(workspace.usedBytes() == 8192, "shared quota accounting");
                require(rejects(OsConstants.ENOSPC, () -> Os.pwrite(a.descriptor.getFileDescriptor(), text, 0, 1, 4096)), "shared quota rejection");
                require(workspace.stat("/work/nested/a")[2] == 4096, "failed write preserves size");
                workspace.rename("/work/nested/a", "/work/nested/renamed");
                require(workspace.stat("/work/nested/renamed")[0] == a.inode, "rename preserves inode");
                require(Arrays.equals(workspace.list("/work/nested"), new String[]{"renamed"}), "directory listing");
                workspace.unlink("/work/nested/renamed", false);
                byte[] kept = new byte[3];
                require(Os.pread(a.descriptor.getFileDescriptor(), kept, 0, 3, 0) == 3 && kept[0] == 'a', "unlinked open descriptor");
                require(workspace.usedBytes() == 8192, "open unlinked quota retained");
                a.close(); waitUsed(workspace, 4096);
                workspace.unlink("/work/b", false); b.close(); waitUsed(workspace, 0);
                workspace.unlink("/work/nested", true);
                require(rejects(OsConstants.EACCES, () -> workspace.stat("/work/../outside")), "workspace escape denied");
                require(rejects(OsConstants.EACCES, () -> workspace.open("/data/user/0/anything", OsConstants.O_RDONLY, 0)), "host path denied");
                workspace.mkdir("/work/dir", 0700);
                workspace.mkdir("/work/dir/child", 0700);
                require(rejects(OsConstants.EINVAL, () -> workspace.rename("/work/dir", "/work/dir/child/cycle")), "rename cycle denied");
                require(rejects(OsConstants.ENOTEMPTY, () -> workspace.unlink("/work/dir", true)), "nonempty directory retained");
                result.put("truncate_zero_fill", true).put("shared_quota", true).put("rename_open_unlink", true)
                      .put("last_close_releases", true).put("host_path_denied", true).put("directory_boundaries", true);
            } finally { a.close(); b.close(); }
            workspace.close();
            require(rejects(OsConstants.EBADF, () -> workspace.stat("/work")), "closed workspace denied");
            result.put("closed_workspace_denied", true);
        }
        return result;
    }
}
