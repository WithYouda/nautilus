package com.nautilus.runtime;

import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ConcurrentLinkedQueue;

/** One private binding for one check. Payloads can exceed Binder's transaction limit. */
public final class ArtifactCheckClient implements ServiceConnection {
    private final Context context;
    private byte[] input;
    private ParcelFileDescriptor sink;
    private final ConcurrentLinkedQueue<String> progress = new ConcurrentLinkedQueue<>();
    private final Messenger reply = new Messenger(new Handler(Looper.getMainLooper(), message -> {
        if (message.what == 2) {
            String event = message.getData().getString("progress");
            if (event != null) progress.offer(event);
            return true;
        }
        result = message.getData().getString("result", ""); return true;
    }));
    private volatile String result;
    private boolean bound, closed;

    public ArtifactCheckClient(Context context, String request) throws IOException {
        this.context = context;
        input = request.getBytes(StandardCharsets.UTF_8);
        synchronized (this) {
            bound = context.bindService(new Intent(context, ArtifactCheckService.class), this, Context.BIND_AUTO_CREATE);
            if (!bound) throw new IOException("Cannot start artifact checker");
        }
    }
    @Override public synchronized void onServiceConnected(ComponentName name, IBinder binder) {
        if (closed || input == null) return;
        try {
            ParcelFileDescriptor[] pipe = ParcelFileDescriptor.createPipe();
            sink = pipe[1];
            try (ParcelFileDescriptor source = pipe[0]) {
                Message request = Message.obtain(null, 1);
                request.replyTo = reply;
                request.getData().putParcelable("input", source);
                new Messenger(binder).send(request);
            }
            byte[] bytes = input;
            input = null;
            ParcelFileDescriptor output = sink;
            new Thread(() -> {
                try (OutputStream stream = new ParcelFileDescriptor.AutoCloseOutputStream(output)) {
                    stream.write(bytes);
                } catch (IOException error) { result = ""; }
            }, "artifact-check-input").start();
        } catch (IOException | RemoteException error) { result = ""; }
    }

    @Override public void onServiceDisconnected(ComponentName name) { if (result == null) result = ""; }
    @Override public void onBindingDied(ComponentName name) { onServiceDisconnected(name); }
    @Override public void onNullBinding(ComponentName name) { onServiceDisconnected(name); }
    public String result() { return result; }
    public String drainProgress() {
        StringBuilder events = new StringBuilder();
        String event;
        while ((event = progress.poll()) != null) {
            if (events.length() > 0) events.append('\n');
            events.append(event);
        }
        return events.toString();
    }
    public synchronized void close() {
        closed = true;
        if (bound) { context.unbindService(this); bound = false; }
        input = null;
        if (sink != null) { try { sink.close(); } catch (IOException ignored) { } }
    }
}
