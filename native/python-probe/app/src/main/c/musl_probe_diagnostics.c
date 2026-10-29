/* Fixed-probe diagnostic only: report an Android seccomp rejection, then exit. */
#define _GNU_SOURCE
#include <signal.h>
#include <stdio.h>
#include <unistd.h>

static void rejected(int signal_number, siginfo_t *info, void *context) {
    (void)signal_number; (void)context;
    char message[96];
    int length = snprintf(message, sizeof(message), "probe rejected syscall=%d arch=%u\n", info->si_syscall, info->si_arch);
    if (length > 0 && (unsigned)length < sizeof(message)) write(2, message, length);
    _exit(159);
}

__attribute__((constructor)) static void install_diagnostic(void) {
    struct sigaction action = {0};
    action.sa_sigaction = rejected; action.sa_flags = SA_SIGINFO;
    sigemptyset(&action.sa_mask);
    sigaction(SIGSYS, &action, 0);
}
