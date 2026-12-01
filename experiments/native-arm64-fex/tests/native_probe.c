#define _WIN32_WINNT 0x0a00

#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <objbase.h>
#include <objidl.h>
#include <GL/gl.h>
#include <stdlib.h>
#include <string.h>

#include <stdio.h>
#include <wchar.h>

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "FAIL line=%d last_error=%lu gl_error=%x\n", __LINE__, \
            (unsigned long)GetLastError(), glGetError()); return 1; } } while (0)

static const DWORD probe_exception = 0xe0424341;
static volatile LONG exceptions;

static LONG CALLBACK handle_exception(EXCEPTION_POINTERS *info)
{
    if (info->ExceptionRecord->ExceptionCode != probe_exception) return EXCEPTION_CONTINUE_SEARCH;
    InterlockedIncrement(&exceptions);
    return EXCEPTION_CONTINUE_EXECUTION;
}

static DWORD WINAPI worker(LPVOID event)
{
    SetEvent((HANDLE)event);
    return 42;
}

static int test_files(void)
{
    wchar_t temp[MAX_PATH], file[MAX_PATH];
    CHECK(GetTempPathW(MAX_PATH, temp));
    CHECK(GetTempFileNameW(temp, L"fex", 0, file));
    HANDLE io = CreateFileW(file, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING,
                           FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, NULL);
    const char payload[] = "native-wine-fex";
    char data[sizeof(payload)] = {0};
    DWORD count = 0;
    CHECK(io != INVALID_HANDLE_VALUE);
    CHECK(WriteFile(io, payload, sizeof(payload), &count, NULL) && count == sizeof(payload));
    CHECK(SetFilePointer(io, 0, NULL, FILE_BEGIN) == 0);
    CHECK(ReadFile(io, data, sizeof(data), &count, NULL) && count == sizeof(data));
    CHECK(!memcmp(data, payload, sizeof(data)));
    CHECK(CloseHandle(io));
    CHECK(GetFileAttributesW(file) == INVALID_FILE_ATTRIBUTES);
    puts("filesystem PASS");
    return 0;
}

static int test_gl(void)
{
    WNDCLASSW klass = {.style = CS_OWNDC, .lpfnWndProc = DefWindowProcW,
                      .hInstance = GetModuleHandleW(NULL), .lpszClassName = L"CADFexProbe"};
    CHECK(RegisterClassW(&klass));
    HWND window = CreateWindowExW(0, klass.lpszClassName, L"CAD FEX OpenGL probe",
                                  WS_OVERLAPPEDWINDOW, 0, 0, 96, 96, NULL, NULL, klass.hInstance, NULL);
    CHECK(window);
    HDC dc = GetDC(window);
    PIXELFORMATDESCRIPTOR pfd = {.nSize = sizeof(pfd), .nVersion = 1, .iPixelType = PFD_TYPE_RGBA,
                                .dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER,
                                .cColorBits = 32, .cDepthBits = 24};
    int format = ChoosePixelFormat(dc, &pfd);
    CHECK(format && SetPixelFormat(dc, format, &pfd));
    HGLRC legacy = wglCreateContext(dc);
    CHECK(legacy && wglMakeCurrent(dc, legacy));
    printf("GL legacy vendor=%s renderer=%s version=%s\n",
           glGetString(GL_VENDOR), glGetString(GL_RENDERER), glGetString(GL_VERSION));
    typedef HGLRC (WINAPI *create_context)(HDC, HGLRC, const int *);
    create_context create = (create_context)wglGetProcAddress("wglCreateContextAttribsARB");
    CHECK(create);
    const int attribs[] = {0x2091, 4, 0x2092, 5, 0x9126, 2, 0};
    HGLRC modern = create(dc, NULL, attribs);
    CHECK(modern && wglMakeCurrent(dc, modern));
    GLint major = 0, minor = 0, profile = 0;
    glGetIntegerv(0x821b, &major);
    glGetIntegerv(0x821c, &minor);
    glGetIntegerv(0x9126, &profile);
    CHECK(major > 4 || (major == 4 && minor >= 5));
    CHECK(profile & 2);
    glViewport(0, 0, 40, 40);
    glClearColor(1.f, 0.f, 0.f, 1.f);
    glClear(GL_COLOR_BUFFER_BIT);
    unsigned char pixel[4] = {0};
    glReadPixels(2, 2, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, pixel);
    CHECK(glGetError() == GL_NO_ERROR && pixel[0] == 255 && pixel[1] == 0 && pixel[2] == 0);
    printf("wgl PASS context=%d.%d profile=%x rgba=%u,%u,%u,%u\n",
           major, minor, profile, pixel[0], pixel[1], pixel[2], pixel[3]);
    CHECK(wglMakeCurrent(NULL, NULL));
    CHECK(wglDeleteContext(modern) && wglDeleteContext(legacy));
    ReleaseDC(window, dc);
    CHECK(DestroyWindow(window));
    return 0;
}

int main(int argc, char **argv)
{
    setvbuf(stdout, NULL, _IONBF, 0);
    USHORT guest = 0, host = 0;
    CHECK(IsWow64Process2(GetCurrentProcess(), &guest, &host));
    const BYTE *base = (const BYTE *)GetModuleHandleW(NULL);
    const IMAGE_DOS_HEADER *dos = (const IMAGE_DOS_HEADER *)base;
    CHECK(dos && dos->e_magic == IMAGE_DOS_SIGNATURE);
    const IMAGE_NT_HEADERS *nt = (const IMAGE_NT_HEADERS *)(base + dos->e_lfanew);
    CHECK(nt->Signature == IMAGE_NT_SIGNATURE);
    const WORD image = nt->FileHeader.Machine;
    printf("architecture image=%04x wow64=%04x host=%04x ntdll=%p\n", image, guest, host,
           (void *)GetModuleHandleW(L"ntdll.dll"));
    CHECK(host == IMAGE_FILE_MACHINE_ARM64);
#if defined(__x86_64__)
    CHECK(image == IMAGE_FILE_MACHINE_AMD64);
    /* AMD64 on ARM64 uses the ARM64EC path without a separate WoW64 layer. */
    CHECK(guest == IMAGE_FILE_MACHINE_AMD64 || guest == IMAGE_FILE_MACHINE_UNKNOWN);
#elif defined(__i386__)
    CHECK(image == IMAGE_FILE_MACHINE_I386 && guest == IMAGE_FILE_MACHINE_I386);
#else
    CHECK(image == IMAGE_FILE_MACHINE_ARM64 && guest == IMAGE_FILE_MACHINE_UNKNOWN);
#endif
    HANDLE event = CreateEventW(NULL, TRUE, FALSE, NULL);
    CHECK(event);
    HANDLE thread = CreateThread(NULL, 0, worker, event, 0, NULL);
    DWORD code = 0;
    CHECK(thread && WaitForSingleObject(event, 5000) == WAIT_OBJECT_0);
    CHECK(WaitForSingleObject(thread, 5000) == WAIT_OBJECT_0);
    CHECK(GetExitCodeThread(thread, &code) && code == 42);
    CHECK(CloseHandle(thread) && CloseHandle(event));
    puts("thread PASS");
    if (test_files()) return 1;

    PVOID callback = AddVectoredExceptionHandler(1, handle_exception);
    CHECK(callback);
    RaiseException(probe_exception, 0, 0, NULL);
    CHECK(exceptions == 1 && RemoveVectoredExceptionHandler(callback));
    puts("exception PASS");

    CHECK(SUCCEEDED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED)));
    IGlobalInterfaceTable *git = NULL;
    HRESULT result = CoCreateInstance(&CLSID_StdGlobalInterfaceTable, NULL, CLSCTX_INPROC_SERVER,
                                      &IID_IGlobalInterfaceTable, (void **)&git);
    CHECK(SUCCEEDED(result) && git);
    IGlobalInterfaceTable_Release(git);
    CoUninitialize();
    puts("COM PASS");

    puts("native-probe READY");
    if (argc == 2) Sleep(strtoul(argv[1], NULL, 10));
    if (test_gl()) return 1;
    puts("native-probe PASS");
    if (argc == 2) Sleep(6000);
    return 0;
}
