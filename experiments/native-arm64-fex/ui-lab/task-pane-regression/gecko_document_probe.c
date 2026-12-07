/* Local synthetic HTML COM activation, no URL, navigation or external data. */
#define COBJMACROS
#define _WIN32_WINNT 0x0a00
#include <windows.h>
#include <mshtml.h>
#include <stdio.h>
#include <wchar.h>

static int file_readback(const WCHAR *name)
{
    HANDLE f=CreateFileW(name,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,
                         FILE_ATTRIBUTE_NORMAL,NULL);
    if(f==INVALID_HANDLE_VALUE){wprintf(L"expected fixture path not visible: %lu\n",GetLastError());return 2;}
    CloseHandle(f);
    return 0;
}
int wmain(int argc,WCHAR **argv)
{
    int staged=argc==2&&!wcscmp(argv[1],L"staged");
    if(argc!=2 || (!staged&&wcscmp(argv[1],L"baseline")) ||
       GetFileAttributesW(L"Z:\\egp-gecko-probe.allow")==INVALID_FILE_ATTRIBUTES)return 2;
    if(staged && (file_readback(L"Z:\\GeckoBundled\\VERSION")||
                  file_readback(L"Z:\\GeckoBundled\\xul.dll")))return 3;
    WCHAR data[1024],version[1152];
    DWORD size=GetEnvironmentVariableW(L"WINEDATADIR",data,1024);
    if(size&&size<1024){
        int n=swprintf(version,1152,L"%ls\\gecko\\wine-gecko-2.47.4-x86_64\\VERSION",data);
        wprintf(L"runtime WINEDATADIR=%ls candidate_exists=%d\n",data,
                n>0&&n<1152&&GetFileAttributesW(version)!=INVALID_FILE_ATTRIBUTES);
    }else wprintf(L"runtime WINEDATADIR not available in probe\n");
    HRESULT hr=CoInitializeEx(NULL,COINIT_APARTMENTTHREADED);
    if(FAILED(hr))return 4;
    CLSID cls;
    hr=CLSIDFromString(L"{25336920-03F9-11CF-8FD0-00AA00686F13}",&cls);
    IHTMLDocument2 *doc=NULL;
    if(SUCCEEDED(hr))hr=CoCreateInstance(&cls,NULL,CLSCTX_INPROC_SERVER,&IID_IHTMLDocument2,(void **)&doc);
    wprintf(L"HTMLDocument CoCreateInstance=0x%08lx document=%d\n",(unsigned long)hr,doc!=NULL);
    BOOL activated=SUCCEEDED(hr)&&doc!=NULL;
    if(doc){
        BSTR state=NULL;
        hr=IHTMLDocument2_get_readyState(doc,&state);
        wprintf(L"document readyState HRESULT=0x%08lx\n",(unsigned long)hr);
        SysFreeString(state);
        IHTMLDocument2_Release(doc);
    }
    HMODULE xul=GetModuleHandleW(L"xul.dll");
    wprintf(L"Gecko xul loaded=%d\n",xul!=NULL);
    fflush(stdout);
    CoUninitialize();
    return activated&&xul?0:5;
}
