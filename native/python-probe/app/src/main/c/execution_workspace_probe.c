/* Fixed syscall integration check. This filter is deliberately incomplete and
 * MUST NOT execute caller code. The product allowlist/worker integration follows
 * after file semantics and cross-UID IPC have been verified. */
#include <stdlib.h>
#include <stdint.h>
#include <time.h>

struct workspace_description { int source, flags, references; long inode; off_t offset; };
struct workspace_rpc { JNIEnv *env; jobject endpoint; jmethodID call; };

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
        int fd = (int)a[0];
        struct workspace_description *description = fd >= 0 && fd < 64 ? files[fd] : NULL;
        char path[4096], other[4096]; jlong returned[5] = {0};
        if (number == __NR_openat || number == __NR_mkdirat || number == __NR_unlinkat || number == __NR_renameat) {
            error = workspace_path(child, a[1], path);
            if (!error && path[0] != '/') error = EACCES; // cwd/dirfd resolution is not yet wired.
            if (!error && number == __NR_openat) {
                error = workspace_call(rpc, 1, path, NULL, 0, (int)a[2], (int)a[3], returned);
                if (!error) {
                    struct workspace_description *opened = calloc(1, sizeof(*opened));
                    if (!opened) { close((int)returned[1]); error = ENOMEM; }
                    else {
                        opened->source = (int)returned[1]; opened->flags = (int)a[2]; opened->inode = returned[2];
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
        } else if (!description) error = EBADF;
        else if (number == __NR_close) {
            workspace_drop(files, fd); response.flags = SECCOMP_USER_NOTIF_FLAG_CONTINUE;
        } else if (number == __NR_dup) {
            int assigned = workspace_inject(listener, &request, files, description, 0);
            if (assigned < 0) error = -assigned; else injected = 1;
        } else if (number == __NR_lseek) {
            off_t base = 0;
            if (a[2] == SEEK_CUR) base = description->offset;
            else if (a[2] == SEEK_END) {
                error = workspace_call(rpc, 6, NULL, NULL, description->inode, 0, 0, returned); base = returned[4];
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
    if (close(first) || close(second) || close(duplicate) || close(append) || close(other)) _exit(35);
    if (syscall(__NR_unlinkat, AT_FDCWD, "/work/nested", AT_REMOVEDIR)) _exit(36);
    if (open("/data/user/0/com.nautilus.pythonprobe/files/synthetic-private-marker", O_RDONLY) != -1 || errno != EACCES) _exit(37);
    _exit(0);
}
JNIEXPORT jstring JNICALL Java_com_nautilus_pythonprobe_NativeIsolationProbe_workspace(JNIEnv *env, jclass type, jobject endpoint, jint mode) {
    (void)type;
    if (mode < 0 || mode > 2) return NULL;
    jclass cls = (*env)->GetObjectClass(env, endpoint);
    struct workspace_rpc rpc = {.env = env, .endpoint = endpoint,
        .call = (*env)->GetMethodID(env, cls, "call", "(ILjava/lang/String;Ljava/lang/String;JII)[J")};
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
            close(pair[0]); alarm(20);
            // Fixed child receives only a channel; Binder and application handles
            // stay in the isolated Java supervisor, outside the forked execution.
            for (int fd = 0; fd < 1024; fd++) if (fd != pair[1]) close(fd);
            struct rlimit descriptors = {64,64};
            if (setrlimit(RLIMIT_NOFILE, &descriptors)) _exit(10);
            struct sock_filter rules[] = {
                BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, nr)),
                WORKSPACE_NOTIFY(__NR_openat), WORKSPACE_NOTIFY(__NR_read), WORKSPACE_NOTIFY(__NR_write),
                WORKSPACE_NOTIFY(__NR_pread64), WORKSPACE_NOTIFY(__NR_pwrite64), WORKSPACE_NOTIFY(__NR_lseek),
                WORKSPACE_NOTIFY(__NR_dup), WORKSPACE_NOTIFY(__NR_close), WORKSPACE_NOTIFY(__NR_ftruncate),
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
            workspace_child_checks(mode);
        }
        active_child = child > 0 ? child : 0;
        pthread_mutex_unlock(&guard);
        close(pair[1]);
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
            if (!failure) failure = workspace_serve(&rpc, listener, child, &requests, mode == 2 ? 2 : 15);
            if (failure) kill(child, SIGKILL);
            if (listener >= 0) close(listener);
            // Cancellation cannot target a reused PID: release ownership before reaping.
            pthread_mutex_lock(&guard); active_child = 0; pthread_mutex_unlock(&guard);
            int status = 0; while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
            child_exit = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        }
        close(pair[0]);
    }
    char json[160]; snprintf(json, sizeof(json), "{\"supervisor_errno\":%d,\"requests\":%d,\"child_exit\":%d}", failure, requests, child_exit);
    return (*env)->NewStringUTF(env, json);
}
#undef WORKSPACE_NOTIFY

JNIEXPORT void JNICALL Java_com_nautilus_pythonprobe_NativeIsolationProbe_cancelWorkspace(JNIEnv *env, jclass type) {
    Java_com_nautilus_pythonprobe_PythonWorkerService_cancel(env, type);
}
