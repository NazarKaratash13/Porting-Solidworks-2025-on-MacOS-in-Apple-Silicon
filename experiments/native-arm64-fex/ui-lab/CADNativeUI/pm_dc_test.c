/* No CAD data. Verify the lifetime of a checkbox cache DC in a private Wine prefix. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <stdio.h>
#include <string.h>

#define CHECK(test) do { if (!(test)) { fprintf(stderr,"line %d: %s\n",__LINE__,#test); return 1; } } while (0)

static int check_button(HWND parent, DWORD style, BOOL late)
{
    HWND button = CreateWindowW(L"Button", L"Control", WS_CHILD | style, 0, 0, 240, 40,
                                parent, NULL, NULL, NULL);
    CHECK(button && GetDpiForWindow(button) == 192);
    HDC dc = GetDCEx(button, NULL, DCX_CACHE);
    CHECK(dc);
    HFONT font = CreateFontW(-25, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, 0, 0, L"Arial");
    CHECK(font && SelectObject(dc, font));
    CHECK(ReleaseDC(button, dc));
    if (late)
    {
        CHECK(GetCurrentObject(dc, OBJ_FONT) == font);
        CHECK(SetTextColor(dc, RGB(5, 23, 109)) != CLR_INVALID);
        CHECK(TextOutW(dc, 0, 0, L"Caption", 7));
    }
    else CHECK(!TextOutW(dc, 0, 0, L"Caption", 7));
    HDC next = GetDCEx(button, NULL, DCX_CACHE);
    CHECK(next && next == dc && GetCurrentObject(next, OBJ_FONT) != font);
    CHECK(GetTextColor(next) != RGB(5, 23, 109));
    CHECK(ReleaseDC(button, next));
    CHECK(DestroyWindow(button));
    CHECK(!TextOutW(next, 0, 0, L"Caption", 7));
    CHECK(DeleteObject(font));
    return 0;
}

int main(int argc, char **argv)
{
    CHECK(argc == 2 && (!strcmp(argv[1], "on") || !strcmp(argv[1], "off")));
    BOOL opt = !strcmp(argv[1], "on");
    CHECK(SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2));
    HWND root = CreateWindowW(L"Static", L"dvePage ScrollView", WS_POPUP, 0, 0, 400, 200,
                              NULL, NULL, NULL, NULL);
    HWND page = CreateWindowW(L"Static", L"", WS_CHILD, 0, 0, 400, 200, root, NULL, NULL, NULL);
    CHECK(root && page);
    CHECK(!check_button(page, BS_AUTOCHECKBOX, opt));
    CHECK(!check_button(page, BS_AUTORADIOBUTTON, opt));
    CHECK(!check_button(page, BS_OWNERDRAW, FALSE));
    CHECK(!check_button(root, BS_AUTOCHECKBOX, FALSE));
    CHECK(SetWindowTextW(root, L"Other Page"));
    CHECK(!check_button(page, BS_AUTOCHECKBOX, FALSE));
    CHECK(DestroyWindow(root));
    printf("PASS mode=%s dpi=192 font_reset=1 detached=1 scope=1\n", argv[1]);
    return 0;
}
