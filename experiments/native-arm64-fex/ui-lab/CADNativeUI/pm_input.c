/* PropertyManager probe for the SOLIDWORKS process given by PID.
 *
 *   PmInput.exe <pid> list               confirmation buttons and section headers
 *   PmInput.exe 0 windows                visible top-level windows of every process
 *   PmInput.exe <pid> click accept|cancel
 *   PmInput.exe <pid> press <decimal-hwnd> <control-id>
 *   PmInput.exe <pid> options <decimal-dialog-hwnd> down|cancel
 *
 * "click" drives the mouse through SendInput, i.e. Wine's hardware input path:
 * the pointer moves onto the button in steps (so its hover code runs), rests,
 * then presses and releases at the same point, like a physical click.
 *
 * The control IDs differ per command (5516 is the sketch OK, 4900/4903 are OK
 * and Cancel of Boss-Extrude), so OK and Cancel are found by layout: the
 * topmost row of square icon buttons of "Dve sheet" that starts in the left
 * half of the sheet holds OK, Cancel and Preview, left to right.  The wide
 * page title ("Boss-Extrude") above it is a Button of the same sheet.
 */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define PM_ACCEPT_ID 5516

static DWORD pid;
static HWND buttons[64];
static int button_count;
static int header_count, header_zero;

static BOOL parent_titled(HWND hwnd, const WCHAR *title)
{
    WCHAR text[64];
    return hwnd && GetWindowTextW(hwnd, text, ARRAYSIZE(text)) && !wcscmp(text, title);
}

static BOOL CALLBACK visit_child(HWND hwnd, LPARAM list)
{
    WCHAR cls[32], text[96] = {0};
    RECT rect;
    if (!GetClassNameW(hwnd, cls, ARRAYSIZE(cls)) || wcscmp(cls, L"Button")) return TRUE;
    HWND parent = GetParent(hwnd);
    GetWindowRect(hwnd, &rect);
    GetWindowTextW(hwnd, text, ARRAYSIZE(text));
    if (list > 1 && IsWindowVisible(hwnd))
    {
        /* Diagnostic dump when no PropertyManager sheet was recognised. */
        WCHAR ptext[64] = {0}, gtext[64] = {0};
        HWND grand = parent ? GetParent(parent) : NULL;
        if (parent) GetWindowTextW(parent, ptext, ARRAYSIZE(ptext));
        if (grand) GetWindowTextW(grand, gtext, ARRAYSIZE(gtext));
        printf("any_button hwnd=%p id=%ld rect=%ld,%ld,%ld,%ld parent=%ls grandparent=%ls text=%ls\n",
               (void *)hwnd, (long)GetDlgCtrlID(hwnd), rect.left, rect.top, rect.right, rect.bottom,
               ptext, gtext, text);
    }
    if (parent_titled(parent, L"Dve sheet") && IsWindowVisible(hwnd) && button_count < 64)
    {
        buttons[button_count++] = hwnd;
        if (list) printf("pm_button hwnd=%p id=%ld rect=%ld,%ld,%ld,%ld enabled=%d text=%ls\n",
                         (void *)hwnd, (long)GetDlgCtrlID(hwnd), rect.left, rect.top, rect.right,
                         rect.bottom, IsWindowEnabled(hwnd), text);
    }
    else if (parent && parent_titled(GetParent(parent), L"dvePage ScrollView") && IsWindowVisible(hwnd))
    {
        header_count++;
        header_zero += rect.right - rect.left <= 0;
        if (list) printf("pm_header hwnd=%p width=%ld height=%ld text=%ls\n", (void *)hwnd,
                         rect.right - rect.left, rect.bottom - rect.top, text);
    }
    return TRUE;
}

static BOOL CALLBACK visit_top(HWND hwnd, LPARAM list)
{
    DWORD owner = 0;
    GetWindowThreadProcessId(hwnd, &owner);
    if (owner == pid) EnumChildWindows(hwnd, visit_child, list);
    return TRUE;
}

static BOOL icon_button(HWND hwnd, RECT *rect)
{
    LONG width, height;
    if (!GetWindowRect(hwnd, rect)) return FALSE;
    width = rect->right - rect->left;
    height = rect->bottom - rect->top;
    return height >= 16 && width * 2 <= height * 3 && height * 2 <= width * 3;
}

static HWND find_target(const WCHAR *action)
{
    HWND accept = NULL, cancel = NULL;
    RECT a, r, sheet;
    LONG row_top = LONG_MAX;
    for (int i = 0; i < button_count; i++)
        if (GetDlgCtrlID(buttons[i]) == PM_ACCEPT_ID) accept = buttons[i];
    if (!accept)
    {
        /* Topmost row whose leftmost button sits in the left half of the sheet. */
        for (int i = 0; i < button_count; i++)
        {
            if (!icon_button(buttons[i], &r) || !GetWindowRect(GetParent(buttons[i]), &sheet)) continue;
            if (r.left >= (sheet.left + sheet.right) / 2 || r.top >= row_top) continue;
            row_top = r.top;
        }
        for (int i = 0; i < button_count; i++)
        {
            if (!icon_button(buttons[i], &r) || labs(r.top - row_top) > 4) continue;
            if (!accept || (GetWindowRect(accept, &a) && r.left < a.left)) accept = buttons[i];
        }
    }
    if (!accept || !GetWindowRect(accept, &a)) return NULL;
    /* Cancel is the nearest visible button right of OK on the same row. */
    for (int i = 0; i < button_count; i++)
    {
        if (buttons[i] == accept || !icon_button(buttons[i], &r)) continue;
        if (labs(r.top - a.top) > 4 || r.left <= a.left) continue;
        RECT b;
        if (!cancel || (GetWindowRect(cancel, &b) && r.left < b.left)) cancel = buttons[i];
    }
    return wcscmp(action, L"accept") ? cancel : accept;
}

typedef struct { HWND window[2]; unsigned int count[2]; } BossControls;

static BOOL CALLBACK find_boss_control(HWND hwnd, LPARAM argument)
{
    BossControls *found = (BossControls *)argument;
    int id = GetDlgCtrlID(hwnd);
    WCHAR kind[16];
    if ((id != 4900 && id != 4903) || !GetClassNameW(hwnd, kind, ARRAYSIZE(kind)) ||
        wcscmp(kind, L"Button") || !parent_titled(GetParent(hwnd), L"Dve sheet")) return TRUE;
    unsigned int index = id == 4903;
    found->window[index] = hwnd;
    found->count[index]++;
    return TRUE;
}

/* Keep the screenshot coordinate mapping in the same DPI context as the child rectangles. */
static int inspect_frame(const WCHAR *argument)
{
    WCHAR *end;
    DWORD owner = 0;
    RECT rect;
    HWND frame = (HWND)(ULONG_PTR)wcstoull(argument, &end, 10);
    if (*end || !frame || !GetWindowThreadProcessId(frame, &owner) || owner != pid ||
        GetAncestor(frame, GA_ROOT) != frame || !IsWindowVisible(frame) || IsIconic(frame) ||
        !GetWindowRect(frame, &rect)) return 8;
    printf("pm_frame hwnd=%p rect=%ld,%ld,%ld,%ld dpi=%u\n",
           (void *)frame, rect.left, rect.top, rect.right, rect.bottom, GetDpiForWindow(frame));
    BossControls found = {0};
    EnumChildWindows(frame, find_boss_control, (LPARAM)&found);
    const WCHAR *actions[] = {L"accept", L"cancel"};
    for (unsigned int i = 0; i < ARRAYSIZE(actions); i++)
    {
        HWND target = found.window[i];
        RECT target_rect, clip;
        if (found.count[i] != 1)
        {
            printf("pm_control key=%ls matches=%u\n", actions[i], found.count[i]);
            continue;
        }
        if (!GetWindowRect(target, &target_rect)) return 8;
        clip = target_rect;
        for (HWND ancestor = GetParent(target); ancestor; ancestor = GetParent(ancestor))
        {
            RECT parent_rect;
            POINT top_left, bottom_right;
            if (!GetClientRect(ancestor, &parent_rect)) return 8;
            top_left = (POINT){parent_rect.left, parent_rect.top};
            bottom_right = (POINT){parent_rect.right, parent_rect.bottom};
            if (!ClientToScreen(ancestor, &top_left) || !ClientToScreen(ancestor, &bottom_right)) return 8;
            parent_rect = (RECT){top_left.x, top_left.y, bottom_right.x, bottom_right.y};
            IntersectRect(&clip, &clip, &parent_rect);
            if (ancestor == frame) break;
        }
        POINT center = {(target_rect.left + target_rect.right) / 2, (target_rect.top + target_rect.bottom) / 2};
        printf("pm_control key=%ls hwnd=%p id=%ld rect=%ld,%ld,%ld,%ld clip=%ld,%ld,%ld,%ld "
               "visible=%d enabled=%d hit=%d parent=%p previous=%p style=%lx exstyle=%lx\n",
               actions[i], (void *)target, (long)GetDlgCtrlID(target), target_rect.left, target_rect.top,
               target_rect.right, target_rect.bottom, clip.left, clip.top, clip.right, clip.bottom,
               IsWindowVisible(target), IsWindowEnabled(target), WindowFromPoint(center) == target,
               (void *)GetParent(target), (void *)GetWindow(target, GW_HWNDPREV),
               (unsigned long)GetWindowLongW(target, GWL_STYLE), (unsigned long)GetWindowLongW(target, GWL_EXSTYLE));
    }
    return 0;
}

static BOOL send_mouse(DWORD flags, LONG x, LONG y)
{
    INPUT input = {.type = INPUT_MOUSE};
    LONG left = GetSystemMetrics(SM_XVIRTUALSCREEN), top = GetSystemMetrics(SM_YVIRTUALSCREEN);
    LONG width = GetSystemMetrics(SM_CXVIRTUALSCREEN), height = GetSystemMetrics(SM_CYVIRTUALSCREEN);
    input.mi.dx = (LONG)(((x - left) * 65535LL + width / 2) / (width - 1));
    input.mi.dy = (LONG)(((y - top) * 65535LL + height / 2) / (height - 1));
    input.mi.dwFlags = flags | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK;
    if (SendInput(1, &input, sizeof(input)) == 1) return TRUE;
    fprintf(stderr, "SendInput failed: %lu\n", (unsigned long)GetLastError());
    return FALSE;
}

/* Restrict hardware input to the observed, unobscured button of the QA page.
 * A command change or recycled HWND must never click through to the document. */
static BOOL page_target(HWND button, int id, POINT pt)
{
    DWORD process = 0;
    WCHAR name[32];
    HWND parent = GetParent(button), root = GetAncestor(button, GA_ROOT);
    return GetWindowThreadProcessId(button, &process) && process == pid &&
           root && GetDpiForWindow(root) == 192 && !IsIconic(root) && IsWindowEnabled(root) &&
           GetClassNameW(button, name, ARRAYSIZE(name)) && !wcscmp(name, L"Button") &&
           GetDlgCtrlID(button) == id && parent && parent_titled(GetParent(parent), L"dvePage ScrollView") &&
           IsWindowVisible(button) && IsWindowEnabled(button) && WindowFromPoint(pt) == button;
}

static int press_control(const WCHAR *handle, const WCHAR *ident)
{
    WCHAR *end;
    POINT pt, actual;
    RECT rect;
    HWND target = (HWND)(UINT_PTR)wcstoull(handle, &end, 10);
    if (!target || *end || errno || !GetWindowRect(target, &rect)) return 8;
    long id = wcstol(ident, &end, 10);
    if (id <= 0 || *end || errno) return 8;
    pt.x = (rect.left + rect.right) / 2;
    pt.y = (rect.top + rect.bottom) / 2;
    if (!page_target(target, id, pt) || !send_mouse(MOUSEEVENTF_MOVE, pt.x, pt.y)) return 9;
    Sleep(90);
    if (!GetCursorPos(&actual) || !page_target(target, id, actual)) return 10;
    if (!send_mouse(MOUSEEVENTF_LEFTDOWN, actual.x, actual.y)) return 11;
    Sleep(55);
    if (!send_mouse(MOUSEEVENTF_LEFTUP, actual.x, actual.y)) return 12;
    return 0;
}

/* Only the QA copy's system options sheet. Its modal COM call is outstanding,
 * so a second request through the same COM bridge would deadlock. */
static int options_action(const WCHAR *handle, const WCHAR *action)
{
    DWORD process = 0;
    WCHAR name[48], *end;
    HWND dialog = (HWND)(UINT_PTR)wcstoull(handle, &end, 10), tree, cancel;
    if (!dialog || *end || errno || !GetWindowThreadProcessId(dialog, &process) ||
        process != pid || !IsWindowVisible(dialog) || !IsWindowEnabled(dialog) ||
        GetDpiForWindow(dialog) != 192 || !GetClassNameW(dialog, name, ARRAYSIZE(name)) ||
        wcscmp(name, L"#32770") || !GetDlgItem(dialog, 1849) || !GetDlgItem(dialog, 1904)) return 8;
    tree = GetDlgItem(dialog, 80);
    if (!tree || !GetClassNameW(tree, name, ARRAYSIZE(name)) || wcscmp(name, L"SysTreeView32")) return 9;
    if (!wcscmp(action, L"down") && IsWindowVisible(tree) && IsWindowEnabled(tree))
        return !(PostMessageW(tree, WM_KEYDOWN, VK_DOWN, 0x1500001) &&
                 PostMessageW(tree, WM_KEYUP, VK_DOWN, 0xc1500001));
    cancel = GetDlgItem(dialog, IDCANCEL);
    if (!wcscmp(action, L"cancel") && cancel && IsWindowVisible(cancel) && IsWindowEnabled(cancel) &&
        GetClassNameW(cancel, name, ARRAYSIZE(name)) && !wcscmp(name, L"Button") &&
        GetWindowTextW(cancel, name, ARRAYSIZE(name)) && wcsstr(name, L"Cancel"))
        return !PostMessageW(cancel, BM_CLICK, 0, 0);
    return 10;
}

static BOOL CALLBACK print_top(HWND hwnd, LPARAM unused)
{
    WCHAR cls[64] = {0}, text[128] = {0}, image[MAX_PATH] = L"?";
    DWORD owner = 0, size = ARRAYSIZE(image);
    RECT rect;
    (void)unused;
    if (!IsWindowVisible(hwnd)) return TRUE;
    GetWindowThreadProcessId(hwnd, &owner);
    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, owner);
    if (process)
    {
        QueryFullProcessImageNameW(process, 0, image, &size);
        CloseHandle(process);
    }
    GetClassNameW(hwnd, cls, ARRAYSIZE(cls));
    GetWindowTextW(hwnd, text, ARRAYSIZE(text));
    GetWindowRect(hwnd, &rect);
    printf("window hwnd=%p pid=%lu class=%ls rect=%ld,%ld,%ld,%ld enabled=%d image=%ls title=%ls\n",
           (void *)hwnd, (unsigned long)owner, cls, rect.left, rect.top, rect.right, rect.bottom,
           IsWindowEnabled(hwnd), image, text);
    return TRUE;
}

int wmain(int argc, WCHAR **argv)
{
    WCHAR *end;
    if (argc < 3) return 2;
    errno = 0;
    pid = wcstoul(argv[1], &end, 10);
    if (*end || errno) return 2;
    if (!SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)) return 4;
    if (!wcscmp(argv[2], L"windows")) return !EnumWindows(print_top, 0);
    if (!pid) return 2;
    if (argc == 5 && !wcscmp(argv[2], L"press")) return press_control(argv[3], argv[4]);
    if (argc == 5 && !wcscmp(argv[2], L"options")) return options_action(argv[3], argv[4]);
    if (argc == 4 && !wcscmp(argv[2], L"inspect")) return inspect_frame(argv[3]);
    BOOL list = !wcscmp(argv[2], L"list");
    EnumWindows(visit_top, list);
    printf("pm_state buttons=%d headers=%d zero_width_headers=%d\n", button_count, header_count, header_zero);
    if (list)
    {
        HWND accept = find_target(L"accept"), cancel = find_target(L"cancel");
        if (accept) printf("pm_accept hwnd=%p id=%ld\n", (void *)accept, (long)GetDlgCtrlID(accept));
        if (cancel) printf("pm_cancel hwnd=%p id=%ld\n", (void *)cancel, (long)GetDlgCtrlID(cancel));
        if (!button_count) EnumWindows(visit_top, 2);
        return 0;
    }
    if (argc != 4 || wcscmp(argv[2], L"click") || (wcscmp(argv[3], L"accept") && wcscmp(argv[3], L"cancel")))
        return 2;

    HWND target = find_target(argv[3]);
    RECT rect;
    if (!target || !GetWindowRect(target, &rect)) return 5;
    LONG x = (rect.left + rect.right) / 2, y = (rect.top + rect.bottom) / 2;
    /* Approach from below-right, as a hand does, ending on the centre. */
    for (int step = 8; step >= 0; step--)
    {
        send_mouse(MOUSEEVENTF_MOVE, x + step * 6, y + step * 4);
        Sleep(16);
    }
    Sleep(400);
    GUITHREADINFO gui = {.cbSize = sizeof(gui)};
    GetGUIThreadInfo(GetWindowThreadProcessId(target, NULL), &gui);
    printf("pm_click target=%p id=%ld at=%ld,%ld capture_before_press=%p\n", (void *)target,
           (long)GetDlgCtrlID(target), x, y, (void *)gui.hwndCapture);
    fflush(stdout);
    send_mouse(MOUSEEVENTF_LEFTDOWN, x, y);
    Sleep(90);
    send_mouse(MOUSEEVENTF_LEFTUP, x, y);
    return 0;
}
