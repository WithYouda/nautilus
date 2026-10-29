package com.nautilus.pythonprobe;

import android.content.Context;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.ParcelFileDescriptor;
import android.os.ProxyFileDescriptorCallback;
import android.os.storage.StorageManager;
import android.system.ErrnoException;
import android.system.OsConstants;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.BitSet;
import java.util.HashMap;
import java.util.Map;
import java.util.TreeMap;

/** Job-local memory files. No caller path is ever passed to the host filesystem.
 * Not connected to user-code execution until the syscall broker is complete.
 * One FUSE inode is retained per file so duplicated descriptors share caches.
 * The broker must supply per-open offsets and enforce descriptor access modes.
 */
final class ExecutionWorkspace implements AutoCloseable {
    private static native int refreshProxy(int descriptor);
    static final int CAPACITY = 64 * 1024 * 1024;
    private static final int PAGE = 4096;
    // Linux UAPI value shared by the two supported 64-bit Android ABIs.
    private static final int O_DIRECTORY = 0x10000;
    private static final int MAX_NODES = CAPACITY / PAGE;
    // Matches the worker descriptor ceiling; Android also allocates a FUSE
    // request buffer for each retained master, even for an empty file.
    private static final int MAX_PROXY_FILES = 64;
    private final Object dataLock = new Object();
    private final StorageManager storage;
    private final HandlerThread io = new HandlerThread("execution-work-files");
    private final BitSet allocated = new BitSet();
    private final Map<Long, Node> inodes = new HashMap<>();
    private final int pageCount;
    private byte[] arena;
    private long logicalBytes;
    private long nextInode = 2;
    private boolean closed;
    private int pendingCallbacks;
    private final Node root = new Node(1, "work", null, true, 0700);

    private static final class Node {
        final long inode;
        String name;
        Node parent;
        final boolean directory;
        final TreeMap<String, Node> children = new TreeMap<>();
        final Map<Long, Integer> pages = new HashMap<>();
        final int mode;
        long length;
        boolean unlinked;
        ParcelFileDescriptor master;
        Node(long inode, String name, Node parent, boolean directory, int mode) {
            this.inode = inode; this.name = name; this.parent = parent;
            this.directory = directory; this.mode = mode & 0777;
        }
    }

    static final class Opened implements AutoCloseable {
        final long inode;
        final int flags;
        final ParcelFileDescriptor descriptor;
        Opened(long inode, int flags, ParcelFileDescriptor descriptor) {
            this.inode = inode; this.flags = flags; this.descriptor = descriptor;
        }
        @Override public void close() throws java.io.IOException { descriptor.close(); }
    }

    ExecutionWorkspace(Context context) { this(context, CAPACITY); }
    // Smaller arenas are used only by the fixed quota check.
    ExecutionWorkspace(Context context, int capacity) {
        if (capacity < PAGE || capacity > CAPACITY || capacity % PAGE != 0) throw new IllegalArgumentException();
        storage = context.getSystemService(StorageManager.class);
        System.loadLibrary("nautilus_execution_bridge");
        arena = new byte[capacity]; pageCount = capacity / PAGE;
        inodes.put(root.inode, root); io.start();
    }

    private static ErrnoException failure(int code) { return new ErrnoException("workspace", code); }
    private void live() throws ErrnoException { if (closed) throw failure(OsConstants.EBADF); }

    private static ArrayList<String> parts(String path) throws ErrnoException {
        if (path == null || path.indexOf('\0') >= 0 || path.getBytes(StandardCharsets.UTF_8).length > 4096)
            throw failure(OsConstants.EINVAL);
        if (!path.equals("/work") && !path.startsWith("/work/")) throw failure(OsConstants.EACCES);
        ArrayList<String> result = new ArrayList<>();
        for (String name : path.substring(5).split("/")) {
            if (name.isEmpty() || name.equals(".")) continue;
            if (name.equals("..")) {
                if (result.isEmpty()) throw failure(OsConstants.EACCES);
                result.remove(result.size() - 1);
            } else {
                if (name.getBytes(StandardCharsets.UTF_8).length > 255) throw failure(OsConstants.ENAMETOOLONG);
                result.add(name);
            }
        }
        return result;
    }
    private Node find(ArrayList<String> path, int count) throws ErrnoException {
        Node node = root;
        for (int i = 0; i < count; i++) {
            if (!node.directory) throw failure(OsConstants.ENOTDIR);
            if ((node.mode & 0100) == 0) throw failure(OsConstants.EACCES);
            Node next = node.children.get(path.get(i));
            if (next == null) throw failure(OsConstants.ENOENT);
            node = next;
        }
        return node;
    }
    private Node node(String path) throws ErrnoException {
        ArrayList<String> names = parts(path); return find(names, names.size());
    }
    private Node parent(ArrayList<String> names) throws ErrnoException {
        if (names.isEmpty()) throw failure(OsConstants.EBUSY);
        Node parent = find(names, names.size() - 1);
        if (!parent.directory) throw failure(OsConstants.ENOTDIR);
        if ((parent.mode & 0300) != 0300) throw failure(OsConstants.EACCES);
        return parent;
    }
    private Node create(ArrayList<String> names, boolean directory, int mode) throws ErrnoException {
        Node parent = parent(names); String name = names.get(names.size() - 1);
        if (parent.children.containsKey(name)) throw failure(OsConstants.EEXIST);
        if (inodes.size() >= MAX_NODES) throw failure(OsConstants.ENOSPC);
        Node node = new Node(nextInode++, name, parent, directory, mode);
        parent.children.put(name, node); inodes.put(node.inode, node); return node;
    }

    synchronized void mkdir(String path, int mode) throws ErrnoException {
        synchronized (dataLock) { live(); create(parts(path), true, mode); }
    }
    synchronized String[] list(String path) throws ErrnoException {
        synchronized (dataLock) {
            live(); Node node = node(path);
            if (!node.directory) throw failure(OsConstants.ENOTDIR);
            return node.children.keySet().toArray(new String[0]);
        }
    }
    synchronized long[] stat(String path) throws ErrnoException {
        synchronized (dataLock) {
            live(); Node node = node(path);
            return new long[]{node.inode, node.directory ? 1 : 0, node.length, node.pages.size() * (PAGE / 512L), node.mode};
        }
    }
    long usedBytes() { synchronized (dataLock) { return logicalBytes; } }
    long allocatedBytes() { synchronized (dataLock) { return (long)allocated.cardinality() * PAGE; } }

    synchronized Opened open(String path, int flags, int mode) throws Exception {
        Node node;
        synchronized (dataLock) {
            live(); ArrayList<String> names = parts(path);
            if ((flags & OsConstants.O_CREAT) != 0 && (flags & O_DIRECTORY) != 0) throw failure(OsConstants.EINVAL);
            boolean created = false;
            try { node = find(names, names.size()); }
            catch (ErrnoException error) {
                if (error.errno != OsConstants.ENOENT || (flags & OsConstants.O_CREAT) == 0) throw error;
                if (pendingCallbacks >= MAX_PROXY_FILES) throw failure(OsConstants.EMFILE);
                node = create(names, false, mode);
                created = true;
            }
            if (!created && (flags & OsConstants.O_CREAT) != 0 && (flags & OsConstants.O_EXCL) != 0) throw failure(OsConstants.EEXIST);
            if ((flags & O_DIRECTORY) != 0 && !node.directory) throw failure(OsConstants.ENOTDIR);
            int access = flags & OsConstants.O_ACCMODE;
            if (access == OsConstants.O_ACCMODE) throw failure(OsConstants.EINVAL);
            if (node.directory && access != OsConstants.O_RDONLY) throw failure(OsConstants.EISDIR);
            if (!created && ((access != OsConstants.O_WRONLY && (node.mode & 0400) == 0)
                    || (access != OsConstants.O_RDONLY && (node.mode & 0200) == 0))) throw failure(OsConstants.EACCES);
            if (node.master == null && pendingCallbacks >= MAX_PROXY_FILES) throw failure(OsConstants.EMFILE);
            if ((flags & OsConstants.O_TRUNC) != 0 && access != OsConstants.O_RDONLY) resizeLocked(node, 0);
        }
        if (node.master == null) {
            final Node file = node;
            node.master = storage.openProxyFileDescriptor(ParcelFileDescriptor.MODE_READ_WRITE, new ProxyFileDescriptorCallback() {
                @Override public long onGetSize() throws ErrnoException {
                    synchronized (dataLock) { live(); return file.length; }
                }
                @Override public int onRead(long offset, int size, byte[] target) throws ErrnoException {
                    synchronized (dataLock) {
                        live(); regular(file);
                        if (offset < 0 || size < 0) throw failure(OsConstants.EINVAL);
                        int count = (int)Math.min(size, Math.max(0L, file.length - offset));
                        Arrays.fill(target, 0, count, (byte)0);
                        transfer(file, offset, count, target, false); return count;
                    }
                }
                @Override public int onWrite(long offset, int size, byte[] source) throws ErrnoException {
                    synchronized (dataLock) {
                        live(); regular(file);
                        if (offset < 0 || size < 0 || offset > Long.MAX_VALUE - size) throw failure(OsConstants.EFBIG);
                        if (size == 0) return 0;
                        long growth = Math.max(0L, offset + size - file.length);
                        if (growth > arena.length - logicalBytes) throw failure(OsConstants.ENOSPC);
                        long first = offset / PAGE, last = (offset + size - 1) / PAGE;
                        int needed = 0;
                        for (long page = first; page <= last; page++) if (!file.pages.containsKey(page)) needed++;
                        if (needed > pageCount - allocated.cardinality()) throw failure(OsConstants.ENOSPC);
                        for (long page = first; page <= last; page++) if (!file.pages.containsKey(page)) {
                            int slot = allocated.nextClearBit(0); allocated.set(slot);
                            Arrays.fill(arena, slot * PAGE, (slot + 1) * PAGE, (byte)0);
                            file.pages.put(page, slot);
                        }
                        transfer(file, offset, size, source, true);
                        logicalBytes += growth;
                        file.length = Math.max(file.length, offset + size); return size;
                    }
                }
                @Override public void onFsync() throws ErrnoException { synchronized (dataLock) { live(); } }
                @Override public void onRelease() {
                    synchronized (dataLock) {
                        if (file.unlinked) dispose(file);
                        pendingCallbacks--;
                        if (closed && pendingCallbacks == 0) io.quitSafely();
                    }
                }
            }, new Handler(io.getLooper()));
            synchronized (dataLock) { pendingCallbacks++; }
        }
        // Refresh the one shared FUSE inode after a host-side truncation. This
        // updates existing mappings as verified by the fixed resize check.
        refresh(node);
        return new Opened(node.inode, flags, ParcelFileDescriptor.dup(node.master.getFileDescriptor()));
    }

    private static void regular(Node node) throws ErrnoException { if (node.directory) throw failure(OsConstants.EISDIR); }
    private void transfer(Node node, long offset, int size, byte[] data, boolean write) {
        for (int done = 0; done < size;) {
            long position = offset + done; int within = (int)(position % PAGE);
            int count = Math.min(size - done, PAGE - within); Integer slot = node.pages.get(position / PAGE);
            if (slot != null) {
                if (write) System.arraycopy(data, done, arena, slot * PAGE + within, count);
                else System.arraycopy(arena, slot * PAGE + within, data, done, count);
            }
            done += count;
        }
    }
    private void resizeLocked(Node node, long size) throws ErrnoException {
        regular(node); if (size < 0) throw failure(OsConstants.EINVAL);
        long growth = size - node.length;
        if (growth > arena.length - logicalBytes) throw failure(OsConstants.ENOSPC);
        if (size < node.length) {
            long keep = size / PAGE; int remainder = (int)(size % PAGE);
            for (Long page : new ArrayList<>(node.pages.keySet())) if (page > keep || (page == keep && remainder == 0))
                allocated.clear(node.pages.remove(page));
            Integer slot = node.pages.get(keep);
            if (slot != null && remainder != 0) Arrays.fill(arena, slot * PAGE + remainder, (slot + 1) * PAGE, (byte)0);
        }
        logicalBytes += growth; node.length = size;
    }
    synchronized void truncate(String path, long size) throws ErrnoException {
        Node node;
        synchronized (dataLock) { live(); node = node(path); resizeLocked(node, size); }
        refresh(node);
    }
    synchronized long[] statInode(long inode) throws ErrnoException {
        synchronized (dataLock) {
            live(); Node file = inodes.get(inode);
            if (file == null) throw failure(OsConstants.EBADF);
            return new long[]{file.inode, file.directory ? 1 : 0, file.length, file.pages.size() * (PAGE / 512L), file.mode};
        }
    }
    synchronized void truncateInode(long inode, long size) throws ErrnoException {
        Node file;
        synchronized (dataLock) {
            live(); file = inodes.get(inode);
            if (file == null) throw failure(OsConstants.EBADF);
            resizeLocked(file, size);
        }
        refresh(file);
    }
    private void refresh(Node node) throws ErrnoException {
        if (node.master != null) {
            int error = refreshProxy(node.master.getFd());
            if (error != 0) throw failure(error);
        }
    }
    private void dispose(Node node) {
        for (Integer slot : node.pages.values()) allocated.clear(slot);
        if (!closed) logicalBytes -= node.length;
        node.length = 0; node.pages.clear(); inodes.remove(node.inode);
    }
    private ParcelFileDescriptor detach(Node node) {
        node.parent.children.remove(node.name); node.unlinked = true;
        ParcelFileDescriptor master = node.master; node.master = null;
        if (master == null) dispose(node);
        return master;
    }
    synchronized void unlink(String path, boolean directory) throws Exception {
        ParcelFileDescriptor closing;
        synchronized (dataLock) {
            live(); Node node = node(path);
            if (node == root) throw failure(OsConstants.EBUSY);
            if (directory != node.directory) throw failure(directory ? OsConstants.ENOTDIR : OsConstants.EISDIR);
            if (!node.children.isEmpty()) throw failure(OsConstants.ENOTEMPTY);
            closing = detach(node);
        }
        if (closing != null) closing.close();
    }
    synchronized void rename(String from, String to) throws Exception {
        ParcelFileDescriptor closing = null;
        synchronized (dataLock) {
            live(); Node source = node(from);
            if (source == root) throw failure(OsConstants.EBUSY);
            ArrayList<String> names = parts(to); Node parent = parent(names); String name = names.get(names.size() - 1);
            for (Node ancestor = parent; ancestor != null; ancestor = ancestor.parent)
                if (ancestor == source) throw failure(OsConstants.EINVAL);
            Node previous = parent.children.get(name);
            if (previous == source) return;
            if (previous != null) {
                if (source.directory != previous.directory) throw failure(source.directory ? OsConstants.ENOTDIR : OsConstants.EISDIR);
                if (!previous.children.isEmpty()) throw failure(OsConstants.ENOTEMPTY);
                closing = detach(previous);
            }
            source.parent.children.remove(source.name); source.parent = parent; source.name = name;
            parent.children.put(name, source);
        }
        if (closing != null) closing.close();
    }
    @Override public synchronized void close() {
        ArrayList<ParcelFileDescriptor> descriptors = new ArrayList<>();
        synchronized (dataLock) {
            if (closed) return; closed = true;
            for (Node node : inodes.values()) if (node.master != null) { descriptors.add(node.master); node.master = null; }
            arena = null; logicalBytes = 0; allocated.clear(); inodes.clear(); root.children.clear();
        }
        for (ParcelFileDescriptor descriptor : descriptors) try { descriptor.close(); } catch (Exception ignored) {}
        // FUSE release callbacks may arrive after close() returns. Keep their
        // handler alive until the kernel releases the last inherited handle.
        synchronized (dataLock) { if (pendingCallbacks == 0) io.quitSafely(); }
    }
    boolean awaitClosed(long timeoutMillis) throws InterruptedException {
        synchronized (dataLock) { if (!closed) throw new IllegalStateException("workspace still active"); }
        io.join(timeoutMillis); return !io.isAlive();
    }
}
