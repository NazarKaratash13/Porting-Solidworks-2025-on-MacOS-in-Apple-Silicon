/* Harmless fixture: reads media, starts a relative child, writes only inside C:. */
#include <windows.h>
#include <stdio.h>

int main(void)
{
#ifdef CHILD
    return 42;
#else
    char bytes[128];
    DWORD read = 0, written = 0, code = 0;
    HANDLE input, output;
    STARTUPINFOW startup = { sizeof(startup) };
    PROCESS_INFORMATION process = {0};
    WCHAR command[] = L"child.exe";
    input = CreateFileW(L"payload.dat", GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
    if (input == INVALID_HANDLE_VALUE) return 21;
    if (!ReadFile(input, bytes, sizeof(bytes), &read, NULL) || !read) return 22;
    CloseHandle(input);
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &process)) return 23;
    if (WaitForSingleObject(process.hProcess, 10000) != WAIT_OBJECT_0 ||
        !GetExitCodeProcess(process.hProcess, &code) || code != 42) return 24;
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    output = CreateFileW(L"C:\\install-probe-marker.txt", GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (output == INVALID_HANDLE_VALUE) return 25;
    if (!WriteFile(output, bytes, read, &written, NULL) || written != read) return 26;
    CloseHandle(output);
    return 0;
#endif
}
