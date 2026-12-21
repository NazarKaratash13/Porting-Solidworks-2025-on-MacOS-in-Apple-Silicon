/* Exercise both compatibility modes on the same rebuilt Wine. No SOLIDWORKS or UI required. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

#define CHECK(test) do { if (!(test)) { fprintf(stderr, "line %d: %s\n", __LINE__, #test); return 1; } } while (0)

static BOOL links(HMENU parent, HMENU expected)
{
    MENUITEMINFOW info = {.cbSize = sizeof(info), .fMask = MIIM_SUBMENU | MIIM_STATE | MIIM_DATA};
    WCHAR title[32];
    return GetSubMenu(parent, 0) == expected &&
           GetMenuItemInfoW(parent, 0, TRUE, &info) && info.hSubMenu == expected &&
           (info.fState & MFS_DISABLED) && info.dwItemData == 71 &&
           GetMenuStringW(parent, 0, title, ARRAYSIZE(title), MF_BYPOSITION) && !wcscmp(title, L"View");
}

int main(int argc, char **argv)
{
    HMENU parent = CreateMenu(), child = CreatePopupMenu(), other = CreatePopupMenu();
    MENUITEMINFOW item = {.cbSize = sizeof(item), .fMask = MIIM_DATA, .dwItemData = 71};
    CHECK(argc == 2 && (!strcmp(argv[1], "on") || !strcmp(argv[1], "off")));
    CHECK(parent && child && other);
    CHECK(AppendMenuW(child, MF_STRING, 101, L"First"));
    CHECK(AppendMenuW(parent, MF_POPUP | MF_STRING | MF_GRAYED, (UINT_PTR)child, L"View"));
    CHECK(SetMenuItemInfoW(parent, 0, TRUE, &item));
    CHECK(AppendMenuW(parent, MF_STRING, 102, L"Second"));
    CHECK(links(parent, child) && GetMenuItemCount(child) == 1);
    CHECK(DestroyMenu(child) && !IsMenu(child));
    CHECK(links(parent, child));
    CHECK(GetMenuItemCount(parent) == 2 && GetMenuItemCount(parent) == 2);
    CHECK(GetMenuItemCount(other) == 0 && GetMenuItemCount(other) == 0);
    int expected = !strcmp(argv[1], "on") ? 0 : -1;
    CHECK(GetMenuItemCount(child) == expected && GetMenuItemCount(child) == expected);
    CHECK(GetMenuItemCount(child) == -1);
    CHECK(!GetMenuItemInfoW(child, 0, TRUE, &item));
    CHECK(GetMenuItemID(parent, 1) == 102 && !GetSubMenu(parent, 1));
    item.fMask = MIIM_SUBMENU;
    item.hSubMenu = other;
    CHECK(SetMenuItemInfoW(parent, 0, TRUE, &item) && links(parent, other));
    CHECK(GetMenuItemCount(other) == 0);
    CHECK(GetSubMenu(parent, 0) == other && DestroyMenu(other));
    CHECK(GetMenuItemCount(other) == -1); /* ordinary destruction */
    CHECK(DestroyMenu(parent) && !IsMenu(other));
    printf("PASS mode=%s walk=%d invalid_count=-1 parent_intact=1 replacement=1\n", argv[1], expected);
    return 0;
}
