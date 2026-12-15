#include <windows.h>
#include <stdio.h>
int main(void)
{
    HMENU parent = CreatePopupMenu(), child = CreatePopupMenu();
    MENUITEMINFOW info = {0};
    int count;
    BOOL destroyed, valid, read_parent, child_item;
    HMENU returned;
    if (!parent || !child || !AppendMenuW(child, MF_STRING, 101, L"child") ||
        !AppendMenuW(parent, MF_POPUP | MF_STRING, (UINT_PTR)child, L"submenu")) {
        printf("SETUP_FAILED %lu\n", GetLastError()); return 2;
    }
    destroyed = DestroyMenu(child);
    valid = IsMenu(child);
    returned = GetSubMenu(parent, 0);
    info.cbSize = sizeof(info);
    info.fMask = MIIM_SUBMENU;
    read_parent = GetMenuItemInfoW(parent, 0, TRUE, &info);
    count = GetMenuItemCount(child);
    child_item = GetMenuItemInfoW(child, 0, TRUE, &info);
    printf("destroy=%d valid=%d parent_read=%d parent_retains=%d submenu_retains=%d count=%d child_read=%d\n",
           destroyed, valid, read_parent, info.hSubMenu == child, returned == child, count, child_item);
    if (!DestroyMenu(parent)) return 3;
    return destroyed && !valid && read_parent && info.hSubMenu == child && returned == child && count == -1 && !child_item ? 0 : 1;
}
