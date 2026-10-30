package com.nautilus.pythonprobe;

import android.app.Activity;
import android.os.*;
import android.content.*;
import android.widget.TextView;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import org.json.JSONObject;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.concurrent.Executors;

public class ProbeActivity extends Activity {
    private TextView output;
    private JSONObject result = new JSONObject();
    private ServiceConnection isolation;
    private HandlerThread proxyThread;
    private ExecutionWorkspace executionWorkspace;
    private final Handler main = new Handler(Looper.getMainLooper());
    private void publish() {
        try {
            String text = result.toString(2);
            Files.write(new File(getFilesDir(), "probe-result.json").toPath(), text.getBytes(StandardCharsets.UTF_8));
            output.setText(text);
        } catch (Exception failure) { output.setText(failure.getClass().getSimpleName()); }
    }
    @Override protected void onActivityResult(int request, int code, Intent data) {
        super.onActivityResult(request, code, data);
        if (request != 73) return;
        Executors.newSingleThreadExecutor().execute(() -> {
            JSONObject checked = new JSONObject();
            try {
                android.net.Uri tree = data == null ? null : data.getData();
                if (code != RESULT_OK || tree == null
                    || !"com.android.externalstorage.documents".equals(tree.getAuthority())
                    || !"primary:Documents/Nautilus-SAF-Check".equals(android.provider.DocumentsContract.getTreeDocumentId(tree)))
                    throw new IllegalArgumentException("Select only the synthetic SAF check directory");
                getContentResolver().takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION);
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                android.net.Uri root = android.provider.DocumentsContract.buildDocumentUriUsingTree(tree,
                    android.provider.DocumentsContract.getTreeDocumentId(tree));
                try (ParcelFileDescriptor descriptor = getContentResolver().openFileDescriptor(root, "r")) {
                    checked.put("directory", new JSONObject(Python.getInstance().getModule("probe").callAttr("saf_fd", descriptor.getFd(), true).toString()));
                } catch (Exception failure) { checked.put("directory_error", failure.getClass().getSimpleName()); }
                android.net.Uri note = android.provider.DocumentsContract.buildDocumentUriUsingTree(tree,
                    "primary:Documents/Nautilus-SAF-Check/note.md");
                try (ParcelFileDescriptor descriptor = getContentResolver().openFileDescriptor(note, "r")) {
                    checked.put("note", new JSONObject(Python.getInstance().getModule("probe").callAttr("saf_fd", descriptor.getFd(), false).toString()));
                }
                checked.put("checked_at", System.currentTimeMillis());
            } catch (Exception failure) { try { checked.put("error", failure.getClass().getSimpleName()); } catch (Exception ignored) {} }
            main.post(() -> { result = checked; publish(); });
        });
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (getIntent().getBooleanExtra("pyodide",false)) { PyodideWebProbe.open(this); return; }
        output = new TextView(this); output.setText("正在检查手机本机运行…");
        output.setTextIsSelectable(true); output.setPadding(24, 40, 24, 24); setContentView(output);
        if (getIntent().getBooleanExtra("workspace_locks", false) || getIntent().getBooleanExtra("workspace_reopen", false) || getIntent().getBooleanExtra("workspace", false) || getIntent().getBooleanExtra("workspace_resources", false) || getIntent().getBooleanExtra("workspace_sparse", false)) {
            final boolean locksOnly = getIntent().getBooleanExtra("workspace_locks", false);
            final boolean reopenOnly = getIntent().getBooleanExtra("workspace_reopen", false);
            final boolean resourcesOnly = getIntent().getBooleanExtra("workspace_resources", false);
            final boolean sparseOnly = getIntent().getBooleanExtra("workspace_sparse", false);
            Executors.newSingleThreadExecutor().execute(() -> {
                JSONObject checked = new JSONObject();
                try {
                    checked.put("mode", locksOnly ? "workspace_locks" : reopenOnly ? "workspace_reopen" : resourcesOnly ? "workspace_resources" : sparseOnly ? "workspace_sparse" : "workspace");
                    checked.put("result", locksOnly ? ExecutionWorkspaceProbe.locks(this) : reopenOnly ? ExecutionWorkspaceProbe.reopen(this) : resourcesOnly ? ExecutionWorkspaceProbe.resources(this) : sparseOnly ? ExecutionWorkspaceProbe.sparse(this) : ExecutionWorkspaceProbe.run(this));
                }
                catch (Throwable error) { try { checked.put("error", error.toString()); } catch (Exception ignored) {} }
                main.post(() -> { result = checked; publish(); });
            });
            return;
        }
        if (getIntent().getBooleanExtra("proxy_resize", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                JSONObject checked = new JSONObject();
                try {
                    checked.put("mode", "proxy_resize");
                    checked.put("result", new JSONObject(ProxyFileResizeProbe.run(this)));
                } catch (Throwable error) { try { checked.put("error", error.getClass().getSimpleName()); } catch (Exception ignored) {} }
                main.post(() -> { result = checked; publish(); });
            });
            return;
        }
        if (getIntent().getBooleanExtra("saf_revoke", false)) {
            try {
                android.net.Uri tree = android.net.Uri.parse("content://com.android.externalstorage.documents/tree/primary%3ADocuments%2FNautilus-SAF-Check");
                getContentResolver().releasePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION);
                result.put("synthetic_grant_revoked", !new SafVaultAccess(this).permitted(tree.toString()));
                result.put("checked_at", System.currentTimeMillis());
            } catch (Exception failure) { try { result.put("error", failure.getClass().getSimpleName()); } catch (Exception ignored) {} }
            publish(); return;
        }
        if (getIntent().getBooleanExtra("saf_adapter", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr("saf_adapter", new SafVaultAccess(this)).toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("saf_adapter_error", error.getClass().getSimpleName()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("saf_probe", false)) {
            Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
            picker.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
            picker.putExtra(android.provider.DocumentsContract.EXTRA_INITIAL_URI,
                android.net.Uri.parse("content://com.android.externalstorage.documents/document/primary%3ADocuments%2FNautilus-SAF-Check"));
            startActivityForResult(picker, 73);
            return;
        }
        if (getIntent().getBooleanExtra("fresh_inventory", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) throw new IllegalStateException("Open the local check app first");
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr("fresh_inventory").toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("fresh_inventory_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("bilateral_pairing", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) throw new IllegalStateException("Open the local check app first");
                    File stage = new File(getFilesDir(), "bilateral-stage.txt");
                    Files.write(stage.toPath(), "native metadata".getBytes(StandardCharsets.UTF_8));
                    String metadata = SyncPlatform.launchMetadata(this);
                    Files.write(stage.toPath(), "native drafts".getBytes(StandardCharsets.UTF_8));
                    String drafts = SyncPlatform.draftValues(this);
                    Files.write(stage.toPath(), "python entry".getBytes(StandardCharsets.UTF_8));
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("pairing_probe").callAttr("run",
                        getFilesDir().getAbsolutePath(), metadata, drafts).toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("bilateral_pairing_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("host_binding", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) throw new IllegalStateException("Open the local check app first");
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr("host_binding").toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("host_binding_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("sync_ipc", false) || getIntent().getBooleanExtra("pairing_ipc", false)) {
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    String metadata = SyncPlatform.launchMetadata(this);
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    String checkName = getIntent().getBooleanExtra("pairing_ipc", false) ? "pairing_ipc" : "sync_ipc";
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr(checkName, metadata).toString());
                    main.post(() -> { result = checked; publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put("sync_ipc_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().hasExtra("execution")) { checkExecution(getIntent().getStringExtra("execution")); return; }
        if (getIntent().getBooleanExtra("dependencies", false) || getIntent().getBooleanExtra("registry", false)) {
            final String checkName = getIntent().getBooleanExtra("registry", false) ? "registry" : "dependencies";
            final String resultName = checkName.equals("registry") ? "registry" : "dependency";
            try { result = new JSONObject(new String(Files.readAllBytes(new File(getFilesDir(), "probe-result.json").toPath()), StandardCharsets.UTF_8)); }
            catch (Exception error) { output.setText("先运行基础检查。"); return; }
            Executors.newSingleThreadExecutor().execute(() -> {
                try {
                    if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                    JSONObject checked = new JSONObject(Python.getInstance().getModule("probe").callAttr(checkName).toString());
                    main.post(() -> { try { result.put(resultName + "_checks", checked); result.remove(resultName + "_error"); } catch (Exception ignored) {} publish(); });
                } catch (Throwable error) { main.post(() -> { try { result.put(resultName + "_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
            });
            return;
        }
        if (getIntent().getBooleanExtra("workspace_python", false) || getIntent().getBooleanExtra("workspace_cancel", false) || getIntent().getBooleanExtra("workspace_timeout", false) || getIntent().getBooleanExtra("workspace_child", false) || getIntent().getBooleanExtra("proxy_file", false) || getIntent().getBooleanExtra("proxy_open", false)) {
            checkNativeIsolation(); return;
        }
        if (getIntent().getBooleanExtra("native_python", false) || getIntent().getBooleanExtra("environment", false)) {
            try { result = new JSONObject(new String(Files.readAllBytes(new File(getFilesDir(), "probe-result.json").toPath()), StandardCharsets.UTF_8)); }
            catch (Exception error) { output.setText("先运行基础检查。"); return; }
            checkNativeIsolation(); return;
        }
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(this));
                String text = Python.getInstance().getModule("probe").callAttr("run", getFilesDir().getAbsolutePath()).toString();
                JSONObject checked = new JSONObject(text);
                checked.put("uid", android.os.Process.myUid());
                java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
                if (!keys.containsAlias("nautilus.s5.synthetic.probe")) {
                    javax.crypto.KeyGenerator generator = javax.crypto.KeyGenerator.getInstance("AES", "AndroidKeyStore");
                    generator.init(new android.security.keystore.KeyGenParameterSpec.Builder("nautilus.s5.synthetic.probe", android.security.keystore.KeyProperties.PURPOSE_ENCRYPT | android.security.keystore.KeyProperties.PURPOSE_DECRYPT).setBlockModes("GCM").setEncryptionPaddings("NoPadding").build());
                    generator.generateKey();
                }
                checked.put("keystore_key_present", keys.containsAlias("nautilus.s5.synthetic.probe"));
                main.post(() -> { result = checked; publish(); checkIsolation(); });
            } catch (Throwable error) {
                main.post(() -> { try { result.put("startup_error", error.toString()); } catch (Exception ignored) {} publish(); checkIsolation(); });
            }
        });
    }
    private void checkExecution(String mode) {
        PythonProcessHost.initialize(getApplicationContext());
        String code;
        int memory = 128, seconds = 10;
        switch (mode) {
            case "musl": code = ""; break;
            case "musl_science": code = ""; memory = 512; seconds = 30; break;
            case "basic": code = "print(6 * 7)\nprint(input())"; break;
            case "memory": code = "data = bytearray(400 * 1024 * 1024)"; break;
            case "timeout": case "cancel": code = "while True: pass"; seconds = 3; break;
            case "isolation":
                String marker = new File(getFilesDir(), "synthetic-private-marker").getAbsolutePath();
                code = "import os, socket, json, resource\nresult = {}\n"
                    + "for name, action in [('private_file', lambda: open(" + JSONObject.quote(marker) + ", 'rb')), ('network', lambda: socket.socket()), ('fork', lambda: os.fork())]:\n"
                    + "    try:\n        action()\n        result[name] = False\n    except PermissionError:\n        result[name] = True\n"
                    + "result['memory_limit'] = resource.getrlimit(resource.RLIMIT_AS)[1]\nprint(json.dumps(result))";
                break;
            default: output.setText("未知检查项。"); return;
        }
        final String program = code, request = java.util.UUID.randomUUID().toString();
        final int budget = memory, timeout = seconds;
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                String payload = new JSONObject().put("code", program).put("stdin", "synthetic input\n").toString();
                if (mode.equals("cancel")) main.postDelayed(() -> PythonProcessHost.stop(request), 1000);
                long started = android.os.SystemClock.elapsedRealtime();
                JSONObject checked = new JSONObject(mode.equals("musl")
                    ? PythonProcessHost.runMuslProbe(request, budget, timeout)
                    : mode.equals("musl_science") ? PythonProcessHost.runMuslScienceProbe(request, budget, timeout)
                    : PythonProcessHost.run(request, payload, budget, timeout));
                File returned = new File(checked.getString("output"));
                String body = new String(Files.readAllBytes(returned.toPath()), StandardCharsets.UTF_8); returned.delete();
                checked.remove("output"); checked.put("body", body); checked.put("elapsed_ms", android.os.SystemClock.elapsedRealtime()-started); checked.put("mode", mode);
                checked.put("parent_uid", android.os.Process.myUid());
                main.post(() -> { result = checked; publish(); });
            } catch (Throwable error) { main.post(() -> { try { result.put("execution_error", error.toString()); } catch (Exception ignored) {} publish(); }); }
        });
    }
    private void checkIsolation() {
        try {
            File marker = new File(getFilesDir(), "synthetic-private-marker");
            Files.write(marker.toPath(), "synthetic only".getBytes(StandardCharsets.UTF_8));
            Messenger reply = new Messenger(new Handler(Looper.getMainLooper(), message -> {
                try { result.put("isolation", new JSONObject(message.getData().getString("result"))); }
                catch (Exception error) { try { result.put("isolation_error", error.getClass().getSimpleName()); } catch (Exception ignored) {} }
                publish(); unbindService(isolation); isolation = null; return true;
            }));
            isolation = new ServiceConnection() {
                @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                    try {
                        Message request = Message.obtain(null, 1); request.replyTo = reply;
                        Bundle data = new Bundle(); data.putString("marker", marker.getAbsolutePath()); request.setData(data);
                        new Messenger(binder).send(request);
                    } catch (Exception error) { output.setText(error.getClass().getSimpleName()); }
                }
                @Override public void onServiceDisconnected(ComponentName name) {}
            };
            bindService(new Intent(this, IsolationProbe.class), isolation, BIND_AUTO_CREATE);
        } catch (Exception error) { output.setText(error.getClass().getSimpleName()); }
    }
    private void checkNativeIsolation() {
        final int workspaceMode = getIntent().getBooleanExtra("workspace_python", false) ? 3 : getIntent().getBooleanExtra("workspace_cancel", false) ? 1 : getIntent().getBooleanExtra("workspace_timeout", false) ? 2 : 0;
        final boolean workspaceOnly = workspaceMode != 0 || getIntent().getBooleanExtra("workspace_child", false);
        final boolean openOnly = getIntent().getBooleanExtra("proxy_open", false);
        final boolean proxyOnly = getIntent().getBooleanExtra("proxy_file", false) || openOnly || workspaceOnly;
        try {
            if (proxyOnly) { result = new JSONObject(); result.put("mode", workspaceOnly ? workspaceMode == 3 ? "workspace_python" : workspaceMode == 1 ? "workspace_cancel" : workspaceMode == 2 ? "workspace_timeout" : "workspace_child" : openOnly ? "proxy_open" : "proxy_file"); result.put("parent_uid", android.os.Process.myUid()); }
            result.remove("native_isolation"); result.put("native_isolation_pending", true);
            if (!proxyOnly) {
                java.security.KeyStore keys = java.security.KeyStore.getInstance("AndroidKeyStore"); keys.load(null);
                result.put("parent_key_present_now", keys.containsAlias("nautilus.s5.synthetic.probe")); result.put("parent_file_present_now", new File(getFilesDir(), "synthetic-private-marker").isFile());
            }
            publish();
        } catch (Exception error) { output.setText(error.toString()); return; }
        Executors.newSingleThreadExecutor().execute(() -> {
            try {
                Messenger reply = new Messenger(new Handler(Looper.getMainLooper(), message -> {
                    try { result.put("native_isolation", new JSONObject(message.getData().getString("result"))); result.remove("native_isolation_pending"); }
                    catch (Exception error) { try { result.put("native_isolation_error", error.toString()); } catch (Exception ignored) {} }
                    publish(); unbindService(isolation); isolation = null;
                    if (executionWorkspace != null) {
                        ExecutionWorkspace finished = executionWorkspace; executionWorkspace = null;
                        Executors.newSingleThreadExecutor().execute(() -> {
                            finished.close();
                            try { result.put("workspace_released", finished.awaitClosed(2000)); }
                            catch (Exception error) { try { result.put("workspace_cleanup_error", error.toString()); } catch (Exception ignored) {} }
                            main.post(this::publish);
                        });
                    }
                    if (proxyThread != null) { proxyThread.quitSafely(); proxyThread = null; }
                    return true;
                }));
                isolation = new ServiceConnection() {
                    @Override public void onServiceConnected(ComponentName name, IBinder binder) {
                        try {
                            Message request = Message.obtain(null, workspaceOnly ? 5 : openOnly ? 4 : proxyOnly ? 3 : getIntent().getBooleanExtra("environment", false) ? 2 : 1); request.replyTo = reply;
                            Bundle data = new Bundle();
                            data.putString("marker", new File(getFilesDir(), "synthetic-private-marker").getAbsolutePath());
                            ParcelFileDescriptor shared = null;
                            if (workspaceOnly) {
                                executionWorkspace = new ExecutionWorkspace(ProbeActivity.this, workspaceMode == 3 ? ExecutionWorkspace.CAPACITY : 8192);
                                data.putInt("workspaceMode", workspaceMode);
                                data.putBinder("workspace", new ExecutionWorkspaceBridge(executionWorkspace, workspaceMode == 1 ? () -> {
                                    try { new Messenger(binder).send(Message.obtain(null, 6)); }
                                    catch (Exception failure) { throw new IllegalStateException(failure); }
                                } : null));
                            } else if (proxyOnly) {
                                proxyThread = new HandlerThread("synthetic-proxy-file"); proxyThread.start();
                                shared = getSystemService(android.os.storage.StorageManager.class).openProxyFileDescriptor(
                                    ParcelFileDescriptor.MODE_READ_WRITE, new ProxyFileDescriptorCallback() {
                                        private final byte[] bytes = new byte[4096];
                                        @Override public long onGetSize() { return bytes.length; }
                                        @Override public int onRead(long offset, int size, byte[] data) throws android.system.ErrnoException {
                                            if (offset < 0) throw new android.system.ErrnoException("read", android.system.OsConstants.EINVAL);
                                            int count = (int)Math.min(size, Math.max(0L, bytes.length - offset));
                                            if (count > 0) System.arraycopy(bytes, (int)offset, data, 0, count);
                                            return count;
                                        }
                                        @Override public int onWrite(long offset, int size, byte[] data) throws android.system.ErrnoException {
                                            if (offset < 0 || offset > bytes.length || size > bytes.length - offset)
                                                throw new android.system.ErrnoException("write", android.system.OsConstants.ENOSPC);
                                            System.arraycopy(data, 0, bytes, (int)offset, size); return size;
                                        }
                                        @Override public void onFsync() {}
                                        @Override public void onRelease() {}
                                    }, new Handler(proxyThread.getLooper()));
                                data.putParcelable("scratch", shared);
                            }
                            if (getIntent().getBooleanExtra("directory_descriptor", false)) {
                                File directory = new File(getCacheDir(), "isolated-fd-check"); directory.mkdir();
                                android.system.Os.chmod(directory.getAbsolutePath(), 0777);
                                java.io.FileDescriptor descriptor = android.system.Os.open(directory.getAbsolutePath(), android.system.OsConstants.O_RDONLY, 0);
                                shared = ParcelFileDescriptor.dup(descriptor); android.system.Os.close(descriptor);
                                data.putParcelable("scratch", shared);
                            }
                            data.putString("bundle", getApplicationInfo().nativeLibraryDir + "/libnautilus_data.so");
                            request.setData(data); new Messenger(binder).send(request);
                            if (shared != null) shared.close();
                        } catch (Exception error) { output.setText(error.getClass().getSimpleName()); }
                    }
                    @Override public void onServiceDisconnected(ComponentName name) {}
                };
                bindService(new Intent(this, NativeIsolationProbe.class), isolation, BIND_AUTO_CREATE);
            } catch (Throwable error) {
                main.post(() -> { try { result.put("native_isolation_error", error.toString()); } catch (Exception ignored) {} publish(); });
            }
        });
    }

}
