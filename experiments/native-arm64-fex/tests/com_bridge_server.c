/* Stands in for SOLIDWORKS in test_com_bridge.py: an automation server with a frame window, a method that
 * never returns while its thread goes on handling messages, and a count of the references held from outside.
 *
 * It prints "ready", then "held N" whenever the count changes. Built as SLDWORKS.exe. */
#define COBJMACROS
#include <windows.h>
#include <ole2.h>
#include <stdio.h>
#include <wchar.h>

static LONG references = 1, held;
static const WCHAR *const names[] = {L"RevisionNumber", L"Block"};

/* COM tells the object through this interface how many references other processes have to it. The object's
 * own count would not do: COM keeps some of its own while a call runs. */
static HRESULT WINAPI outside_query(IExternalConnection *self, REFIID iid, void **out);
static ULONG WINAPI outside_add_ref(IExternalConnection *self) { (void)self; return InterlockedIncrement(&references); }
static ULONG WINAPI outside_release(IExternalConnection *self) { (void)self; return InterlockedDecrement(&references); }
static DWORD WINAPI connected(IExternalConnection *self, DWORD kind, DWORD reserved)
{
    (void)self; (void)reserved;
    return kind & EXTCONN_STRONG ? InterlockedIncrement(&held) : held;
}
static DWORD WINAPI disconnected(IExternalConnection *self, DWORD kind, DWORD reserved, BOOL last_closes)
{
    (void)self; (void)reserved; (void)last_closes;
    return kind & EXTCONN_STRONG ? InterlockedDecrement(&held) : held;
}
static IExternalConnectionVtbl outside_table = {outside_query, outside_add_ref, outside_release, connected, disconnected};
static IExternalConnection outside = {&outside_table};

static HRESULT WINAPI query(IDispatch *self, REFIID iid, void **out)
{
    if (IsEqualGUID(iid, &IID_IExternalConnection)) {
        *out = &outside;
        IDispatch_AddRef(self);
        return S_OK;
    }
    if (!IsEqualGUID(iid, &IID_IUnknown) && !IsEqualGUID(iid, &IID_IDispatch))
        return *out = NULL, E_NOINTERFACE;
    *out = self;
    IDispatch_AddRef(self);
    return S_OK;
}
static ULONG WINAPI add_ref(IDispatch *self) { (void)self; return InterlockedIncrement(&references); }
static ULONG WINAPI release(IDispatch *self) { (void)self; return InterlockedDecrement(&references); }
static HRESULT WINAPI type_count(IDispatch *self, UINT *count) { (void)self; *count = 0; return S_OK; }
static HRESULT WINAPI type_info(IDispatch *self, UINT i, LCID l, ITypeInfo **out)
{
    (void)self; (void)i; (void)l;
    *out = NULL;
    return E_NOTIMPL;
}
static HRESULT WINAPI ids(IDispatch *self, REFIID iid, LPOLESTR *name, UINT count, LCID l, DISPID *id)
{
    (void)self; (void)iid; (void)count; (void)l;
    for (UINT i = 0; i < ARRAYSIZE(names); ++i)
        if (!_wcsicmp(name[0], names[i])) return *id = (DISPID)i + 1, S_OK;
    return *id = DISPID_UNKNOWN, DISP_E_UNKNOWNNAME;
}

static void show(void)
{
    static LONG shown = -1;
    if (held == shown) return;
    shown = held;
    printf("held %ld\n", shown);
    fflush(stdout);
}

static void messages(void)
{
    MSG message;
    while (GetMessageW(&message, NULL, 0, 0) > 0) {
        if (message.message == WM_TIMER) show();
        DispatchMessageW(&message);
    }
}

static HRESULT WINAPI invoke(IDispatch *self, DISPID id, REFIID iid, LCID l, WORD flags, DISPPARAMS *arguments,
                             VARIANT *result, EXCEPINFO *exception, UINT *wrong)
{
    (void)self; (void)iid; (void)l; (void)flags; (void)arguments; (void)exception; (void)wrong;
    if (id == 2) { /* as a modal dialog that nobody ends */
        printf("blocked\n");
        fflush(stdout);
        messages();
    }
    if (result) {
        V_VT(result) = VT_BSTR;
        V_BSTR(result) = SysAllocString(L"33.5.0");
    }
    return S_OK;
}

static IDispatchVtbl table = {query, add_ref, release, type_count, type_info, ids, invoke};
static IDispatch object = {&table};

static HRESULT WINAPI outside_query(IExternalConnection *self, REFIID iid, void **out)
{
    (void)self;
    return query(&object, iid, out);
}

int main(void)
{
    static const WCHAR id[] = L"{B1F8C3A2-6D0E-4E0B-9C1D-5A7E2F4D9B60}"; /* of this test only */
    WNDCLASSW window = {.lpfnWndProc = DefWindowProcW, .lpszClassName = L"Afx:test"};
    CLSID clsid;
    DWORD cookie;
    CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (RegSetValueW(HKEY_CLASSES_ROOT, L"SldWorks.Application\\CLSID", REG_SZ, id, sizeof(id)) ||
        CLSIDFromString(id, &clsid))
        return 1;
    RegisterClassW(&window);
    if (!CreateWindowW(L"Afx:test", L"frame", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 0, 0, 300, 200, NULL, NULL, NULL, NULL))
        return 2;
    if (FAILED(RegisterActiveObject((IUnknown *)&object, &clsid, ACTIVEOBJECT_WEAK, &cookie))) return 3;
    SetTimer(NULL, 0, 100, NULL);
    printf("ready\n");
    show();
    messages();
    return 0;
}
