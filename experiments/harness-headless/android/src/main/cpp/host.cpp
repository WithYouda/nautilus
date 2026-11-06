#include <jni.h>
#include <node.h>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>
#include <string>
#include <vector>

static std::string utf8(JNIEnv* env, jstring value) {
    const char* chars = env->GetStringUTFChars(value, nullptr);
    std::string result(chars);
    env->ReleaseStringUTFChars(value, chars);
    return result;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_nautilus_harnesscheck_MainActivity_runNode(
        JNIEnv* env, jclass, jstring script, jstring output, jstring cache, jstring log) {
    std::string cachePath = utf8(env, cache);
    if (setenv("TMPDIR", cachePath.c_str(), 1) != 0) return 71;
    int fd = open(utf8(env, log).c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return 72;
    if (dup2(fd, STDOUT_FILENO) < 0 || dup2(fd, STDERR_FILENO) < 0) { close(fd); return 73; }
    close(fd);
    std::vector<std::string> args = {"node", utf8(env, script), "--output", utf8(env, output)};
    size_t size = 0;
    for (const auto& arg : args) size += arg.size() + 1;
    std::vector<char> storage(size);
    std::vector<char*> argv(args.size() + 1, nullptr);
    size_t offset = 0;
    for (size_t i = 0; i < args.size(); ++i) {
        argv[i] = storage.data() + offset;
        std::memcpy(argv[i], args[i].c_str(), args[i].size() + 1);
        offset += args[i].size() + 1;
    }
    return node::Start(static_cast<int>(args.size()), argv.data());
}
