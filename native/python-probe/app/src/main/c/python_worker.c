/* Experimental fixed-input check only. Android's reserved virtual mappings
 * currently make this RLIMIT_AS approach fail during Python startup. This is
 * intentionally NOT connected to the product PythonExecution service. */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <signal.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <unistd.h>

#define DENY_CALL(number) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, number, 0, 1), BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|EPERM)

static int restrict_process(void) {
    struct sock_filter rules[] = {
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, arch)),
#if defined(__aarch64__)
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, AUDIT_ARCH_AARCH64, 1, 0),
#elif defined(__x86_64__)
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, AUDIT_ARCH_X86_64, 1, 0),
#else
#error Unsupported Android execution ABI
#endif
        BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, nr)),
#if defined(__x86_64__)
        BPF_JUMP(BPF_JMP|BPF_JGE|BPF_K, 0x40000000, 0, 1),
        BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_KILL_PROCESS),
#endif
#ifdef __NR_io_uring_setup
        DENY_CALL(__NR_io_uring_setup),
#endif
#ifdef __NR_bpf
        DENY_CALL(__NR_bpf),
#endif
#ifdef __NR_userfaultfd
        DENY_CALL(__NR_userfaultfd),
#endif
        DENY_CALL(__NR_execve), DENY_CALL(__NR_execveat),
#ifdef __NR_fork
        DENY_CALL(__NR_fork),
#endif
#ifdef __NR_vfork
        DENY_CALL(__NR_vfork),
#endif
#ifdef __NR_clone3
        DENY_CALL(__NR_clone3),
#endif
        // Threads share the same memory/CPU budget. Separate processes do not.
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K, __NR_clone, 0, 3),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, args[0])),
        BPF_JUMP(BPF_JMP|BPF_JSET|BPF_K, CLONE_THREAD, 1, 0),
        BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ERRNO|EPERM),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS, offsetof(struct seccomp_data, nr)),
        DENY_CALL(__NR_ptrace), DENY_CALL(__NR_process_vm_writev), DENY_CALL(__NR_process_vm_readv),
        DENY_CALL(__NR_kill), DENY_CALL(__NR_tgkill), DENY_CALL(__NR_tkill),
#ifdef __NR_pidfd_send_signal
        DENY_CALL(__NR_pidfd_send_signal),
#endif
        DENY_CALL(__NR_sched_setaffinity), DENY_CALL(__NR_prctl), DENY_CALL(__NR_seccomp),
        DENY_CALL(__NR_unshare), DENY_CALL(__NR_setns),
        DENY_CALL(__NR_memfd_create), DENY_CALL(__NR_mlock), DENY_CALL(__NR_mlockall),
        BPF_STMT(BPF_RET|BPF_K, SECCOMP_RET_ALLOW)
    };
    struct sock_fprog filter = { .len = sizeof(rules)/sizeof(rules[0]), .filter = rules };
    return prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, &filter);
}
static int limit(int kind, rlim_t value) {
    struct rlimit limits = { value, value };
    return setrlimit(kind, &limits);
}
int main(int argc, char **argv) {
    dprintf(2, "worker entered\n");
    { char stat[256]; int fd = open("/proc/self/statm", O_RDONLY); ssize_t count = read(fd, stat, sizeof(stat)-1); close(fd); if (count > 0) { stat[count] = 0; dprintf(2, "maps %s", stat); } }
    if (argc != 5) return 125;
    long memory = strtol(argv[3], NULL, 10), seconds = strtol(argv[4], NULL, 10);
    if (memory < 128 || memory > 1024 || seconds < 1 || seconds > 300) return 125;
    pid_t parent = getppid();
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) return 125;
    cpu_set_t allowed, single; CPU_ZERO(&single);
    if (sched_getaffinity(0, sizeof(allowed), &allowed)) return 125;
    for (int cpu=0; cpu<CPU_SETSIZE; cpu++) if (CPU_ISSET(cpu, &allowed)) { CPU_SET(cpu, &single); break; }
    if (sched_setaffinity(0, sizeof(single), &single)) return 125;
    if (limit(RLIMIT_AS, (rlim_t)memory*1024*1024) || limit(RLIMIT_CPU, seconds) ||
        limit(RLIMIT_NPROC, 64) || limit(RLIMIT_NOFILE, 64) || limit(RLIMIT_CORE, 0) ||
        limit(RLIMIT_FSIZE, 0) || restrict_process()) return 125;
    dprintf(2, "worker restricted\n");
    PyConfig config; PyConfig_InitIsolatedConfig(&config);
    config.site_import = 0; config.write_bytecode = 0; config.install_signal_handlers = 0;
    config.module_search_paths_set = 1;
    wchar_t *bundle = Py_DecodeLocale(argv[1], NULL);
    PyStatus status = PyWideStringList_Append(&config.module_search_paths, bundle);
    PyMem_RawFree(bundle);
    if (!PyStatus_Exception(status)) status = PyConfig_SetBytesString(&config, &config.program_name, argv[0]);
    if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) { dprintf(2, "Python startup: %s\n", status.err_msg ? status.err_msg : "failed"); return 125; }
    PyObject *directory = PyUnicode_FromString(argv[2]);
    PySys_SetObject("_nautilus_native_dir", directory); Py_DECREF(directory);
    int result = PyRun_SimpleString("import sys, io\nsys.stderr = io.TextIOWrapper(io.FileIO(2, 'w', closefd=False), write_through=True)\nimport _nautilus_runner\n_nautilus_runner.main()\n");
    Py_FinalizeEx();
    return result ? 1 : 0;
}
