/*
 * SwWatch: the guest half of the port's incident reports (incidents.py is the other half).
 *
 *   SwWatch.exe --crash PID EVENT     started by Wine for a program that is about to end with an exception
 *   SwWatch.exe --watch PROGRAM.exe   runs beside SOLIDWORKS
 *
 * Wine starts the debugger of the AeDebug registry key for an exception nothing handled. That is winedbg, which
 * this port does not run, so a session log only had the bare address. --crash attaches as that debugger, lets the
 * program raise its exception once more, and writes crash-PID.json beside this program: the exception, the
 * registers, the modules, and for every thread the return addresses on its stack.
 *
 * The addresses are found by scanning, not by unwinding: a value on the stack counts when it points behind a call
 * instruction in a module (x86-64, or ARM64 for Wine's own ARM64EC modules). This needs no debug information and
 * holds up on a damaged stack, but can name a function that has already returned.
 *
 * --watch appends lines to events.jsonl beside this program:
 *   hang, responding   the main window stopped answering messages for HANG_MS, and when it answers again
 *   display            a window in a state that a user sees as a display defect (see check_window)
 *   seen, closed       the main window was there, answering; it has gone while the program still runs
 * It only asks the window manager about windows. It sends SOLIDWORKS nothing but WM_NULL, reads no window texts and
 * takes no pictures: file names and models never get into these files.
 *
 * Built with x86_64-w64-mingw32-gcc -municode (build-app.py).
 */
#include <windows.h>
#include <commctrl.h>
#include <tlhelp32.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define PATIENCE_MS 45000     /* a program that crashed is ended after this, whatever happens here */
#define MAX_MODULES 2048
#define MAX_THREADS 512
#define CRASHED_FRAMES 64
#define OTHER_FRAMES 16
#define CRASHED_STACK 0x20000
#define OTHER_STACK 0x4000
#define TICK_MS 1000
#define ANSWER_MS 1000
#define HANG_MS 60000
#define SETTLED_TICKS 3       /* the window tree is looked at once SOLIDWORKS has answered this often in a row */
#define LOOK_MS 10000         /* one look asks the window manager a few times about every window */
#define DEFECT_LOOKS 3        /* a defect counts when it stays for this many looks */
#define MAX_SUSPECTS 256

static WCHAR folder[MAX_PATH]; /* of this program, with the backslash */

/* ---- JSON ---- */

static void put_text(FILE *out, const WCHAR *text)
{
    char utf8[MAX_PATH * 3 + 1];
    const char *p;

    if (!WideCharToMultiByte(CP_UTF8, 0, text, -1, utf8, sizeof(utf8), NULL, NULL)) utf8[0] = 0;
    fputc('"', out);
    for (p = utf8; *p; p++)
    {
        if (*p == '"' || *p == '\\') fprintf(out, "\\%c", *p);
        else if ((unsigned char)*p < 0x20) fprintf(out, "\\u%04x", *p);
        else fputc(*p, out);
    }
    fputc('"', out);
}

/* ---- The crash ---- */

struct module
{
    ULONG64 base, size;
    DWORD stamp;
    WCHAR path[MAX_PATH];
};

static struct module modules[MAX_MODULES];
static unsigned int module_count;
static DWORD crashed_pid;

static DWORD WINAPI end_the_crashed_program(void *unused)
{
    HANDLE process;

    (void)unused;
    Sleep(PATIENCE_MS);
    if ((process = OpenProcess(PROCESS_TERMINATE, FALSE, crashed_pid))) TerminateProcess(process, 1);
    ExitProcess(3);
    return 0;
}

static BOOL read_memory(HANDLE process, ULONG64 address, void *into, SIZE_T size)
{
    SIZE_T done = 0;
    return ReadProcessMemory(process, (const void *)(ULONG_PTR)address, into, size, &done) && done == size;
}

static DWORD link_time(HANDLE process, ULONG64 base)
{
    IMAGE_DOS_HEADER dos;
    IMAGE_NT_HEADERS64 nt;

    if (!read_memory(process, base, &dos, sizeof(dos)) || dos.e_magic != IMAGE_DOS_SIGNATURE ||
        dos.e_lfanew < 0 || !read_memory(process, base + dos.e_lfanew, &nt, sizeof(nt)) ||
        nt.Signature != IMAGE_NT_SIGNATURE)
        return 0;
    return nt.FileHeader.TimeDateStamp;
}

static void list_modules(HANDLE process)
{
    MODULEENTRY32W entry = {.dwSize = sizeof(entry)};
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, crashed_pid);
    BOOL more;

    if (snapshot == INVALID_HANDLE_VALUE) return;
    for (more = Module32FirstW(snapshot, &entry); more && module_count < MAX_MODULES; more = Module32NextW(snapshot, &entry))
    {
        struct module *module = &modules[module_count++];
        module->base = (ULONG_PTR)entry.modBaseAddr;
        module->size = entry.modBaseSize;
        module->stamp = link_time(process, module->base);
        lstrcpynW(module->path, entry.szExePath, ARRAYSIZE(module->path));
    }
    CloseHandle(snapshot);
}

static const struct module *module_at(ULONG64 address)
{
    unsigned int i;
    for (i = 0; i < module_count; i++)
        if (address - modules[i].base < modules[i].size) return &modules[i];
    return NULL;
}

/* Whether a call instruction ends right before `address`. */
static BOOL behind_a_call(HANDLE process, ULONG64 address)
{
    BYTE code[8];
    DWORD arm;
    int length;

    if (!read_memory(process, address - 8, code, 8)) return FALSE;
    if (code[3] == 0xe8) return TRUE; /* call rel32 */
    for (length = 2; length <= 7; length++) /* call r/m64: FF /2 with its operand, 2 to 7 bytes */
    {
        BYTE operand = code[8 - length + 1], mode = operand >> 6, base = operand & 7;
        int size;
        if (code[8 - length] != 0xff || ((operand >> 3) & 7) != 2) continue;
        size = 2 + (mode != 3 && base == 4) + (mode == 1 ? 1 : mode == 2 || (!mode && base == 5) ? 4 : 0);
        if (size == length) return TRUE;
    }
    if (address & 3) return FALSE;
    memcpy(&arm, code + 4, 4);
    return (arm & 0xfc000000) == 0x94000000 || (arm & 0xfffffc1f) == 0xd63f0000; /* bl, blr */
}

static void put_frame(FILE *out, ULONG64 address, BOOL first)
{
    const struct module *module = module_at(address);

    fprintf(out, "%s{\"address\":\"0x%llx\"", first ? "" : ",", (unsigned long long)address);
    if (module)
    {
        const WCHAR *name = wcsrchr(module->path, '\\');
        fprintf(out, ",\"module\":");
        put_text(out, name ? name + 1 : module->path);
        fprintf(out, ",\"rva\":\"0x%llx\"", (unsigned long long)(address - module->base));
    }
    fputc('}', out);
}

static void put_stack(FILE *out, HANDLE process, const CONTEXT *context, SIZE_T bytes, int frames)
{
    static ULONG64 stack[CRASHED_STACK / 8];
    SIZE_T have, i;

    put_frame(out, context->Rip, TRUE);
    /* The stack may end earlier. */
    for (have = bytes; have >= 512 && !read_memory(process, context->Rsp & ~7ull, stack, have); have /= 2) {}
    if (have < 512) return;
    for (i = 0; i < have / 8 && frames > 1; i++)
    {
        if (!module_at(stack[i]) || !behind_a_call(process, stack[i])) continue;
        put_frame(out, stack[i], FALSE);
        frames--;
    }
}

static void put_threads(FILE *out, HANDLE process, DWORD crashed_thread)
{
    THREADENTRY32 entry = {.dwSize = sizeof(entry)};
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
    unsigned int count = 0;
    BOOL more;

    fprintf(out, ",\"threads\":[");
    if (snapshot != INVALID_HANDLE_VALUE)
    {
        for (more = Thread32First(snapshot, &entry); more && count < MAX_THREADS; more = Thread32Next(snapshot, &entry))
        {
            CONTEXT context = {.ContextFlags = CONTEXT_FULL};
            BOOL crashed = entry.th32ThreadID == crashed_thread;
            HANDLE thread;

            if (entry.th32OwnerProcessID != crashed_pid ||
                !(thread = OpenThread(THREAD_GET_CONTEXT | THREAD_QUERY_INFORMATION, FALSE, entry.th32ThreadID)))
                continue;
            fprintf(out, "%s\n{\"id\":%lu,\"crashed\":%s", count++ ? "," : "", entry.th32ThreadID, crashed ? "true" : "false");
            if (GetThreadContext(thread, &context))
            {
                if (crashed)
                    fprintf(out, ",\"registers\":{\"rip\":\"0x%llx\",\"rsp\":\"0x%llx\",\"rbp\":\"0x%llx\",\"rax\":\"0x%llx\","
                            "\"rbx\":\"0x%llx\",\"rcx\":\"0x%llx\",\"rdx\":\"0x%llx\",\"rsi\":\"0x%llx\",\"rdi\":\"0x%llx\","
                            "\"r8\":\"0x%llx\",\"r9\":\"0x%llx\",\"r10\":\"0x%llx\",\"r11\":\"0x%llx\",\"r12\":\"0x%llx\","
                            "\"r13\":\"0x%llx\",\"r14\":\"0x%llx\",\"r15\":\"0x%llx\"}",
                            context.Rip, context.Rsp, context.Rbp, context.Rax, context.Rbx, context.Rcx, context.Rdx,
                            context.Rsi, context.Rdi, context.R8, context.R9, context.R10, context.R11, context.R12,
                            context.R13, context.R14, context.R15);
                fprintf(out, ",\"frames\":[");
                put_stack(out, process, &context, crashed ? CRASHED_STACK : OTHER_STACK, crashed ? CRASHED_FRAMES : OTHER_FRAMES);
                fputc(']', out);
            }
            fputc('}', out);
            CloseHandle(thread);
        }
        CloseHandle(snapshot);
    }
    fprintf(out, "\n]");
}

/* `record` is NULL when the program did not raise its exception again: then only what stands still is written. */
static void write_crash(HANDLE process, const EXCEPTION_RECORD *record, DWORD thread)
{
    WCHAR path[MAX_PATH + 40], draft[MAX_PATH + 40], program[MAX_PATH] = L"";
    DWORD size = ARRAYSIZE(program), i;
    FILE *out;

    _snwprintf(path, ARRAYSIZE(path), L"%lscrash-%lu.json", folder, crashed_pid);
    _snwprintf(draft, ARRAYSIZE(draft), L"%lscrash-%lu.part", folder, crashed_pid);
    if (!(out = _wfopen(draft, L"wb"))) return;
    module_count = 0;
    list_modules(process);
    QueryFullProcessImageNameW(process, 0, program, &size);
    fprintf(out, "{\"program\":");
    put_text(out, program);
    fprintf(out, ",\"pid\":%lu,\"thread\":%lu", crashed_pid, thread);
    if (record)
    {
        fprintf(out, ",\"code\":\"0x%08lx\",\"address\":\"0x%llx\",\"parameters\":[", record->ExceptionCode,
                (unsigned long long)(ULONG_PTR)record->ExceptionAddress);
        for (i = 0; i < record->NumberParameters && i < EXCEPTION_MAXIMUM_PARAMETERS; i++)
            fprintf(out, "%s\"0x%llx\"", i ? "," : "", (unsigned long long)record->ExceptionInformation[i]);
        fputc(']', out);
    }
    put_threads(out, process, thread);
    fprintf(out, ",\"modules\":[");
    for (i = 0; i < module_count; i++)
    {
        fprintf(out, "%s\n{\"path\":", i ? "," : "");
        put_text(out, modules[i].path);
        fprintf(out, ",\"base\":\"0x%llx\",\"size\":%llu,\"stamp\":%lu}", (unsigned long long)modules[i].base,
                (unsigned long long)modules[i].size, modules[i].stamp);
    }
    fprintf(out, "\n]}\n");
    if (!fclose(out)) MoveFileExW(draft, path, MOVEFILE_REPLACE_EXISTING);
}

static int record_crash(DWORD pid, HANDLE event)
{
    HANDLE process;
    DEBUG_EVENT debug;
    BOOL done = FALSE, signalled = FALSE;
    ULONGLONG until;

    crashed_pid = pid;
    CloseHandle(CreateThread(NULL, 0, end_the_crashed_program, NULL, 0, NULL));
    if (!(process = OpenProcess(PROCESS_ALL_ACCESS, FALSE, pid))) return 2;
    if (!DebugActiveProcess(pid))
    {
        write_crash(process, NULL, 0);
        SetEvent(event);
        return 1;
    }
    until = GetTickCount64() + PATIENCE_MS / 3;
    while (!done && GetTickCount64() < until)
    {
        DWORD answer = DBG_CONTINUE;

        if (!WaitForDebugEvent(&debug, 500))
        {
            /* Attached and quiet: the program may go on to raise its exception again. */
            if (!signalled) signalled = SetEvent(event);
            continue;
        }
        switch (debug.dwDebugEventCode)
        {
        case CREATE_PROCESS_DEBUG_EVENT:
            if (debug.u.CreateProcessInfo.hFile) CloseHandle(debug.u.CreateProcessInfo.hFile);
            break;
        case LOAD_DLL_DEBUG_EVENT:
            if (debug.u.LoadDll.hFile) CloseHandle(debug.u.LoadDll.hFile);
            break;
        case EXCEPTION_DEBUG_EVENT:
            if (!debug.u.Exception.dwFirstChance)
            {
                write_crash(process, &debug.u.Exception.ExceptionRecord, debug.dwThreadId);
                TerminateProcess(process, debug.u.Exception.ExceptionRecord.ExceptionCode);
                done = TRUE;
            }
            else if (debug.u.Exception.ExceptionRecord.ExceptionCode == EXCEPTION_BREAKPOINT && !signalled)
                signalled = SetEvent(event); /* the breakpoint of attaching */
            else
                answer = DBG_EXCEPTION_NOT_HANDLED;
            break;
        case EXIT_PROCESS_DEBUG_EVENT:
            done = TRUE;
            break;
        }
        ContinueDebugEvent(debug.dwProcessId, debug.dwThreadId, answer);
    }
    if (!done)
    {
        write_crash(process, NULL, 0);
        TerminateProcess(process, 1);
    }
    return 0;
}

/* ---- The watch ---- */

struct suspect
{
    HWND window;
    const char *kind;
    int looks;
    BOOL current, told;
};

static struct suspect suspects[MAX_SUSPECTS];
static unsigned int suspect_count;
static HWND main_window;
static DWORD watched_pid;
static const WCHAR *watched_program;

static void put_event(const char *format, ...)
{
    WCHAR path[MAX_PATH + 40];
    va_list args;
    FILE *out;

    _snwprintf(path, ARRAYSIZE(path), L"%lsevents.jsonl", folder);
    if (!(out = _wfopen(path, L"ab"))) return;
    va_start(args, format);
    vfprintf(out, format, args);
    va_end(args);
    fputc('\n', out);
    fclose(out);
}

static BOOL runs_program(DWORD pid)
{
    WCHAR path[MAX_PATH], *name;
    DWORD size = ARRAYSIZE(path);
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
    BOOL found = process && QueryFullProcessImageNameW(process, 0, path, &size);

    if (process) CloseHandle(process);
    return found && (name = wcsrchr(path, '\\')) && !_wcsicmp(name + 1, watched_program);
}

static LONG area(const RECT *r)
{
    return r->right > r->left && r->bottom > r->top ? (r->right - r->left) * (r->bottom - r->top) : 0;
}

/* The largest unowned window that can be maximized: not the splash screen. SOLIDWORKS draws its own title bar, so
 * its window (style 0x150b8000) has no WS_CAPTION. */
static BOOL CALLBACK find_main_window(HWND window, LPARAM largest)
{
    RECT rect;
    DWORD pid;

    if (!IsWindowVisible(window) || GetWindow(window, GW_OWNER) ||
        !(GetWindowLongW(window, GWL_STYLE) & WS_MAXIMIZEBOX) || !GetWindowRect(window, &rect) ||
        area(&rect) <= *(LONG *)largest) return TRUE;
    GetWindowThreadProcessId(window, &pid);
    if (pid != watched_pid && !runs_program(pid)) return TRUE;
    *(LONG *)largest = area(&rect);
    main_window = window;
    watched_pid = pid;
    return TRUE;
}

static void suspect(HWND window, const char *kind)
{
    unsigned int i;

    for (i = 0; i < suspect_count; i++)
        if (suspects[i].window == window && suspects[i].kind == kind) break;
    if (i == MAX_SUSPECTS) return;
    if (i == suspect_count)
    {
        suspects[suspect_count++] = (struct suspect){window, kind, 0, FALSE, FALSE};
    }
    suspects[i].current = TRUE;
    suspects[i].looks++;
}

/* Controls of Windows, which a program does not put where nobody can see them. */
static BOOL is_control(const WCHAR *class, DWORD style)
{
    static const WCHAR *const names[] = {L"Button", L"Edit", L"ComboBox", L"ListBox", L"SysTreeView32",
                                         L"SysListView32", L"msctls_trackbar32"};
    unsigned int i;

    for (i = 0; i < ARRAYSIZE(names); i++)
        if (!_wcsicmp(class, names[i])) return i || (style & BS_TYPEMASK) != BS_GROUPBOX;
    return FALSE;
}

/* Three states a user sees as a display defect and the window manager knows about:
 *   unpainted   a part of the window waits to be drawn although SOLIDWORKS is idle
 *   clipped     more than half of a control is outside the panels it is in, and nothing scrolls there
 *   covered     the tabs of a pane are under a sibling window (the Task Pane tabs under the 3D view)
 * Nothing counts in a panel that lies under another one as a whole, like those of a document in the background. */
static BOOL is_under_a_sibling(HWND window)
{
    RECT rect, other, both;
    HWND at;

    if (!GetWindowRect(window, &rect)) return FALSE;
    for (at = GetWindow(window, GW_HWNDPREV); at; at = GetWindow(at, GW_HWNDPREV))
        if (IsWindowVisible(at) && GetWindowRect(at, &other) && IntersectRect(&both, &rect, &other) &&
            area(&both) * 10 >= area(&rect) * 9) return TRUE;
    return FALSE;
}

static void check_window(HWND window, HWND top)
{
    WCHAR class[64];
    RECT rect, seen, other;
    HWND at;
    BOOL scrolls = FALSE;

    if (!GetWindowRect(window, &rect) || !area(&rect)) return;
    if (window != top)
        for (at = GetAncestor(window, GA_PARENT); at && at != top; at = GetAncestor(at, GA_PARENT))
            if (is_under_a_sibling(at)) return;
    /* The outermost window tells: the ones inside wait with it. */
    if (GetUpdateRect(window, NULL, FALSE) &&
        (window == top || !GetUpdateRect(GetAncestor(window, GA_PARENT), NULL, FALSE))) suspect(window, "unpainted");
    if (window == top || !GetClassNameW(window, class, ARRAYSIZE(class))) return;
    if (is_control(class, GetWindowLongW(window, GWL_STYLE)))
    {
        seen = rect;
        for (at = GetAncestor(window, GA_PARENT); at; at = at == top ? NULL : GetAncestor(at, GA_PARENT))
        {
            if (GetWindowLongW(at, GWL_STYLE) & (WS_VSCROLL | WS_HSCROLL)) scrolls = TRUE;
            if (!GetWindowRect(at, &other)) return;
            IntersectRect(&seen, &seen, &other);
        }
        if (!scrolls && area(&seen) * 2 < area(&rect)) suspect(window, "clipped");
    }
    if ((wcsstr(class, L"Tabs Wnd") || !_wcsicmp(class, WC_TABCONTROLW)) && is_under_a_sibling(window))
        suspect(window, "covered");
}

static BOOL CALLBACK check_child(HWND window, LPARAM top)
{
    if (IsWindowVisible(window)) check_window(window, (HWND)top);
    return TRUE;
}

static BOOL CALLBACK check_top(HWND window, LPARAM unused)
{
    DWORD pid;

    (void)unused;
    GetWindowThreadProcessId(window, &pid);
    if (pid != watched_pid || !IsWindowVisible(window) || IsIconic(window)) return TRUE;
    check_window(window, window);
    EnumChildWindows(window, check_child, (LPARAM)window);
    return TRUE;
}

static void put_class(char *utf8, int size, HWND window)
{
    WCHAR class[64] = L"";
    char *p;

    GetClassNameW(window, class, ARRAYSIZE(class));
    if (!WideCharToMultiByte(CP_UTF8, 0, class, -1, utf8, size, NULL, NULL)) utf8[0] = 0;
    for (p = utf8; *p; p++)
        if (*p == '"' || *p == '\\' || (unsigned char)*p < 0x20) *p = '?';
}

/* The panels around a clipped control, from the inside: which of them cuts it off, and why. */
static void put_panels(char *text, int size, HWND window, HWND root, const RECT *frame)
{
    HWND at;
    int used = 0;

    text[0] = 0;
    for (at = GetAncestor(window, GA_PARENT); at && at != root && size - used > 300; at = GetAncestor(at, GA_PARENT))
    {
        char class[200];
        RECT r;

        put_class(class, sizeof(class), at);
        if (!GetWindowRect(at, &r)) break;
        used += snprintf(text + used, size - used, "%s[\"%s\",%ld,%ld,%ld,%ld]", used ? "," : "", class,
                         r.left - frame->left, r.top - frame->top, r.right - frame->left, r.bottom - frame->top);
    }
}

static void check_display(void)
{
    unsigned int i, kept = 0;

    for (i = 0; i < suspect_count; i++) suspects[i].current = FALSE;
    EnumWindows(check_top, 0);
    for (i = 0; i < suspect_count; i++)
    {
        struct suspect *s = &suspects[i];
        if (!s->current && !s->told) continue; /* it went away by itself */
        if (s->current && !s->told && s->looks >= DEFECT_LOOKS)
        {
            char class[200], parent[200], top[200], panels[2000] = "";
            RECT r, frame;
            HWND root = GetAncestor(s->window, GA_ROOT);

            put_class(class, sizeof(class), s->window);
            put_class(parent, sizeof(parent), GetAncestor(s->window, GA_PARENT));
            put_class(top, sizeof(top), root);
            GetWindowRect(s->window, &r);
            GetWindowRect(root, &frame);
            if (!strcmp(s->kind, "clipped")) put_panels(panels, sizeof(panels), s->window, root, &frame);
            put_event("{\"event\":\"display\",\"kind\":\"%s\",\"class\":\"%s\",\"id\":%d,\"parent\":\"%s\",\"top\":\"%s\","
                      "\"main\":%s,\"rect\":[%ld,%ld,%ld,%ld],\"window\":[%ld,%ld],\"panels\":[%s]}",
                      s->kind, class, GetDlgCtrlID(s->window), parent, top, root == main_window ? "true" : "false",
                      r.left - frame.left, r.top - frame.top, r.right - frame.left, r.bottom - frame.top,
                      frame.right - frame.left, frame.bottom - frame.top, panels);
            s->told = TRUE;
        }
        suspects[kept++] = *s;
    }
    suspect_count = kept;
}

static int watch(DWORD hang_ms, DWORD tick_ms, DWORD look_ms)
{
    ULONGLONG silent_since = 0, looked = 0;
    BOOL seen = FALSE, hangs = FALSE;
    int settled = 0;
    HANDLE process = NULL;

    for (;; Sleep(tick_ms))
    {
        DWORD_PTR answer;
        LONG largest = 0;

        if (process && WaitForSingleObject(process, 0) != WAIT_TIMEOUT) return 0;
        if (!main_window || !IsWindow(main_window) || !IsWindowVisible(main_window))
        {
            /* The window goes while SOLIDWORKS quits; what it does then is not a hang of this kind. */
            if (main_window && seen)
            {
                put_event("{\"event\":\"closed\"}");
                seen = FALSE;
            }
            main_window = NULL;
            silent_since = 0;
            settled = 0;
            EnumWindows(find_main_window, (LPARAM)&largest);
            if (!main_window) continue;
            if (!process) process = OpenProcess(SYNCHRONIZE, FALSE, watched_pid);
        }
        if (!SendMessageTimeoutW(main_window, WM_NULL, 0, 0, SMTO_NORMAL, ANSWER_MS, &answer))
        {
            settled = 0;
            if (!silent_since) silent_since = GetTickCount64();
            else if (!hangs && GetTickCount64() - silent_since >= hang_ms)
            {
                hangs = TRUE;
                put_event("{\"event\":\"hang\",\"seconds\":%llu}", (GetTickCount64() - silent_since) / 1000);
            }
            continue;
        }
        if (!seen)
        {
            seen = TRUE;
            put_event("{\"event\":\"seen\"}");
        }
        if (hangs) put_event("{\"event\":\"responding\",\"seconds\":%llu}", (GetTickCount64() - silent_since) / 1000);
        hangs = FALSE;
        silent_since = 0;
        /* Not while the user is dragging something: windows are half way then. */
        if (GetAsyncKeyState(VK_LBUTTON) & 0x8000) settled = 0;
        else if (++settled >= SETTLED_TICKS && GetTickCount64() - looked >= look_ms)
        {
            check_display();
            looked = GetTickCount64();
        }
    }
}

int wmain(int argc, WCHAR **argv)
{
    DWORD size = GetModuleFileNameW(NULL, folder, ARRAYSIZE(folder));
    WCHAR *name = size && size < ARRAYSIZE(folder) ? wcsrchr(folder, '\\') : NULL;

    if (!name) return 2;
    name[1] = 0;
    if (argc == 4 && !wcscmp(argv[1], L"--crash"))
        return record_crash(wcstoul(argv[2], NULL, 10), (HANDLE)(ULONG_PTR)wcstoul(argv[3], NULL, 10));
    if ((argc == 3 || argc == 6) && !wcscmp(argv[1], L"--watch"))
    {
        watched_program = argv[2];
        if (argc == 3) return watch(HANG_MS, TICK_MS, LOOK_MS);
        /* The tests give shorter times: --watch PROGRAM HANG_MS TICK_MS LOOK_MS. */
        return watch(wcstoul(argv[3], NULL, 10), wcstoul(argv[4], NULL, 10), wcstoul(argv[5], NULL, 10));
    }
    return 2;
}
