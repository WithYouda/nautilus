#define _GNU_SOURCE
#include <jni.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <sys/uio.h>
#include <linux/seccomp.h>
#include <linux/filter.h>
#include <poll.h>
#include <stddef.h>
#include <linux/stat.h>

JNIEXPORT jint JNICALL Java_com_nautilus_pythonprobe_ExecutionWorkspace_refreshProxy(JNIEnv *env, jclass type, jint fd) {
    (void)env; (void)type;
    struct statx information = {0};
    // AppFuse caches size attributes. A host-side resize must explicitly ask
    // the kernel to refresh them, including for already duplicated handles.
    return syscall(__NR_statx, fd, "", AT_EMPTY_PATH|AT_STATX_FORCE_SYNC,
                   STATX_SIZE|STATX_MODE, &information) < 0 ? errno : 0;
}

/* Probe only. Changes the synthetic backing length from a trusted Java
 * callback while retaining the same kernel descriptor and mapping. */
JNIEXPORT jstring JNICALL Java_com_nautilus_pythonprobe_ProxyFileResizeProbe_checkNative(JNIEnv *env, jclass type, jint fd, jobject state) {
    (void)type;
    jclass cls = (*env)->GetObjectClass(env, state);
    jmethodID resize = (*env)->GetMethodID(env, cls, "resize", "(J)V");
    jmethodID at = (*env)->GetMethodID(env, cls, "at", "(I)I");
    if (!resize || !at) return NULL;
    struct stat initial = {0}, shrunk = {0}, grown = {0};
    int written = pwrite(fd, "abcdef", 6, 0) == 6;
    int initial_ok = fstat(fd, &initial) == 0;
    unsigned char *mapping = mmap(NULL, 4096, PROT_READ|PROT_WRITE, MAP_SHARED, fd, 0);
    int map_error = mapping == MAP_FAILED ? errno : 0;
    int before = map_error ? -1 : mapping[3];
    (*env)->CallVoidMethod(env, state, resize, (jlong)3);
    int shrink_ok = fstat(fd, &shrunk) == 0;
    char bytes[6] = {0};
    ssize_t count = pread(fd, bytes, sizeof(bytes), 0);
    int tail = map_error ? -1 : mapping[3];
    (*env)->CallVoidMethod(env, state, resize, (jlong)4096);
    int grow_ok = fstat(fd, &grown) == 0;
    char zeros[3] = {1,1,1};
    int cleared = pread(fd, zeros, sizeof(zeros), 3) == 3 && zeros[0] == 0 && zeros[1] == 0 && zeros[2] == 0;
    int sync_error = -1, backing = -1;
    if (!map_error) {
        mapping[1000] = 'z';
        sync_error = msync(mapping, 4096, MS_SYNC) < 0 ? errno : 0;
        backing = (*env)->CallIntMethod(env, state, at, (jint)1000);
        munmap(mapping, 4096);
    }
    char json[512];
    snprintf(json, sizeof(json), "{\"write_ok\":%s,\"initial_size\":%lld,\"shrink_size\":%lld,\"shrink_read_count\":%lld,\"mmap_errno\":%d,\"mapped_tail_before\":%d,\"mapped_tail_after\":%d,\"grow_size\":%lld,\"grown_tail_zero\":%s,\"msync_errno\":%d,\"backing_mapped_byte\":%d}",
        written ? "true" : "false", initial_ok ? (long long)initial.st_size : -1LL,
        shrink_ok ? (long long)shrunk.st_size : -1LL, (long long)count, map_error, before, tail,
        grow_ok ? (long long)grown.st_size : -1LL, cleared ? "true" : "false", sync_error, backing);
    return (*env)->NewStringUTF(env, json);
}

/* A separate fixed child asks for one synthetic path. The supervising process
 * injects only the supplied proxy descriptor; it never opens a caller path. */
JNIEXPORT jstring JNICALL Java_com_nautilus_pythonprobe_NativeIsolationProbe_proxyOpen(JNIEnv *env, jclass type, jint source) {
    (void)type;
    int pair[2], channel_error = 0, listener_error = 0, notification_error = 0, path_error = 0, addfd_error = 0;
    int listener = -1, requests = 0, child_exit = -1;
    pid_t child = -1;
    if (socketpair(AF_UNIX, SOCK_SEQPACKET|SOCK_CLOEXEC, 0, pair) < 0) channel_error = errno;
    else {
        child = fork();
        if (child == 0) {
            close(pair[0]); alarm(5);
            struct sock_filter rules[] = {
                BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, nr)),
                BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_openat, 0, 1),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_USER_NOTIF),
                BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ALLOW)
            };
            struct sock_fprog filter = {.len = 4, .filter = rules};
            prctl(PR_SET_DUMPABLE, 1, 0, 0, 0);
            int fd = prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0 ? -1 :
                syscall(__NR_seccomp, SECCOMP_SET_MODE_FILTER, SECCOMP_FILTER_FLAG_NEW_LISTENER, &filter);
            int failure = fd < 0 ? errno : 0;
            struct iovec payload = {.iov_base = &failure, .iov_len = sizeof(failure)};
            union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(int))]; } ancillary = {0};
            struct msghdr message = {.msg_iov = &payload, .msg_iovlen = 1};
            if (fd >= 0) {
                message.msg_control = ancillary.bytes; message.msg_controllen = sizeof(ancillary.bytes);
                struct cmsghdr *rights = CMSG_FIRSTHDR(&message);
                rights->cmsg_level = SOL_SOCKET; rights->cmsg_type = SCM_RIGHTS; rights->cmsg_len = CMSG_LEN(sizeof(int));
                memcpy(CMSG_DATA(rights), &fd, sizeof(fd));
            }
            if (sendmsg(pair[1], &message, 0) != sizeof(failure) || fd < 0) _exit(10);
            close(fd); close(pair[1]); close(source);
            int file = open("/work/check.bin", O_RDWR);
            if (file < 0) _exit(11);
            char actual[5] = {0};
            int correct = pwrite(file, "hello", 5, 0) == 5 && pread(file, actual, 5, 0) == 5 && !memcmp(actual, "hello", 5);
            int bounded = pwrite(file, "x", 1, 4096) < 0 && errno == ENOSPC;
            close(file);
            int absent = open("/work/not-granted.bin", O_RDONLY);
            int denied = absent < 0 && errno == ENOENT;
            if (absent >= 0) close(absent);
            _exit(correct && bounded && denied ? 0 : 12);
        }
        close(pair[1]);
        if (child < 0) channel_error = errno;
        else {
            struct pollfd ready = {.fd = pair[0], .events = POLLIN};
            if (poll(&ready, 1, 5000) <= 0) channel_error = ETIMEDOUT;
            else {
                struct iovec payload = {.iov_base = &listener_error, .iov_len = sizeof(listener_error)};
                union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(int))]; } ancillary = {0};
                struct msghdr message = {.msg_iov = &payload, .msg_iovlen = 1, .msg_control = ancillary.bytes, .msg_controllen = sizeof(ancillary.bytes)};
                if (recvmsg(pair[0], &message, 0) != sizeof(listener_error)) channel_error = EIO;
                else {
                    struct cmsghdr *rights = CMSG_FIRSTHDR(&message);
                    if (rights && rights->cmsg_level == SOL_SOCKET && rights->cmsg_type == SCM_RIGHTS && rights->cmsg_len == CMSG_LEN(sizeof(int)))
                        memcpy(&listener, CMSG_DATA(rights), sizeof(listener));
                    else if (!listener_error) channel_error = EPROTO;
                }
            }
            while (listener >= 0 && requests < 2) {
                struct pollfd ready = {.fd = listener, .events = POLLIN};
                if (poll(&ready, 1, 5000) <= 0) { notification_error = ETIMEDOUT; break; }
                struct seccomp_notif request = {0};
                if (ioctl(listener, SECCOMP_IOCTL_NOTIF_RECV, &request)) { notification_error = errno; break; }
                char path[64] = {0};
                struct iovec local = {.iov_base = path, .iov_len = sizeof(path)};
                struct iovec remote = {.iov_base = (void *)(uintptr_t)request.data.args[1], .iov_len = sizeof(path)};
                ssize_t copied = process_vm_readv(child, &local, 1, &remote, 1, 0);
                if (copied <= 0 || !memchr(path, 0, copied)) { path_error = copied < 0 ? errno : EINVAL; break; }
                requests++;
                if (!strcmp(path, "/work/check.bin")) {
                    struct seccomp_notif_addfd addition = {.id = request.id, .flags = SECCOMP_ADDFD_FLAG_SEND, .srcfd = (unsigned)source};
                    if (ioctl(listener, SECCOMP_IOCTL_NOTIF_ADDFD, &addition) < 0) { addfd_error = errno; break; }
                } else {
                    struct seccomp_notif_resp response = {.id = request.id, .error = -ENOENT};
                    if (ioctl(listener, SECCOMP_IOCTL_NOTIF_SEND, &response)) { notification_error = errno; break; }
                }
            }
            if (listener >= 0) close(listener);
            if (channel_error || listener_error || notification_error || path_error || addfd_error) kill(child, SIGKILL);
            int status = 0; while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
            child_exit = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        }
        close(pair[0]);
    }
    char json[384];
    snprintf(json, sizeof(json), "{\"channel_errno\":%d,\"listener_errno\":%d,\"notification_errno\":%d,\"path_errno\":%d,\"addfd_errno\":%d,\"requests\":%d,\"child_exit\":%d}",
        channel_error, listener_error, notification_error, path_error, addfd_error, requests, child_exit);
    return (*env)->NewStringUTF(env, json);
}

/* Fixed capability check: the descriptor refers only to a 4KiB synthetic
 * Android proxy file. No paths or user-supplied programs are accepted. */
JNIEXPORT jstring JNICALL Java_com_nautilus_pythonprobe_NativeIsolationProbe_proxyFile(JNIEnv *env, jclass type, jint fd) {
    (void)type;
    struct stat metadata;
    int stat_error = fstat(fd, &metadata) < 0 ? errno : 0;
    int write_error = pwrite(fd, "hello", 5, 0) == 5 ? 0 : errno;
    char content[5] = {0};
    int read_error = pread(fd, content, 5, 0) == 5 ? 0 : errno;
    int read_matches = !memcmp(content, "hello", 5);
    int quota_error = pwrite(fd, "x", 1, 4096) < 0 ? errno : 0;
    void *mapping = mmap(NULL, 4096, PROT_READ|PROT_WRITE, MAP_SHARED, fd, 0);
    int map_error = mapping == MAP_FAILED ? errno : 0, sync_error = -1;
    if (mapping != MAP_FAILED) {
        memcpy(mapping, "world", 5);
        sync_error = msync(mapping, 4096, MS_SYNC) < 0 ? errno : 0;
        munmap(mapping, 4096);
    }
    int truncate_error = ftruncate(fd, 8192) < 0 ? errno : 0;
    char json[512];
    snprintf(json, sizeof(json), "{\"stat_errno\":%d,\"size\":%lld,\"write_errno\":%d,\"read_errno\":%d,\"read_matches\":%s,\"quota_errno\":%d,\"mmap_errno\":%d,\"msync_errno\":%d,\"ftruncate_errno\":%d}",
        stat_error, stat_error ? -1LL : (long long)metadata.st_size, write_error, read_error,
        read_matches ? "true" : "false", quota_error, map_error, sync_error, truncate_error);
    return (*env)->NewStringUTF(env, json);
}

static pthread_mutex_t guard = PTHREAD_MUTEX_INITIALIZER;
static pid_t active_child = 0;
static int stopped = 0;
JNIEXPORT void JNICALL Java_com_nautilus_pythonprobe_PythonWorkerService_cancel(JNIEnv *env, jclass type) {
    (void)env; (void)type;
    pthread_mutex_lock(&guard); stopped = 1;
    if (active_child > 0) { kill(-active_child, SIGKILL); kill(active_child, SIGKILL); }
    pthread_mutex_unlock(&guard);
}
static jint execute_child(JNIEnv *env, jstring directory, jint input, jint output, jint memory, jint seconds, int musl_probe) {
    if (memory < 128 || memory > 1024 || seconds < 1 || seconds > 300) return 125;
    const char *source = (*env)->GetStringUTFChars(env, directory, NULL);
    char worker[PATH_MAX], loader[PATH_MAX], bundle[PATH_MAX], library[PATH_MAX+32], pythonpath[PATH_MAX+32], pythonhome[PATH_MAX+32], preload[PATH_MAX+32], native[PATH_MAX], budget[16], duration[16];
    if (strlen(source) + 64 >= sizeof(worker)) { (*env)->ReleaseStringUTFChars(env, directory, source); return 125; }
    snprintf(native, sizeof(native), "%s", source);
    snprintf(worker, sizeof(worker), "%s/%s", source, musl_probe ? "libnautilus_musl_python.so" : "libnautilus_execution_worker.so");
    snprintf(loader, sizeof(loader), "%s/libnautilus_musl.so", source);
    snprintf(bundle, sizeof(bundle), "%s/%s", source, musl_probe ? "libnautilus_musl_data.so" : "libnautilus_execution_data.so");
    snprintf(library, sizeof(library), "LD_LIBRARY_PATH=%s", source);
    snprintf(pythonpath, sizeof(pythonpath), "PYTHONPATH=%s", bundle);
    snprintf(pythonhome, sizeof(pythonhome), "PYTHONHOME=%s", source);
    snprintf(preload, sizeof(preload), "LD_PRELOAD=%s/libnautilus_musl_diagnostics.so", source);
    snprintf(budget, sizeof(budget), "%d", memory); snprintf(duration, sizeof(duration), "%d", seconds);
    (*env)->ReleaseStringUTFChars(env, directory, source);
    char *arguments[] = { worker, bundle, native, budget, duration, NULL };
    char *environment[] = { library, "LANG=C.UTF-8", "LC_ALL=C.UTF-8", "HOME=/", "OPENBLAS_NUM_THREADS=1", "OMP_NUM_THREADS=1", NULL };
    /* Fixed feasibility probe, never evaluates caller input. Resource limits are
       installed before exec, while the replacement image uses no Android libc. */
    char *fixed_code =
        "import sys,os,json,resource,socket\n"
        "sys.path[:]=[sys.argv[1]]\n"
        "result={'answer':6*7,'uid':os.getuid(),'memory_limit':resource.getrlimit(resource.RLIMIT_AS)[0]}\n"
        "try:\n data=bytearray(result['memory_limit']*2);result['over_limit_denied']=False\n"
        "except MemoryError: result['over_limit_denied']=True\n"
        "for name,action in [('private_file',lambda:open('/data/user/0/com.nautilus.pythonprobe/files/synthetic-private-marker','rb')),('network',lambda:socket.socket())]:\n"
        " try:\n  action();result[name+'_denied']=False\n"
        " except OSError as error:\n"
        "  if error.errno not in ((1,2,13) if name=='private_file' else (1,13)): raise\n"
        "  result[name+'_denied']=True;result[name+'_errno']=error.errno\n"
        "result['rss_kib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "result['virtual_pages']=int(open('/proc/self/statm').read().split()[0])\n"
        "print(json.dumps(result))\n";
    char *science_code = "from _nautilus_musl_science_probe import main; main()";
    char *musl_arguments[] = { loader, worker, "-S", "-P", "-c", musl_probe == 2 ? science_code : fixed_code, bundle, native, NULL };
    char *musl_environment[] = { library, pythonpath, pythonhome, musl_probe == 2 ? preload : "NAUTILUS_FIXED_PROBE=1", "LANG=C.UTF-8", "LC_ALL=C.UTF-8", "HOME=/work", "PATH=/nonexistent", "OPENBLAS_NUM_THREADS=1", "OMP_NUM_THREADS=1", NULL };
    int nullfd = open("/dev/null", O_WRONLY);
    if (nullfd < 0) return 125;
    struct rlimit files; if (getrlimit(RLIMIT_NOFILE, &files)) { close(nullfd); return 125; }
    pid_t parent = getpid();
    pthread_mutex_lock(&guard);
    if (stopped) { pthread_mutex_unlock(&guard); close(nullfd); return 143; }
    pid_t child = fork();
    if (child == 0) {
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent || setsid() < 0 ||
            dup2(input, 0) < 0 || dup2(output, 1) < 0 || dup2(output, 2) < 0) _exit(125);
        for (rlim_t fd=3; fd<files.rlim_cur; fd++) close((int)fd);
        if (musl_probe) {
            struct rlimit address = {(rlim_t)memory*1024*1024, (rlim_t)memory*1024*1024};
            struct rlimit cpu = {(rlim_t)seconds, (rlim_t)seconds}, zero = {0,0}, descriptors = {64,64};
            if (setrlimit(RLIMIT_AS,&address) || setrlimit(RLIMIT_CPU,&cpu) || setrlimit(RLIMIT_CORE,&zero)
                    || setrlimit(RLIMIT_FSIZE,&zero) || setrlimit(RLIMIT_NOFILE,&descriptors)) _exit(125);
            execve(loader, musl_arguments, musl_environment);
        } else execve(worker, arguments, environment);
        _exit(125);
    }
    active_child = child > 0 ? child : 0;
    pthread_mutex_unlock(&guard); close(nullfd);
    if (child < 0) return 125;
    siginfo_t info; int waited;
    do { waited = waitid(P_PID, child, &info, WEXITED | WNOWAIT); } while (waited < 0 && errno == EINTR);
    // Clear cancellation ownership before reaping: the PID cannot be reused yet.
    pthread_mutex_lock(&guard); active_child = 0; pthread_mutex_unlock(&guard);
    int status = 0; while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
    if (waited < 0) return 125;
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
}
JNIEXPORT jint JNICALL Java_com_nautilus_pythonprobe_PythonWorkerService_execute(JNIEnv *env, jclass type, jstring directory, jint input, jint output, jint memory, jint seconds) {
    (void)type; return execute_child(env,directory,input,output,memory,seconds,0);
}
JNIEXPORT jint JNICALL Java_com_nautilus_pythonprobe_PythonWorkerService_executeMuslProbe(JNIEnv *env, jclass type, jstring directory, jint input, jint output, jint memory, jint seconds, jint mode) {
    (void)type;
    if (mode != 1 && mode != 2) return 125;
    return execute_child(env,directory,input,output,memory,seconds,mode);
}

#include "execution_workspace_probe.c"
