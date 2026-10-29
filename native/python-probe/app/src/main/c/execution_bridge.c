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
