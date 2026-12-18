/*
 * Minimal pythonw.c-style launcher for a python-build-standalone install.
 *
 * Execs the interpreter inside an app bundle so macOS privacy services
 * (Location Services, notifications) see an app identity, while venvs keep
 * working: __PYVENV_LAUNCHER__ carries the path this launcher was invoked as,
 * and CPython on macOS uses it as sys.executable to find pyvenv.cfg.
 *
 * Python.app is looked up next to the invoked path first (per-venv bundle:
 * VENV/bin/python -> VENV/Python.app), then next to the resolved path
 * (per-install bundle: INSTALL/bin/python3.x -> INSTALL/Python.app).
 *
 * Build: cc -O2 -o python3.12 launcher.c -DPYEXE='"python3.12"'
 */
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef PYEXE
#define PYEXE "python3.12"
#endif

static int candidate(const char *exe_path, char *out, size_t size) {
    char tmp[PATH_MAX];
    strlcpy(tmp, exe_path, sizeof(tmp));
    /* exe_path = ROOT/bin/<name>  ->  ROOT/Python.app/Contents/MacOS/PYEXE */
    char *bindir = dirname(tmp);
    snprintf(out, size, "%s/../Python.app/Contents/MacOS/" PYEXE, bindir);
    return access(out, X_OK) == 0;
}

int main(int argc, char **argv) {
    char invoked[PATH_MAX], resolved[PATH_MAX], target[PATH_MAX];
    uint32_t size = sizeof(invoked);
    if (_NSGetExecutablePath(invoked, &size) != 0) {
        fprintf(stderr, "launcher: executable path too long\n");
        return 70;
    }
    if (!candidate(invoked, target, sizeof(target))) {
        if (realpath(invoked, resolved) == NULL ||
            !candidate(resolved, target, sizeof(target))) {
            fprintf(stderr, "launcher: Python.app not found for %s\n", invoked);
            return 70;
        }
    }
    setenv("__PYVENV_LAUNCHER__", invoked, 1);
    argv[0] = target;
    execv(target, argv);
    perror("launcher: execv");
    return 70;
}
