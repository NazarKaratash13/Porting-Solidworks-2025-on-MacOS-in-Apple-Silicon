/* x64 lab-only OpenGL forwarder. The active WGL implementation is CADMetalGL. */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef PROC (WINAPI *query_t)(LPCSTR);
typedef HGLRC (WINAPI *context_t)(void);
PROC WINAPI traced_wglGetProcAddress(LPCSTR name)
{
    void *caller = __builtin_return_address(0);
    DWORD previous = GetLastError();
    HMODULE bridge = GetModuleHandleA("cadmetalgl.dll");
    if (!bridge) bridge = LoadLibraryA("cadmetalgl.dll");
    query_t query = (query_t)GetProcAddress(bridge, "wglGetProcAddress");
    context_t current = (context_t)GetProcAddress(bridge, "wglGetCurrentContext");
    BOOL has_context = current && current() != NULL;
    SetLastError(previous);
    if (!query) return NULL;
    PROC result = query(name);
    DWORD error = GetLastError();
    MEMORY_BASIC_INFORMATION memory;
    char module[MAX_PATH] = "";
    if (VirtualQuery(caller, &memory, sizeof(memory)))
    {
        if (GetModuleFileNameA(memory.AllocationBase, module, sizeof(module)))
        {
            const char *leaf = strrchr(module, '\\');
            fprintf(stderr, "qa-wgl-caller tid=%04lx module=%s rva=%llx context=%d name=%s available=%d\n",
                    (unsigned long)GetCurrentThreadId(), leaf ? leaf + 1 : module,
                    (unsigned long long)((uintptr_t)caller - (uintptr_t)memory.AllocationBase),
                    has_context, name ? name : "(null)", result != NULL);
        }
    }
    SetLastError(error);
    return result;
}
