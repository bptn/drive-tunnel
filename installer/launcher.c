/* The app's icon opens Terminal, because Drive Tunnel's screen is a terminal window. */
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(void) {
    char here[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t size = sizeof here;
    if (_NSGetExecutablePath(here, &size) != 0 || !realpath(here, real)) return 1;
    int length = snprintf(script, sizeof script, "%s/../Resources/Drive Tunnel.command", dirname(real));
    if (length < 0 || length >= (int)sizeof script) return 1;
    execl("/usr/bin/open", "open", "-a", "Terminal", script, (char *)NULL);
    return 1;
}
