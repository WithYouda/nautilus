package com.nautilus.pythonprobe;

import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.ParcelFileDescriptor;
import android.os.Parcelable;
import android.system.ErrnoException;
import android.system.OsConstants;

/** Private capability passed only to the isolated supervisor. Never opens host paths. */
final class ExecutionWorkspaceBridge extends Binder {
    static final String TOKEN = "nautilus.execution.workspace";
    static final int OPEN = 1, TRUNCATE = 2, MKDIR = 3, UNLINK = 4, RENAME = 5, STAT = 6;
    private final ExecutionWorkspace workspace;
    private final Runnable ready;
    ExecutionWorkspaceBridge(ExecutionWorkspace workspace, Runnable ready) { this.workspace = workspace; this.ready = ready; }

    @Override protected boolean onTransact(int code, Parcel request, Parcel reply, int parcelFlags) {
        if (code != FIRST_CALL_TRANSACTION || reply == null) return false;
        request.enforceInterface(TOKEN);
        int operation = request.readInt();
        String path = request.readString(), other = request.readString();
        long value = request.readLong(); int flags = request.readInt(), mode = request.readInt();
        long[] result = new long[]{0, -1, 0, 0, 0};
        ExecutionWorkspace.Opened opened = null;
        try {
            switch (operation) {
                case OPEN:
                    opened = workspace.open(path, flags, mode);
                    result[2] = opened.inode;
                    break;
                case TRUNCATE: workspace.truncateInode(value, flags); break;
                case MKDIR:
                    workspace.mkdir(path, mode);
                    // Fixed check hook; production execution does not use this endpoint yet.
                    if (ready != null && "/work/ready".equals(path)) ready.run();
                    break;
                case UNLINK: workspace.unlink(path, flags != 0); break;
                case RENAME: workspace.rename(path, other); break;
                case STAT:
                    long[] info = path == null ? workspace.statInode(value) : workspace.stat(path);
                    result[2] = info[0]; result[3] = (info[1] == 1 ? OsConstants.S_IFDIR : OsConstants.S_IFREG) | info[4]; result[4] = info[2]; break;
                default: result[0] = OsConstants.ENOSYS;
            }
        } catch (ErrnoException error) { result[0] = error.errno; }
        catch (Exception error) { result[0] = OsConstants.EIO; }
        reply.writeNoException(); reply.writeLongArray(result);
        reply.writeTypedObject(opened == null ? null : opened.descriptor, Parcelable.PARCELABLE_WRITE_RETURN_VALUE);
        if (opened != null) try { opened.close(); } catch (Exception ignored) {}
        return true;
    }

    static final class Client {
        private final IBinder endpoint;
        Client(IBinder endpoint) { this.endpoint = endpoint; }
        // Called only by the supervisor JNI. Returned FD ownership transfers to it.
        long[] call(int operation, String path, String other, long value, int flags, int mode) {
            Parcel request = Parcel.obtain(), reply = Parcel.obtain();
            try {
                request.writeInterfaceToken(TOKEN); request.writeInt(operation);
                request.writeString(path); request.writeString(other); request.writeLong(value);
                request.writeInt(flags); request.writeInt(mode);
                if (!endpoint.transact(FIRST_CALL_TRANSACTION, request, reply, 0)) throw new IllegalStateException();
                reply.readException(); long[] result = reply.createLongArray();
                ParcelFileDescriptor descriptor = reply.readTypedObject(ParcelFileDescriptor.CREATOR);
                if (descriptor != null) result[1] = descriptor.detachFd();
                return result;
            } catch (Exception error) { return new long[]{OsConstants.EIO, -1, 0, 0, 0}; }
            finally { request.recycle(); reply.recycle(); }
        }
    }
}
