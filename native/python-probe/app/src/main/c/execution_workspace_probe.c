/* Fixed syscall integration check. This filter is deliberately incomplete and
 * MUST NOT execute caller code. The product allowlist/worker integration follows
 * after file semantics and cross-UID IPC have been verified. */
#include <stdlib.h>
#include <stdint.h>
#include <time.h>
#include <linux/memfd.h>
#include <linux/audit.h>
#include <sched.h>

struct workspace_description { int source, flags, references, runtime; long inode; off_t offset; };
struct workspace_rpc {
    JNIEnv *env; jobject endpoint; jmethodID call;
    const char *native; char cwd[4096]; int output;
    char text[16384]; size_t text_size;
    int last_nr, last_error;
    char trace[4096]; size_t trace_size;
};
static void workspace_output(struct workspace_rpc *rpc) {
    if (rpc->output < 0) return;
    char bytes[1024]; ssize_t count;
    while ((count = read(rpc->output, bytes, sizeof(bytes))) > 0) {
        size_t keep = sizeof(rpc->text) - 1 - rpc->text_size;
        if (keep > (size_t)count) keep = count;
        memcpy(rpc->text + rpc->text_size, bytes, keep); rpc->text_size += keep;
    }
    rpc->text[rpc->text_size] = 0;
}
static int workspace_runtime(struct workspace_rpc *rpc, const char *path) {
    if (!rpc->native || !*rpc->native) return 0;
    size_t prefix = strlen(rpc->native);
    if (strncmp(path, rpc->native, prefix)) return 0;
    if (!path[prefix]) return 1;
    const char *name = path + prefix + 1;
    return path[prefix] == '/' && !strchr(name, '/') && !strncmp(name, "libnautilus_", 12)
        && strlen(name) > 3 && !strcmp(name + strlen(name) - 3, ".so");
}

static int workspace_call(struct workspace_rpc *rpc, int op, const char *path,
                          const char *other, long value, int flags, int mode, jlong result[5]) {
    JNIEnv *env = rpc->env;
    jstring p = path ? (*env)->NewStringUTF(env, path) : NULL;
    jstring q = other ? (*env)->NewStringUTF(env, other) : NULL;
    jlongArray response = (*env)->CallObjectMethod(env, rpc->endpoint, rpc->call,
        (jint)op, p, q, (jlong)value, (jint)flags, (jint)mode);
    int error = EIO;
    if (!(*env)->ExceptionCheck(env) && response && (*env)->GetArrayLength(env, response) == 5) {
        (*env)->GetLongArrayRegion(env, response, 0, 5, result); error = (int)result[0];
    }
    if ((*env)->ExceptionCheck(env)) (*env)->ExceptionClear(env);
    if (response) (*env)->DeleteLocalRef(env, response);
    if (p) (*env)->DeleteLocalRef(env, p);
    if (q) (*env)->DeleteLocalRef(env, q);
    return error;
}
static int workspace_memory(pid_t pid, uint64_t address, void *buffer, size_t size, int write_remote) {
    struct iovec local = {.iov_base = buffer, .iov_len = size};
    struct iovec remote = {.iov_base = (void *)(uintptr_t)address, .iov_len = size};
    ssize_t copied = write_remote ? process_vm_writev(pid, &local, 1, &remote, 1, 0)
                                  : process_vm_readv(pid, &local, 1, &remote, 1, 0);
    return copied == (ssize_t)size ? 0 : EFAULT;
}
static int workspace_path(pid_t pid, uint64_t address, char path[4096]) {
    // Read within each mapped page; a valid short string may end at a boundary.
    for (size_t done = 0; done < 4096;) {
        size_t count = 4096 - ((address + done) & 4095);
        if (count > 4096 - done) count = 4096 - done;
        if (workspace_memory(pid, address + done, path + done, count, 0)) return EFAULT;
        if (memchr(path + done, 0, count)) return 0;
        done += count;
    }
    return ENAMETOOLONG;
}
static int workspace_absolute(struct workspace_rpc *rpc, char path[4096]) {
    if (path[0] == '/') return 0;
    char joined[4096];
    if (snprintf(joined, sizeof(joined), "%s/%s", rpc->cwd, path) >= (int)sizeof(joined)) return ENAMETOOLONG;
    strcpy(path, joined); return 0;
}
static int workspace_stat(struct workspace_rpc *rpc, const char *path, struct workspace_description *description, struct stat *info) {
    memset(info, 0, sizeof(*info));
    if (path && workspace_runtime(rpc, path)) return stat(path, info) ? errno : 0;
    if (!path && description && description->runtime) return fstat(description->source, info) ? errno : 0;
    jlong values[5] = {0};
    int error = workspace_call(rpc, 6, path, NULL, description ? description->inode : 0, 0, 0, values);
    if (error) return error;
    info->st_dev = 0x4e41; info->st_ino = values[2]; info->st_mode = (mode_t)values[3];
    info->st_size = values[4]; info->st_nlink = 1; info->st_uid = getuid(); info->st_gid = getgid();
    info->st_blksize = 4096; info->st_blocks = (values[4] + 511) / 512;
    return 0;
}
static void workspace_drop(struct workspace_description **files, int fd) {
    struct workspace_description *description = files[fd]; files[fd] = NULL;
    if (description && --description->references == 0) { close(description->source); free(description); }
}
static int workspace_inject(int listener, struct seccomp_notif *request,
                            struct workspace_description **files, struct workspace_description *description, int cloexec) {
    struct seccomp_notif_addfd addition = {.id = request->id, .flags = SECCOMP_ADDFD_FLAG_SEND,
        .srcfd = (unsigned)description->source, .newfd_flags = cloexec ? O_CLOEXEC : 0};
    int fd = ioctl(listener, SECCOMP_IOCTL_NOTIF_ADDFD, &addition);
    if (fd < 0) return -errno;
    if (fd >= 64 || files[fd]) return -EPROTO;
    files[fd] = description; description->references++; return fd;
}
static int workspace_serve(struct workspace_rpc *rpc, int listener, pid_t child, int *requests, int timeout) {
    struct workspace_description *files[64] = {0};
    int failure = 0;
    time_t deadline = time(NULL) + timeout;
    for (;;) {
        struct pollfd ready = {.fd = listener, .events = POLLIN};
        workspace_output(rpc);
        int available = poll(&ready, 1, 100);
        if (available < 0 && errno == EINTR) continue;
        if (available < 0) { failure = errno; break; }
        if (ready.revents & POLLHUP) break;
        siginfo_t exited = {0};
        if (waitid(P_PID, child, &exited, WEXITED|WNOHANG|WNOWAIT) == 0 && exited.si_pid == child) break;
        if (time(NULL) >= deadline) { failure = ETIMEDOUT; break; }
        if (!available) continue;
        struct seccomp_notif request = {0};
        if (ioctl(listener, SECCOMP_IOCTL_NOTIF_RECV, &request)) {
            if (errno == EINTR || errno == ENOENT) continue;
            failure = errno; break;
        }
        if (request.pid != (unsigned)child) { failure = EPROTO; break; }
        (*requests)++;
        struct seccomp_notif_resp response = {.id = request.id};
        unsigned long long *a = (unsigned long long *)request.data.args;
        int number = request.data.nr, error = 0, injected = 0;
#ifdef __NR_open
        if (number == __NR_open) {
            a[3] = a[2]; a[2] = a[1]; a[1] = a[0]; a[0] = (unsigned long long)AT_FDCWD;
            number = __NR_openat;
        }
#endif
        int fd = (int)a[0];
        struct workspace_description *description = fd >= 0 && fd < 64 ? files[fd] : NULL;
        char path[4096] = {0}, other[4096]; jlong returned[5] = {0};
        if (number == __NR_newfstatat || number == __NR_fstat) {
            struct stat info;
            uint64_t destination = number == __NR_fstat ? a[1] : a[2];
            if (number == __NR_fstat) {
                if (!description && fd >= 0 && fd <= 2) response.flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
                else if (!description) error = EBADF;
                else error = workspace_stat(rpc, NULL, description, &info);
            } else {
                error = workspace_path(child, a[1], path);
                if (!error && !path[0] && (a[3] & AT_EMPTY_PATH)) {
                    if (!description && fd >= 0 && fd <= 2) response.flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
                    else if (!description) error = EBADF;
                    else error = workspace_stat(rpc, NULL, description, &info);
                } else if (!error) {
                    if (path[0] != '/' && fd != AT_FDCWD) error = EACCES;
                    else error = workspace_absolute(rpc, path);
                    if (!error) error = workspace_stat(rpc, path, NULL, &info);
                }
            }
            if (!error && !response.flags) error = workspace_memory(child, destination, &info, sizeof(info), 1);
        } else if (number == __NR_getcwd) {
            size_t size = strlen(rpc->cwd) + 1;
            if (a[1] < size) error = ERANGE;
            else { error = workspace_memory(child, a[0], rpc->cwd, size, 1); response.val = size; }
        } else if (number == __NR_chdir) {
            error = workspace_path(child, a[0], path);
            if (!error) error = workspace_absolute(rpc, path);
            struct stat info;
            if (!error) error = workspace_stat(rpc, path, NULL, &info);
            if (!error && !S_ISDIR(info.st_mode)) error = ENOTDIR;
            if (!error) strcpy(rpc->cwd, path);
        } else if (number == __NR_readlinkat) error = ENOENT;
#ifdef __NR_readlink
        else if (number == __NR_readlink) error = ENOENT;
#endif
#ifdef __NR_unlink
        else if (number == __NR_unlink) {
            error = workspace_path(child, a[0], path);
            if (!error) error = workspace_absolute(rpc, path);
            if (!error) error = workspace_call(rpc, 4, path, NULL, 0, 0, 0, returned);
        }
#endif
        else if (number == __NR_openat || number == __NR_mkdirat || number == __NR_unlinkat || number == __NR_renameat) {
            error = workspace_path(child, a[1], path);
            if (!error && path[0] != '/' && fd != AT_FDCWD) error = EACCES;
            if (!error) error = workspace_absolute(rpc, path);
            if (!error && number == __NR_openat) {
                int runtime = workspace_runtime(rpc, path);
                if (runtime) {
                    if ((a[2] & O_ACCMODE) != O_RDONLY || (a[2] & (O_CREAT|O_TRUNC|O_APPEND))) error = EACCES;
                    else {
                        returned[1] = open(path, O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
                        if (returned[1] < 0) error = errno;
                    }
                } else error = workspace_call(rpc, 1, path, NULL, 0, (int)a[2], (int)a[3], returned);
                if (!error) {
                    struct workspace_description *opened = calloc(1, sizeof(*opened));
                    if (!opened) { close((int)returned[1]); error = ENOMEM; }
                    else {
                        opened->source = (int)returned[1]; opened->flags = (int)a[2]; opened->inode = returned[2]; opened->runtime = runtime;
                        int assigned = workspace_inject(listener, &request, files, opened, (opened->flags & O_CLOEXEC) != 0);
                        if (assigned < 0) { close(opened->source); free(opened); error = -assigned; }
                        else injected = 1;
                    }
                }
            } else if (!error && number == __NR_mkdirat)
                error = workspace_call(rpc, 3, path, NULL, 0, 0, (int)a[2], returned);
            else if (!error && number == __NR_unlinkat) {
                if (a[2] != 0 && a[2] != AT_REMOVEDIR) error = EINVAL;
                else error = workspace_call(rpc, 4, path, NULL, 0, a[2] == AT_REMOVEDIR, 0, returned);
            } else if (!error && number == __NR_renameat) {
                error = workspace_path(child, a[3], other);
                if (!error && other[0] != '/') error = EACCES;
                if (!error) error = workspace_call(rpc, 5, path, other, 0, 0, 0, returned);
            }
        } else if (!description && fd >= 0 && fd <= 2 && (number == __NR_read || number == __NR_write || number == __NR_close)) {
            response.flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
        } else if (!description && number == __NR_fcntl && fd >= 0 && fd <= 2) {
            response.flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
        } else if (!description) error = EBADF;
        else if (number == __NR_fcntl) {
            int command = (int)a[1];
            if (command == F_DUPFD || command == F_DUPFD_CLOEXEC) {
                if (a[2] != 0) error = EOPNOTSUPP; // Nonzero placement is not wired in this check yet.
                else {
                    int assigned = workspace_inject(listener,&request,files,description,command == F_DUPFD_CLOEXEC);
                    if (assigned < 0) error = -assigned; else injected = 1;
                }
            } else if (command == F_GETFL) response.val = description->flags & ~(O_CLOEXEC|O_CREAT|O_EXCL|O_TRUNC|O_NOCTTY);
            else if (command == F_SETLK || command == F_SETLKW || command == F_GETLK) {
                struct flock lock = {0};
                error = workspace_memory(child, a[2], &lock, sizeof(lock), 0);
                int access = description->flags & O_ACCMODE;
                if (!error && command != F_GETLK && ((lock.l_type == F_RDLCK && access == O_WRONLY)
                    || (lock.l_type == F_WRLCK && access == O_RDONLY))) error = EBADF;
                struct flock original = lock;
                if (!error && lock.l_whence != SEEK_SET) {
                    off_t base = 0;
                    if (lock.l_whence == SEEK_CUR) base = description->offset;
                    else if (lock.l_whence == SEEK_END) {
                        struct stat info; error = workspace_stat(rpc,NULL,description,&info); base = info.st_size;
                    } else error = EINVAL;
                    if (!error && __builtin_add_overflow(base,lock.l_start,&lock.l_start)) error = EOVERFLOW;
                    lock.l_whence = SEEK_SET;
                }
                if (!error) {
                    if (description->runtime) {
                        error = EOPNOTSUPP;
                    } else {
                        // POSIX record locks are owned by a process, not an open
                        // description. This private workspace has exactly one
                        // execution process: fork/vfork/non-thread clone are
                        // denied below, and no file is shared with another job.
                        // Consequently there is no other owner to conflict with.
                        // OFD locks are a different API and are not emulated here.
                        struct stat info; error = workspace_stat(rpc,NULL,description,&info);
                        if (!error && !S_ISREG(info.st_mode)) error = EBADF;
                        if (!error && lock.l_type != F_RDLCK && lock.l_type != F_WRLCK && lock.l_type != F_UNLCK) error = EINVAL;
                        if (!error && command == F_GETLK && lock.l_type == F_UNLCK) error = EINVAL;
                        off_t edge;
                        if (!error && (lock.l_start < 0 || (lock.l_len < 0 &&
                            (__builtin_add_overflow(lock.l_start,lock.l_len,&edge) || edge < 0)))) error = EINVAL;
                        if (!error && lock.l_len > 0 && __builtin_add_overflow(lock.l_start,lock.l_len-1,&edge)) error = EOVERFLOW;
                        if (!error && command == F_GETLK) lock.l_type = F_UNLCK;
                    }
                }
                if (!error && command == F_GETLK) {
                    if (lock.l_type == F_UNLCK) { original.l_type = F_UNLCK; lock = original; }
                    error = workspace_memory(child, a[2], &lock, sizeof(lock), 1);
                }
            } else if (command == F_GETFD || command == F_SETFD) response.flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
            else error = EOPNOTSUPP;
        } else if (number == __NR_close) {
            workspace_drop(files, fd); response.flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
        } else if (number == __NR_dup) {
            int assigned = workspace_inject(listener, &request, files, description, 0);
            if (assigned < 0) error = -assigned; else injected = 1;
        } else if (number == __NR_lseek) {
            off_t base = 0;
            if (a[2] == SEEK_CUR) base = description->offset;
            else if (a[2] == SEEK_END) {
                struct stat info;
                error = workspace_stat(rpc, NULL, description, &info); base = info.st_size;
            } else if (a[2] != SEEK_SET) error = EINVAL;
            off_t requested = (off_t)a[1];
            if (!error && ((requested > 0 && base > INT64_MAX - requested) || (requested < 0 && requested < -base))) error = EINVAL;
            if (!error) response.val = description->offset = base + requested;
        } else if (number == __NR_ftruncate) {
            if ((description->flags & O_ACCMODE) == O_RDONLY) error = EBADF;
            else if ((long long)a[1] < 0 || a[1] > INT_MAX) error = EFBIG;
            else error = workspace_call(rpc, 2, NULL, NULL, description->inode, (int)a[1], 0, returned);
        } else {
            int write_op = number == __NR_write || number == __NR_pwrite64;
            int positional = number == __NR_pread64 || number == __NR_pwrite64;
            int access = description->flags & O_ACCMODE;
            if ((write_op && access == O_RDONLY) || (!write_op && access == O_WRONLY)) error = EBADF;
            size_t size = a[2] > 65536 ? 65536 : (size_t)a[2];
            char bytes[65536]; off_t position = positional ? (off_t)a[3] : description->offset;
            if (position < 0) error = EINVAL;
            if (!error && write_op && (description->flags & O_APPEND)) {
                error = workspace_call(rpc, 6, NULL, NULL, description->inode, 0, 0, returned); position = returned[4];
            }
            if (!error && write_op) error = workspace_memory(child, a[1], bytes, size, 0);
            if (!error && ioctl(listener, SECCOMP_IOCTL_NOTIF_ID_VALID, &request.id)) error = ECANCELED;
            if (!error) {
                ssize_t count = write_op ? pwrite(description->source, bytes, size, position)
                                         : pread(description->source, bytes, size, position);
                if (count < 0) error = errno;
                else {
                    if (!write_op) error = workspace_memory(child, a[1], bytes, (size_t)count, 1);
                    if (!error) { response.val = count; if (!positional) description->offset = position + count; }
                }
            }
        }
        if (error) { rpc->last_nr = number; rpc->last_error = error; }
        if ((number == __NR_openat && (error || !strncmp(path, "/work", 5))) || (number == __NR_fcntl && error)) {
            if (rpc->trace_size > sizeof(rpc->trace) - 600) rpc->trace_size = 0;
            rpc->trace_size += (size_t)snprintf(rpc->trace + rpc->trace_size, sizeof(rpc->trace) - rpc->trace_size,
                "syscall=%d option=%llu errno=%d path=%.400s\n", number, number == __NR_openat ? a[2] : a[1], error, path);
        }
        if (!injected) {
            response.error = -error;
            if (ioctl(listener, SECCOMP_IOCTL_NOTIF_SEND, &response) && errno != ENOENT) { failure = errno; break; }
        }
    }
    // Stop the child before releasing the last host-side descriptor on errors.
    if (failure) kill(child, SIGKILL);
    for (int fd = 0; fd < 64; fd++) if (files[fd]) workspace_drop(files, fd);
    return failure;
}
#define WORKSPACE_NOTIFY(n) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, n, 0, 1), BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_USER_NOTIF)
static void workspace_child_checks(int mode) {
    if (syscall(__NR_mkdirat, AT_FDCWD, "/work/nested", 0700)) _exit(20);
    int first = open("/work/nested/file", O_RDWR|O_CREAT, 0600);
    if (first < 0 || write(first, "abcdef", 6) != 6) _exit(21);
    if (mode) {
        if (syscall(__NR_unlinkat, AT_FDCWD, "/work/nested/file", 0)
            || syscall(__NR_mkdirat, AT_FDCWD, "/work/ready", 0700)) _exit(38);
        for (;;) pause();
    }
    int second = open("/work/nested/file", O_RDONLY|O_CLOEXEC);
    char data[8] = {0};
    if (second < 0 || read(second, data, 2) != 2 || memcmp(data, "ab", 2)) _exit(22);
    if (lseek(first, 0, SEEK_CUR) != 6 || lseek(second, 0, SEEK_CUR) != 2) _exit(23);
    int duplicate = dup(second);
    if (duplicate < 0 || fcntl(second, F_GETFD) != FD_CLOEXEC || fcntl(duplicate, F_GETFD) != 0
        || read(duplicate, data, 2) != 2 || memcmp(data, "cd", 2)
        || lseek(second, 0, SEEK_CUR) != 4) _exit(24);
    if (pwrite(second, "X", 1, 0) != -1 || errno != EBADF) _exit(25);
    if (ftruncate(second, 0) != -1 || errno != EBADF) _exit(26);
    int append = open("/work/nested/file", O_WRONLY|O_APPEND);
    if (append < 0 || write(append, "g", 1) != 1 || pread(first, data, 1, 6) != 1 || data[0] != 'g') _exit(27);
    if (pread(append, data, 1, 0) != -1 || errno != EBADF) _exit(28);
    if (ftruncate(first, 3) || lseek(first, 0, SEEK_END) != 3) _exit(29);
    if (syscall(__NR_renameat, AT_FDCWD, "/work/nested/file", AT_FDCWD, "/work/moved")) _exit(30);
    if (syscall(__NR_unlinkat, AT_FDCWD, "/work/moved", 0)) _exit(31);
    if (pread(first, data, 3, 0) != 3 || memcmp(data, "abc", 3)) _exit(32);
    if (ftruncate(first, 8192) || lseek(first, 0, SEEK_END) != 8192) _exit(33);
    int other = open("/work/other", O_RDWR|O_CREAT, 0600);
    if (other < 0 || write(other, "X", 1) != -1 || errno != ENOSPC) _exit(34);
    struct flock lock = {.l_type=F_RDLCK,.l_whence=SEEK_SET,.l_start=0,.l_len=1};
    if (fcntl(first,F_SETLK,&lock)) _exit(39);
    if (fcntl(first,F_GETLK,&lock) || lock.l_type != F_UNLCK) _exit(40);
    lock.l_type = F_WRLCK;
    if (fcntl(second,F_SETLK,&lock) != -1 || errno != EBADF) _exit(41);
    lock.l_type = F_RDLCK; lock.l_start = -1;
    if (fcntl(first,F_SETLK,&lock) != -1 || errno != EINVAL) _exit(42);
    lock.l_start = 0;
    if (fcntl(first,F_OFD_GETLK,&lock) != -1 || errno != EOPNOTSUPP) _exit(43);
    int copied = fcntl(first,F_DUPFD_CLOEXEC,0);
    if (copied < 0 || fcntl(copied,F_GETFD) != FD_CLOEXEC || lseek(copied,0,SEEK_CUR) != lseek(first,0,SEEK_CUR) || close(copied)) _exit(44);
    if (close(first) || close(second) || close(duplicate) || close(append) || close(other)) _exit(35);
    if (syscall(__NR_unlinkat, AT_FDCWD, "/work/nested", AT_REMOVEDIR)) _exit(36);
    if (open("/data/user/0/com.nautilus.pythonprobe/files/synthetic-private-marker", O_RDONLY) != -1 || errno != EACCES) _exit(37);
    _exit(0);
}
JNIEXPORT jstring JNICALL Java_com_nautilus_pythonprobe_NativeIsolationProbe_workspace(JNIEnv *env, jclass type, jobject endpoint, jint mode, jstring directory) {
    (void)type;
    if (mode < 0 || mode > 3) return NULL;
    jclass cls = (*env)->GetObjectClass(env, endpoint);
    struct workspace_rpc rpc = {.env = env, .endpoint = endpoint,
        .call = (*env)->GetMethodID(env, cls, "call", "(ILjava/lang/String;Ljava/lang/String;JII)[J")};
    char native[4096] = {0};
    const char *provided = (*env)->GetStringUTFChars(env, directory, NULL);
    if (!provided) return NULL;
    snprintf(native, sizeof(native), "%s", provided);
    (*env)->ReleaseStringUTFChars(env, directory, provided);
    rpc.native = mode == 3 ? native : NULL; strcpy(rpc.cwd, "/work"); rpc.output = -1;
    int output[2] = {-1,-1};
    if (mode == 3 && pipe2(output, O_CLOEXEC|O_NONBLOCK)) return NULL;
    rpc.output = output[0];
    int pair[2], listener = -1, failure = 0, requests = 0, child_exit = -1;
    pid_t child = -1;
    if (!rpc.call) return NULL;
    if (socketpair(AF_UNIX, SOCK_SEQPACKET|SOCK_CLOEXEC, 0, pair)) failure = errno;
    else {
        pid_t parent = getpid();
        pthread_mutex_lock(&guard);
        child = fork();
        if (child == 0) {
            if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent || setsid() < 0) _exit(14);
            close(pair[0]); alarm(mode == 3 ? 60 : 20);
            if (mode == 3) {
                int input = open("/dev/null", O_RDONLY|O_CLOEXEC);
                if (input < 0 || dup2(input, 0) < 0 || dup2(output[1], 1) < 0 || dup2(output[1], 2) < 0) _exit(15);
            }
            // Fixed child receives only a channel; Binder and application handles
            // stay in the isolated Java supervisor, outside the forked execution.
            for (int fd = 0; fd < 1024; fd++) if (fd != pair[1] && !(mode == 3 && fd <= 2)) close(fd);
            struct rlimit descriptors = {64,64};
            if (setrlimit(RLIMIT_NOFILE, &descriptors)) _exit(10);
            struct sock_filter rules[] = {
                BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, arch)),
#if defined(__aarch64__)
                BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, AUDIT_ARCH_AARCH64, 1, 0),
#else
                BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, AUDIT_ARCH_X86_64, 1, 0),
#endif
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_KILL_PROCESS),
                BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, nr)),
#if defined(__x86_64__)
                BPF_JUMP(BPF_JMP|BPF_JGE|BPF_K, 0x40000000, 0, 1),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_KILL_PROCESS),
#endif
#ifdef __NR_fork
                BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_fork, 0, 1),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|EPERM),
#endif
#ifdef __NR_vfork
                BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_vfork, 0, 1),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|EPERM),
#endif
#ifdef __NR_clone3
                BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_clone3, 0, 1),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|ENOSYS),
#endif
                BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_clone, 0, 3),
                BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, args[0])),
                BPF_JUMP(BPF_JMP|BPF_JSET|BPF_K, CLONE_THREAD, 1, 0),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|EPERM),
                BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, nr)),
                WORKSPACE_NOTIFY(__NR_openat), WORKSPACE_NOTIFY(__NR_read), WORKSPACE_NOTIFY(__NR_write),
                WORKSPACE_NOTIFY(__NR_pread64), WORKSPACE_NOTIFY(__NR_pwrite64), WORKSPACE_NOTIFY(__NR_lseek),
                WORKSPACE_NOTIFY(__NR_dup), WORKSPACE_NOTIFY(__NR_close), WORKSPACE_NOTIFY(__NR_ftruncate),
#ifdef __NR_open
                WORKSPACE_NOTIFY(__NR_open),
#endif
                WORKSPACE_NOTIFY(__NR_newfstatat), WORKSPACE_NOTIFY(__NR_fstat),
                WORKSPACE_NOTIFY(__NR_fcntl), WORKSPACE_NOTIFY(__NR_getcwd), WORKSPACE_NOTIFY(__NR_chdir), WORKSPACE_NOTIFY(__NR_readlinkat),
#ifdef __NR_readlink
                WORKSPACE_NOTIFY(__NR_readlink),
#endif
#ifdef __NR_unlink
                WORKSPACE_NOTIFY(__NR_unlink),
#endif
                WORKSPACE_NOTIFY(__NR_mkdirat), WORKSPACE_NOTIFY(__NR_unlinkat), WORKSPACE_NOTIFY(__NR_renameat),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ALLOW)
            };
            struct sock_fprog filter = {.len = sizeof(rules)/sizeof(rules[0]), .filter = rules};
            if (prctl(PR_SET_DUMPABLE, 1, 0, 0, 0) || prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) _exit(11);
            int active = syscall(__NR_seccomp, SECCOMP_SET_MODE_FILTER, SECCOMP_FILTER_FLAG_NEW_LISTENER, &filter);
            if (active < 0) _exit(12);
            int value = 0;
            struct iovec payload = {.iov_base = &value, .iov_len = sizeof(value)};
            union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(int))]; } control = {0};
            struct msghdr message = {.msg_iov = &payload, .msg_iovlen = 1, .msg_control = control.bytes, .msg_controllen = sizeof(control.bytes)};
            struct cmsghdr *rights = CMSG_FIRSTHDR(&message);
            rights->cmsg_level = SOL_SOCKET; rights->cmsg_type = SCM_RIGHTS; rights->cmsg_len = CMSG_LEN(sizeof(int));
            memcpy(CMSG_DATA(rights), &active, sizeof(active));
            if (sendmsg(pair[1], &message, 0) != sizeof(value)) _exit(13);
            // close is mediated; bootstrap handles are deliberately left open
            // until child exit, and cannot be used as workspace descriptors.
            if (mode == 3) {
                // Bionic's fork path uses clone; Android may kill legacy fork
                // before our errno rule. Check the usable creation path here.
                if (syscall(__NR_clone, SIGCHLD, 0, 0, 0, 0) >= 0 || errno != EPERM) _exit(18);
                char loader[4096], worker[4096], bundle[4096], library[4128], pythonpath[4128], home[4128], preload[4128];
                snprintf(loader, sizeof(loader), "%s/libnautilus_musl.so", native);
                snprintf(worker, sizeof(worker), "%s/libnautilus_musl_python.so", native);
                snprintf(bundle, sizeof(bundle), "%s/libnautilus_musl_data.so", native);
                snprintf(library, sizeof(library), "LD_LIBRARY_PATH=%s", native);
                snprintf(pythonpath, sizeof(pythonpath), "PYTHONPATH=%s", bundle);
                snprintf(home, sizeof(home), "PYTHONHOME=%s", native);
                snprintf(preload, sizeof(preload), "LD_PRELOAD=%s/libnautilus_musl_diagnostics.so", native);
                char *code =
                    "import sys,os,json,importlib.machinery,zipfile,resource\n"
                    "bundle,directory=sys.argv[1:];sys.path[:]=[bundle]\n"
                    "with zipfile.ZipFile(bundle) as z: modules=json.loads(z.read('_nautilus_native_modules.json'))\n"
                    "class NativeModules:\n"
                    " def find_spec(self, fullname, path=None, target=None):\n"
                    "  filename=modules.get(fullname)\n"
                    "  if filename:\n"
                    "   loader=importlib.machinery.ExtensionFileLoader(fullname,directory+'/'+filename)\n"
                    "   return importlib.machinery.ModuleSpec(fullname,loader,origin=loader.path)\n"
                    "sys.meta_path.insert(0,NativeModules());os.chdir('/work')\n"
                    "with open('data.csv','w') as f:f.write('a,b\\n1,2\\n3,4\\n')\n"
                    "import numpy as np\n"
                    "array=np.memmap('/work/array.bin',dtype='int32',mode='w+',shape=(8,));array[:]=np.arange(8);array.flush();del array\n"
                    "mapped=np.memmap('/work/array.bin',dtype='int32',mode='r',shape=(8,));assert int(mapped.sum())==28;del mapped\n"
                    "import sqlite3\n"
                    "db=sqlite3.connect('/work/data.sqlite3');db.execute('create table t (n integer)');db.execute('insert into t values (42)');db.commit();db.close()\n"
                    "db=sqlite3.connect('/work/data.sqlite3');answer=db.execute('select n from t').fetchone()[0];db.close();assert answer==42\n"
                    "import pandas as pd\n"
                    "value=int(pd.read_csv('/work/data.csv')['b'].sum());assert value==6\n"
                    "print(json.dumps({'native_files':True,'memmap_sum':28,'sqlite_value':answer,'csv_sum':value,'memory_limit':resource.getrlimit(resource.RLIMIT_AS)[0]}))\n";
                char *arguments[] = {loader,worker,"-S","-P","-c",code,bundle,native,NULL};
                char *environment[] = {library,pythonpath,home,preload,"LANG=C.UTF-8","LC_ALL=C.UTF-8","HOME=/work","OPENBLAS_NUM_THREADS=1","OMP_NUM_THREADS=1",NULL};
                struct rlimit address = {512UL*1024*1024,512UL*1024*1024}, cpu = {45,45}, zero = {0,0};
                if (setrlimit(RLIMIT_AS,&address)||setrlimit(RLIMIT_CPU,&cpu)||setrlimit(RLIMIT_CORE,&zero)) _exit(16);
                execve(loader,arguments,environment); _exit(17);
            }
            workspace_child_checks(mode);
        }
        active_child = child > 0 ? child : 0;
        pthread_mutex_unlock(&guard);
        close(pair[1]);
        if (output[1] >= 0) { close(output[1]); output[1] = -1; }
        if (child < 0) failure = errno;
        else {
            struct pollfd ready = {.fd = pair[0], .events = POLLIN};
            if (poll(&ready, 1, 5000) <= 0) failure = ETIMEDOUT;
            else {
                int value = 0;
                struct iovec payload = {.iov_base = &value, .iov_len = sizeof(value)};
                union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(int))]; } control = {0};
                struct msghdr message = {.msg_iov = &payload, .msg_iovlen = 1, .msg_control = control.bytes, .msg_controllen = sizeof(control.bytes)};
                if (recvmsg(pair[0], &message, 0) != sizeof(value)) failure = EIO;
                else {
                    struct cmsghdr *rights = CMSG_FIRSTHDR(&message);
                    if (!rights || rights->cmsg_level != SOL_SOCKET || rights->cmsg_type != SCM_RIGHTS || rights->cmsg_len != CMSG_LEN(sizeof(int))) failure = EPROTO;
                    else memcpy(&listener, CMSG_DATA(rights), sizeof(listener));
                }
            }
            if (!failure) failure = workspace_serve(&rpc, listener, child, &requests, mode == 2 ? 2 : mode == 3 ? 55 : 15);
            if (failure) kill(child, SIGKILL);
            if (listener >= 0) close(listener);
            // Cancellation cannot target a reused PID: release ownership before reaping.
            pthread_mutex_lock(&guard); active_child = 0; pthread_mutex_unlock(&guard);
            int status = 0; while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
            child_exit = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        }
        close(pair[0]);
    }
    workspace_output(&rpc);
    if (child_exit != 0 && rpc.trace_size) {
        size_t keep = sizeof(rpc.text) - 1 - rpc.text_size;
        if (keep > rpc.trace_size) keep = rpc.trace_size;
        memcpy(rpc.text + rpc.text_size, rpc.trace, keep); rpc.text_size += keep; rpc.text[rpc.text_size] = 0;
    }
    if (output[0] >= 0) close(output[0]);
    if (output[1] >= 0) close(output[1]);
    char json[32768];
    size_t used = (size_t)snprintf(json, sizeof(json), "{\"supervisor_errno\":%d,\"requests\":%d,\"child_exit\":%d,\"last_syscall\":%d,\"last_errno\":%d,\"output\":\"", failure, requests, child_exit, rpc.last_nr, rpc.last_error);
    for (size_t i = 0; i < rpc.text_size && used + 8 < sizeof(json); i++) {
        unsigned char c = (unsigned char)rpc.text[i];
        if (c == '"' || c == '\\') { json[used++] = '\\'; json[used++] = c; }
        else if (c < 32) used += (size_t)snprintf(json + used, sizeof(json) - used, "\\u%04x", c);
        else json[used++] = c;
    }
    json[used++] = '"'; json[used++] = '}'; json[used] = 0;
    return (*env)->NewStringUTF(env, json);
}
#undef WORKSPACE_NOTIFY

JNIEXPORT void JNICALL Java_com_nautilus_pythonprobe_NativeIsolationProbe_cancelWorkspace(JNIEnv *env, jclass type) {
    Java_com_nautilus_pythonprobe_PythonWorkerService_cancel(env, type);
}

JNIEXPORT jstring JNICALL Java_com_nautilus_pythonprobe_ExecutionWorkspaceProbe_checkLocks(JNIEnv *env, jclass type, jint proxy) {
    (void)type;
    int fd = syscall(__NR_memfd_create,"nautilus-lock-diagnostic",MFD_CLOEXEC|MFD_ALLOW_SEALING);
    int create_error = fd < 0 ? errno : 0, seal_error = -1, lock_error = -1, proxy_error = -1, flags = -1;
    struct flock lock = {.l_type=F_RDLCK,.l_whence=SEEK_SET,.l_start=1073741824,.l_len=1};
    proxy_error = fcntl(proxy,F_SETLK,&lock) < 0 ? errno : 0;
    if (fd >= 0) {
        flags = fcntl(fd,F_GETFL);
        seal_error = fcntl(fd,F_ADD_SEALS,F_SEAL_SEAL|F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK) < 0 ? errno : 0;
        lock_error = fcntl(fd,F_SETLK,&lock) < 0 ? errno : 0;
        close(fd);
    }
    char json[256]; snprintf(json,sizeof(json),"{\"create_errno\":%d,\"seal_errno\":%d,\"lock_errno\":%d,\"proxy_lock_errno\":%d,\"flags\":%d}",create_error,seal_error,lock_error,proxy_error,flags);
    return (*env)->NewStringUTF(env,json);
}
