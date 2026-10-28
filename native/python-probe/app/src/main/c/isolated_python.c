#include <Python.h>
#include <jni.h>
#include <stdio.h>

#include "frozen_bootstrap.h"

/* The packaged pure-Python standard library is frozen into this library. The isolated interpreter
 * needs neither app storage nor /proc file reopening to start. */
JNIEXPORT jstring JNICALL
Java_com_nautilus_pythonprobe_NativeIsolationProbe_probe(JNIEnv *env, jclass type, jstring marker) {
    (void) type;
    PyImport_FrozenModules = probe_frozen_modules;
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.site_import = 0;
    config.write_bytecode = 0;
    config.install_signal_handlers = 0;
    config.module_search_paths_set = 1;
    PyStatus status = PyConfig_SetString(&config, &config.program_name, L"nautilus-isolated-probe");
    if (!PyStatus_Exception(status)) status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {
        char error[512]; snprintf(error, sizeof(error), "{\"error\":\"Python init failed: %.350s\"}", status.err_msg ? status.err_msg : "unknown");
        return (*env)->NewStringUTF(env, error);
    }
    const char *marker_path = (*env)->GetStringUTFChars(env, marker, NULL);
    PyObject *globals = PyDict_New();
    PyDict_SetItemString(globals, "__builtins__", PyEval_GetBuiltins());
    PyObject *filename = PyUnicode_FromString(marker_path);
    (*env)->ReleaseStringUTFChars(env, marker, marker_path);
    PyDict_SetItemString(globals, "marker", filename); Py_DECREF(filename);
    const char *program =
        "answer = 6 * 7\n"
        "try:\n"
        "    with open(marker, 'rb') as file:\n"
        "        file.read(1)\n"
        "    private_file_denied = False\n"
        "except (PermissionError, FileNotFoundError):\n"
        "    private_file_denied = True\n";
    PyObject *result = PyRun_String(program, Py_file_input, globals, globals);
    char response[128];
    if (!result) {
        PyObject *error = PyErr_GetRaisedException();
        snprintf(response, sizeof(response), "{\"initialized\":true,\"exception_type\":\"%.70s\"}", error ? Py_TYPE(error)->tp_name : "unknown");
        Py_XDECREF(error);
    } else {
        snprintf(response, sizeof(response), "{\"answer\":%ld,\"private_file_denied\":%s}",
            PyLong_AsLong(PyDict_GetItemString(globals, "answer")),
            PyObject_IsTrue(PyDict_GetItemString(globals, "private_file_denied")) ? "true" : "false");
    }
    Py_XDECREF(result); Py_DECREF(globals); Py_FinalizeEx();
    return (*env)->NewStringUTF(env, response);
}

#include <errno.h>
#include <fcntl.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

/* Platform capability check only: no user program, application data or network. */
JNIEXPORT jstring JNICALL
Java_com_nautilus_pythonprobe_NativeIsolationProbe_environment(JNIEnv *env, jclass type, jint scratch, jstring bundle) {
    (void) type;
    int stats = open("/proc/self/statm", O_RDONLY);
    int stats_error = stats < 0 ? errno : 0;
    if (stats >= 0) close(stats);
    int memory = syscall(__NR_memfd_create, "nautilus-execution-check", 0);
    int reopen_error = memory < 0 ? errno : 0;
    if (memory >= 0) {
        char path[64]; snprintf(path, sizeof(path), "/proc/self/fd/%d", memory);
        int reopened = open(path, O_RDWR);
        reopen_error = reopened < 0 ? errno : 0;
        if (reopened >= 0) close(reopened);
        close(memory);
    }
    int channel[2]; int fork_error = 0, exec_error = -1, child_status = -1;
    if (pipe(channel) == 0) {
        fcntl(channel[1], F_SETFD, FD_CLOEXEC);
        pid_t child = fork();
        if (child == 0) {
            close(channel[0]);
            execl("/system/bin/true", "true", (char *) NULL);
            int failure = errno; write(channel[1], &failure, sizeof(failure)); _exit(127);
        }
        close(channel[1]);
        if (child > 0) {
            int failure = 0; ssize_t count = read(channel[0], &failure, sizeof(failure));
            exec_error = count == sizeof(failure) ? failure : 0;
            waitpid(child, &child_status, 0);
        } else fork_error = errno;
        close(channel[0]);
    } else fork_error = errno;
    int temporary = scratch < 0 ? -1 : openat(scratch, "probe", O_CREAT | O_RDWR | O_NOFOLLOW, 0600);
    int temporary_error = scratch < 0 ? -1 : temporary < 0 ? errno : 0;
    if (temporary >= 0) { write(temporary, "ok", 2); close(temporary); }
    const char *bundle_path = (*env)->GetStringUTFChars(env, bundle, NULL);
    int resource = open(bundle_path, O_RDONLY); int resource_error = resource < 0 ? errno : 0;
    if (resource >= 0) close(resource);
    (*env)->ReleaseStringUTFChars(env, bundle, bundle_path);
    struct rlimit address; getrlimit(RLIMIT_AS, &address);
    char result[384];
    snprintf(result, sizeof(result), "{\"statm_errno\":%d,\"memfd_reopen_errno\":%d,\"fork_errno\":%d,\"exec_errno\":%d,\"child_status\":%d,\"address_limit\":%llu,\"scratch_errno\":%d,\"bundle_errno\":%d}",
        stats_error, reopen_error, fork_error, exec_error, child_status, (unsigned long long)address.rlim_max, temporary_error, resource_error);
    return (*env)->NewStringUTF(env, result);
}
