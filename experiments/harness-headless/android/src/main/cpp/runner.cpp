// The same installed-native-executable hosting pattern used by Nautilus Sync V3.
// No command interpreter or model-provided program is exposed by this entrypoint.
#include <node.h>

int main(int argc, char* argv[]) {
    return node::Start(argc, argv);
}
