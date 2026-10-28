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

static pthread_mutex_t guard = PTHREAD_MUTEX_INITIALIZER;
static pid_t active_child = 0;
static int stopped = 0;
JNIEXPORT void JNICALL Java_com_nautilus_pythonprobe_PythonWorkerService_cancel(JNIEnv *env, jclass type) {
    (void)env; (void)type;
    pthread_mutex_lock(&guard); stopped = 1;
    if (active_child > 0) { kill(-active_child, SIGKILL); kill(active_child, SIGKILL); }
    pthread_mutex_unlock(&guard);
}
JNIEXPORT jint JNICALL Java_com_nautilus_pythonprobe_PythonWorkerService_execute(JNIEnv *env, jclass type, jstring directory, jint input, jint output, jint memory, jint seconds) {
    (void)type;
    const char *source = (*env)->GetStringUTFChars(env, directory, NULL);
    char worker[PATH_MAX], bundle[PATH_MAX], library[PATH_MAX+32], native[PATH_MAX], budget[16], duration[16];
    if (strlen(source) + 64 >= sizeof(worker)) { (*env)->ReleaseStringUTFChars(env, directory, source); return 125; }
    snprintf(native, sizeof(native), "%s", source);
    snprintf(worker, sizeof(worker), "%s/libnautilus_execution_worker.so", source);
    snprintf(bundle, sizeof(bundle), "%s/libnautilus_execution_data.so", source);
    snprintf(library, sizeof(library), "LD_LIBRARY_PATH=%s", source);
    snprintf(budget, sizeof(budget), "%d", memory); snprintf(duration, sizeof(duration), "%d", seconds);
    (*env)->ReleaseStringUTFChars(env, directory, source);
    char *arguments[] = { worker, bundle, native, budget, duration, NULL };
    char *environment[] = { library, "LANG=C.UTF-8", "LC_ALL=C.UTF-8", "HOME=/", "OPENBLAS_NUM_THREADS=1", "OMP_NUM_THREADS=1", NULL };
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
        execve(worker, arguments, environment); _exit(125);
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
