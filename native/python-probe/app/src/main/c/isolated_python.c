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
