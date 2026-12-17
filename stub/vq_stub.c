/*
 * veskquest hook stub: a tiny program that Discord mistakes for a game.
 *
 * veskquest copies this binary to a path that ends like the game's
 * executable (for example .../games/_retail_/wow.exe) and runs it. Discord
 * sees a process with that path and shows the game as running. The stub
 * does nothing but wait; it needs no libraries, no Python and no files, so
 * the same idea works on Linux and Windows.
 *
 * Usage (argv[0] is whatever the caller chose):
 *   stub --veskquest-hook <ends_at> <duration_s> <suspended_s> <name_hex> <notifier|-> [game args...]
 *   stub --veskquest-probe          exit 0 (checks the copy can run here)
 *
 * The wait counts only time the computer is awake (CLOCK_MONOTONIC on
 * Linux, the unbiased interrupt time on Windows), so a laptop that sleeps
 * mid-quest still gets the full play time once it wakes. <ends_at> and
 * <suspended_s> are only read by veskquest, to show the time left.
 * On Linux, if <notifier> is a path (notify-send), it is run when the
 * time is up. Game arguments are ignored; they're there for Discord.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

static double awake_seconds(void) {
    ULONGLONG t = 0; /* 100 ns units, excludes sleep and hibernation */
    QueryUnbiasedInterruptTime(&t);
    return (double)t / 1e7;
}

static void nap(double seconds) { Sleep((DWORD)(seconds * 1000)); }

static void notify(const char *notifier, const char *name) {
    (void)notifier;
    (void)name; /* veskquest shows finished games itself on Windows */
}

#else
#define _POSIX_C_SOURCE 200809L
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static double awake_seconds(void) {
    struct timespec ts; /* CLOCK_MONOTONIC stops while the system is suspended */
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void nap(double seconds) {
    struct timespec ts;
    ts.tv_sec = (time_t)seconds;
    ts.tv_nsec = (long)((seconds - (double)ts.tv_sec) * 1e9);
    nanosleep(&ts, NULL);
}

static void notify(const char *notifier, const char *name) {
    if (strcmp(notifier, "-") == 0) return;
    char body[512];
    snprintf(body, sizeof body, "%s ran for its full time.", name);
    pid_t pid = fork();
    if (pid == 0) {
        execl(notifier, notifier, "-a", "veskquest", "-i", "input-gaming",
              "Quest timer finished", body, (char *)NULL);
        _exit(127);
    }
    if (pid > 0) waitpid(pid, NULL, 0);
}
#endif

/* Decode lowercase/uppercase hex into out (at most out_size - 1 bytes). */
static void unhex(const char *hex, char *out, size_t out_size) {
    size_t n = 0;
    for (; hex[0] && hex[1] && n + 1 < out_size; hex += 2) {
        unsigned int byte;
        if (sscanf(hex, "%2x", &byte) != 1) break;
        out[n++] = (char)byte;
    }
    out[n] = '\0';
}

int main(int argc, char **argv) {
    if (argc >= 2 && strcmp(argv[1], "--veskquest-probe") == 0) return 0;
    if (argc < 7 || strcmp(argv[1], "--veskquest-hook") != 0) {
        fprintf(stderr, "veskquest hook stub: not meant to be run directly.\n");
        return 2;
    }
    double duration = atof(argv[3]);
    if (duration <= 0) return 2;

    char name[256];
    unhex(argv[5], name, sizeof name);

    double start = awake_seconds();
    for (;;) {
        double left = duration - (awake_seconds() - start);
        if (left <= 0) break;
        nap(left < 2.0 ? left : 2.0);
    }
    notify(argv[6], name);
    return 0;
}
