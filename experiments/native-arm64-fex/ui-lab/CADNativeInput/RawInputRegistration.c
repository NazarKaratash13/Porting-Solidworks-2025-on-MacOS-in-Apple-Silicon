/* Positive control for Wine's +rawinput log. Scope is this Win32 process. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>

int main(void)
{
    RAWINPUTDEVICE mouse = {1, 2, 0, NULL};
    if (!RegisterRawInputDevices(&mouse, 1, sizeof(mouse))) {
        fprintf(stderr, "RegisterRawInputDevices failed: %lu\n", (unsigned long)GetLastError());
        return 1;
    }

    RAWINPUTDEVICE actual = {0};
    UINT count = 1;
    UINT found = GetRegisteredRawInputDevices(&actual, &count, sizeof(actual));
    mouse.dwFlags = RIDEV_REMOVE;
    if (!RegisterRawInputDevices(&mouse, 1, sizeof(mouse))) {
        fprintf(stderr, "RIDEV_REMOVE failed: %lu\n", (unsigned long)GetLastError());
        return 1;
    }
    count = 0;
    UINT remaining = GetRegisteredRawInputDevices(NULL, &count, sizeof(actual));
    if (found != 1 || actual.usUsagePage != 1 || actual.usUsage != 2 || remaining != 0 || count != 0) {
        fprintf(stderr, "Unexpected raw mouse registration or removal\n");
        return 1;
    }
    puts("positive control: raw mouse registered, read back, and removed");
    return 0;
}
