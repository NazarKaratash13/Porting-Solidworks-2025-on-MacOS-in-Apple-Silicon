"""Compile the two actual narrow invalidation helpers from the candidate into a fixture."""
from pathlib import Path
import subprocess as sp
import tempfile
import sys

source=Path(sys.argv[1]).read_text()
a=source.index("static HWND sw_taskpane_visibility_frame(")
b=source.index("/* MFC can request an Auto Hider",a)
funcs=source[a:b]
stubs=r'''
#include <assert.h>
#include <stddef.h>
typedef unsigned long DWORD_PTR;
typedef int BOOL;
typedef int HWND;
typedef struct { int x,y; } POINT;
typedef struct { int left,top,right,bottom; } RECT;
struct ratio {int num,den;};
enum {GWLP_ID=1,GA_ROOT=2,RDW_INVALIDATE=1,RDW_ERASE=4,RDW_ALLCHILDREN=128};
static RECT invalidate;
static int redraws=0, flags=0, visible=1;
static DWORD_PTR get_window_long(HWND w,int what){assert(what==GWLP_ID);return w==2?59465:w==5?59421:0;}
static BOOL sw_is_auto_hider(HWND w){return w==4;}
static HWND NtUserGetAncestor(HWND w,int what){assert(what==GA_ROOT);return w<=5?1:6;}
static BOOL sw_resize_frame(HWND w){return w==1;}
static BOOL NtUserIsWindowVisible(HWND w){return w==1&&visible;}
static struct ratio get_thread_dpi(void){return (struct ratio){192,1};}
static BOOL get_client_rect(HWND w,RECT *r,struct ratio d){
 assert(w==1&&d.num==192);*r=(RECT){0,0,1800,1080};return 1;
}
static void map_window_points(HWND from,HWND to,POINT *p,int n,struct ratio d){
 assert(from==0&&to==1&&n==2&&d.num==192);
 for(int i=0;i<n;++i){p[i].x-=50;p[i].y-=40;}
}
static BOOL intersect_rect(RECT *out,const RECT *a,const RECT *b){
 RECT r={a->left>b->left?a->left:b->left,a->top>b->top?a->top:b->top,
         a->right<b->right?a->right:b->right,a->bottom<b->bottom?a->bottom:b->bottom};
 *out=r;return r.left<r.right&&r.top<r.bottom;
}
static void NtUserRedrawWindow(HWND frame,const RECT *r,void *region,int f){
 assert(frame==1&&r&&region==NULL);invalidate=*r;flags=f;++redraws;
}
#define TRACE(...) do{}while(0)
'''
test=r'''
int main(void){
 assert(sw_taskpane_visibility_frame(1)==0);
 assert(sw_taskpane_visibility_frame(2)==1);
 assert(sw_taskpane_visibility_frame(3)==0);
 assert(sw_taskpane_visibility_frame(4)==1);
 assert(sw_taskpane_visibility_frame(5)==1);
 assert(sw_taskpane_visibility_frame(8)==0);
 sw_invalidate_taskpane_footprint(1,(RECT){1610,140,1880,900});
 assert(redraws==1&&flags==(RDW_INVALIDATE|RDW_ERASE|RDW_ALLCHILDREN));
 assert(invalidate.left==1560&&invalidate.top==100&&invalidate.right==1800&&invalidate.bottom==860);
 sw_invalidate_taskpane_footprint(1,(RECT){4000,4040,4200,4190});
 assert(redraws==1);
#ifdef TEST_VACATED
 sw_invalidate_taskpane_vacated(1,(RECT){1610,140,1880,900},(RECT){1720,140,1990,900});
 assert(redraws==2 && invalidate.left==1560 && invalidate.right==1670 && invalidate.bottom==860);
 sw_invalidate_taskpane_vacated(1,(RECT){1610,140,1880,900},(RECT){1610,140,1880,900});
 assert(redraws==2);
 sw_invalidate_taskpane_vacated(1,(RECT){1610,140,1880,900},(RECT){4000,4040,4200,4190});
 assert(redraws==3 && invalidate.left==1560 && invalidate.right==1800);
 redraws=1;
#endif
 visible=0;
 sw_invalidate_taskpane_footprint(1,(RECT){1610,140,1790,900});
 assert(redraws==1);
}
'''
with tempfile.TemporaryDirectory(prefix='task-pane-visibility-') as name:
 d=Path(name);p=d/'t.c';binary=d/'test'
 p.write_text(stubs+funcs+test)
 flags=['-DTEST_VACATED'] if 'static void sw_invalidate_taskpane_vacated(' in funcs else []
 sp.run(['/usr/bin/clang','-Wall','-Wextra','-Werror','-std=c17',*flags,str(p),'-o',str(binary)],check=True)
 sp.run([binary],check=True)
print('Known dock windows, DPI-to-client clipping, empty and hidden regions: passed.')
