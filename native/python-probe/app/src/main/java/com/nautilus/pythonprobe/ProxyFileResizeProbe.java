package com.nautilus.pythonprobe;

import android.content.Context;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.ParcelFileDescriptor;
import android.os.ProxyFileDescriptorCallback;
import android.os.storage.StorageManager;
import android.system.ErrnoException;
import android.system.OsConstants;
import java.util.Arrays;

/** Fixed synthetic check for proxy-file truncation and existing mappings. */
final class ProxyFileResizeProbe {
    private static native String checkNative(int descriptor, State state);

    static final class State extends ProxyFileDescriptorCallback {
        private final byte[] bytes = new byte[4096];
        private int length = bytes.length;
        public synchronized void resize(long value) {
            if (value < 0 || value > bytes.length) throw new IllegalArgumentException();
            if (value < length) Arrays.fill(bytes, (int)value, length, (byte)0);
            length = (int)value;
        }
        public synchronized int at(int offset) { return bytes[offset] & 255; }
        @Override public synchronized long onGetSize() { return length; }
        @Override public synchronized int onRead(long offset, int size, byte[] data) throws ErrnoException {
            if (offset < 0) throw new ErrnoException("read", OsConstants.EINVAL);
            int count = (int)Math.min(size, Math.max(0L, length - offset));
            if (count > 0) System.arraycopy(bytes, (int)offset, data, 0, count);
            return count;
        }
        @Override public synchronized int onWrite(long offset, int size, byte[] data) throws ErrnoException {
            if (offset < 0 || offset > bytes.length || size > bytes.length - offset)
                throw new ErrnoException("write", OsConstants.ENOSPC);
            System.arraycopy(data, 0, bytes, (int)offset, size);
            length = Math.max(length, (int)offset + size);
            return size;
        }
        @Override public void onFsync() {}
        @Override public void onRelease() {}
    }

    static String run(Context context) throws Exception {
        if (!context.getPackageName().equals("com.nautilus.pythonprobe")) throw new SecurityException();
        HandlerThread callbacks = new HandlerThread("proxy-resize-check"); callbacks.start();
        try {
            State state = new State();
            try (ParcelFileDescriptor descriptor = context.getSystemService(StorageManager.class)
                    .openProxyFileDescriptor(ParcelFileDescriptor.MODE_READ_WRITE, state, new Handler(callbacks.getLooper()))) {
                System.loadLibrary("nautilus_execution_bridge");
                return checkNative(descriptor.getFd(), state);
            }
        } finally { callbacks.quitSafely(); }
    }
}
