/* A self-contained Win32 control for pinned Wine menu positioning.
 * Opens and dismisses ONLY its own synthetic menu and window. */
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <stdio.h>
#include <wchar.h>

enum {ID_DYNAMIC=1201, OBSERVE_TIMER=21};
static int flavor, draw_count, measure_count, init_count, open_count;
static HWND owner;
static HMENU target;
static RECT aperture;
static BOOL measured_position;
static LARGE_INTEGER clock_hz, begin;
static double since(void){
    LARGE_INTEGER q; QueryPerformanceCounter(&q);
    return 1000.0*(double)(q.QuadPart-begin.QuadPart)/clock_hz.QuadPart;
}
static LRESULT CALLBACK wndproc(HWND w,UINT m,WPARAM wp,LPARAM lp)
{
    switch(m){
    case WM_TIMER:
        if(wp==OBSERVE_TIMER){
            GUITHREADINFO g={0};g.cbSize=sizeof(g);
            BOOL menu=GetGUIThreadInfo(GetCurrentThreadId(),&g)&&
                      !!(g.flags&(GUI_INMENUMODE|GUI_POPUPMENUMODE));
            RECT item;
            if(menu && !measured_position && GetMenuItemRect(w,target,0,&item)){
                measured_position=TRUE;
                ++open_count;
                printf("popup-visible first_ms=%.3f owner=%d pos=%ld,%ld reference=%ld,%ld\n",
                       since(),g.hwndMenuOwner==w,item.left,item.top,aperture.left,aperture.bottom);
                fflush(stdout);
                KillTimer(w,OBSERVE_TIMER);
                PostMessageW(w,WM_CANCELMODE,0,0);
            } else if(since()>1500) {
                KillTimer(w,OBSERVE_TIMER); PostMessageW(w,WM_CANCELMODE,0,0);
            }
            return 0;
        }
        break;
    case WM_INITMENUPOPUP:
        if((HMENU)wp==target){
            ++init_count;
            if(!flavor){
                BOOL ok=ModifyMenuW(target,0,MF_BYPOSITION|MF_STRING,ID_DYNAMIC,L"Dynamic menu item");
                printf("init-mutated=%d %.3f\n",ok,since());
            }
        }
        break;
    case WM_MEASUREITEM:{
        MEASUREITEMSTRUCT *p=(MEASUREITEMSTRUCT*)lp;
        if(p->CtlType==ODT_MENU && p->itemID==ID_DYNAMIC){
            ++measure_count;p->itemWidth=176;p->itemHeight=26;
            printf("owner-measure %.3f\n",since());
            return TRUE;
        }
        break;}
    case WM_DRAWITEM:{
        DRAWITEMSTRUCT *p=(DRAWITEMSTRUCT*)lp;
        if(p->CtlType==ODT_MENU && p->itemID==ID_DYNAMIC){
            ++draw_count;
            FillRect(p->hDC,&p->rcItem,GetSysColorBrush(COLOR_MENU));
            DrawTextW(p->hDC,L"Owner draw fixture",-1,&p->rcItem,DT_LEFT|DT_VCENTER|DT_SINGLELINE);
            printf("owner-draw %.3f\n",since());fflush(stdout);
            return TRUE;
        }
        break;}
    }
    return DefWindowProcW(w,m,wp,lp);
}

static int sample(int mode)
{
    flavor=mode;measured_position=FALSE;
    target=CreatePopupMenu();
    if(!target) return 1;
    if(!AppendMenuW(target, mode ? MF_OWNERDRAW : MF_STRING, ID_DYNAMIC, mode ? NULL:L"Before"))
        return 2;
    /* Use the synthetic main menu's rectangle as an anchor, as the upstream
       tests do. No global pointer input or menu attached to SOLIDWORKS. */
    HMENU bar=GetMenu(owner);
    if(!GetMenuItemRect(owner,bar,0,&aperture))return 3;
    QueryPerformanceCounter(&begin);
    if(!SetTimer(owner,OBSERVE_TIMER,12,NULL))return 4;
    TrackPopupMenuEx(target,TPM_LEFTALIGN|TPM_TOPALIGN|TPM_RETURNCMD,
                     aperture.left,aperture.bottom,owner,NULL);
    KillTimer(owner,OBSERVE_TIMER);
    DestroyMenu(target);target=NULL;
    return measured_position ? 0 : 5;
}
int wmain(void)
{
    if(!QueryPerformanceFrequency(&clock_hz))return 2;
    HINSTANCE inst=GetModuleHandleW(NULL);
    WNDCLASSW c={0};c.hInstance=inst;c.lpszClassName=L"SWV3MenuControl";c.lpfnWndProc=wndproc;
    c.hCursor=LoadCursorW(NULL,IDC_ARROW);c.hbrBackground=GetSysColorBrush(COLOR_WINDOW);
    if(!RegisterClassW(&c))return 2;
    HMENU bar=CreateMenu();
    if(!bar || !AppendMenuW(bar,MF_STRING,401,L"Fixture"))return 2;
    owner=CreateWindowExW(0,c.lpszClassName,L"SWV3 synthetic menu control",WS_OVERLAPPEDWINDOW,
                         CW_USEDEFAULT,CW_USEDEFAULT,580,420,NULL,bar,inst,NULL);
    if(!owner)return 2;
    ShowWindow(owner,SW_SHOWNORMAL);
    UpdateWindow(owner);
    int a=sample(0),b=sample(1);
    printf("summary dynamic=%d ownerdraw=%d init_count=%d measure=%d draw=%d visible=%d\n",
           a,b,init_count,measure_count,draw_count,open_count);
    DestroyWindow(owner);
    return a||b||init_count!=2||!measure_count||!draw_count||open_count!=2;
}
