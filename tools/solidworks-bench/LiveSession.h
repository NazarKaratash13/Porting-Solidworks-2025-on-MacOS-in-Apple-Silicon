#pragma once

#include <ocidl.h>

#define SESSION_EVENT "SWV3-EVENT/1\t"
enum { LIVE_REQUEST = WM_APP + 40, LIVE_END, LIVE_DIRTY };
enum { DIRTY_DOCUMENT = 1, DIRTY_COMMAND = 2, DIRTY_SELECTION = 4, DIRTY_GEOMETRY = 8 };
struct live_session { DWORD thread; HANDLE consumed; unsigned dirty; LONGLONG request_tick, event_tick; char request[16384]; };
struct notification { WCHAR *name; unsigned mask; };
struct observer {
    IDispatch dispatch;
    LONG references;
    IID iid;
    IConnectionPoint *point;
    DWORD cookie;
    struct live_session *session;
    DISPID ids[8];
    unsigned masks[8];
    unsigned count;
};

static HRESULT STDMETHODCALLTYPE event_query(IDispatch *iface, REFIID iid, void **out)
{
    struct observer *watch = (void *)iface;
    if (!out) return E_POINTER;
    *out = NULL;
    if (!IsEqualIID(iid, &IID_IUnknown) && !IsEqualIID(iid, &IID_IDispatch) &&
        !IsEqualIID(iid, &watch->iid)) return E_NOINTERFACE;
    *out = iface;
    IDispatch_AddRef(iface);
    return S_OK;
}

static ULONG STDMETHODCALLTYPE event_addref(IDispatch *iface)
{
    struct observer *watch = (void *)iface;
    return InterlockedIncrement(&watch->references);
}

static ULONG STDMETHODCALLTYPE event_release(IDispatch *iface)
{
    struct observer *watch = (void *)iface;
    LONG remaining = InterlockedDecrement(&watch->references);
    if (!remaining) free(watch);
    return remaining;
}

static HRESULT STDMETHODCALLTYPE event_type_count(IDispatch *iface, UINT *count)
{
    (void)iface;
    if (!count) return E_POINTER;
    *count = 0;
    return S_OK;
}

static HRESULT STDMETHODCALLTYPE event_type(IDispatch *iface, UINT index, LCID locale, ITypeInfo **info)
{
    (void)iface; (void)index; (void)locale;
    if (info) *info = NULL;
    return DISP_E_BADINDEX;
}

static HRESULT STDMETHODCALLTYPE event_names(IDispatch *iface, REFIID iid, LPOLESTR *names,
                                             UINT count, LCID locale, DISPID *ids)
{
    (void)iface; (void)iid; (void)names; (void)count; (void)locale; (void)ids;
    return DISP_E_UNKNOWNNAME;
}

static HRESULT STDMETHODCALLTYPE event_invoke(IDispatch *iface, DISPID id, REFIID iid, LCID locale,
                                              WORD flags, DISPPARAMS *args, VARIANT *result,
                                              EXCEPINFO *exception, UINT *badarg)
{
    struct observer *watch = (void *)iface;
    (void)iid; (void)locale; (void)flags; (void)args; (void)exception; (void)badarg;
    if (result) { VariantInit(result); V_VT(result) = VT_I4; V_I4(result) = 0; }
    struct live_session *session = watch->session;
    if (!session) return S_OK;
    for (unsigned index = 0; index < watch->count; ++index)
    {
        if (id != watch->ids[index]) continue;
        if (!session->dirty)
        {
            session->event_tick = dispatch_clock();
            PostThreadMessageW(session->thread, LIVE_DIRTY, 0, 0);
        }
        session->dirty |= watch->masks[index];
        break;
    }
    return S_OK;
}

static IDispatchVtbl observer_vtable = {
    event_query, event_addref, event_release, event_type_count, event_type, event_names, event_invoke
};

static ITypeLib *event_library(IDispatch *app)
{
    ITypeLib *library = NULL;
    ITypeInfo *info = NULL;
    UINT index = 0;
    if (SUCCEEDED(IDispatch_GetTypeInfo(app, 0, LOCALE_USER_DEFAULT, &info)) && info)
    {
        ITypeInfo_GetContainingTypeLib(info, &library, &index);
        ITypeInfo_Release(info);
    }
    if (!library)
        LoadTypeLibEx(L"C:\\Program Files\\SOLIDWORKS\\sldworks.tlb", REGKIND_NONE, &library);
    return library;
}

static ITypeInfo *event_interface(ITypeLib *library, const WCHAR *wanted)
{
    if (!library) return NULL;
    for (UINT index = 0; index < ITypeLib_GetTypeInfoCount(library); ++index)
    {
        BSTR name = NULL;
        ITypeInfo *type = NULL;
        ITypeLib_GetDocumentation(library, index, &name, NULL, NULL, NULL);
        if (name && !wcscmp(name, wanted)) ITypeLib_GetTypeInfo(library, index, &type);
        SysFreeString(name);
        if (type) return type;
    }
    return NULL;
}

static void stop_observing(struct observer **observer)
{
    struct observer *watch = *observer;
    if (!watch) return;
    *observer = NULL;
    watch->session = NULL;
    if (watch->point)
    {
        if (watch->cookie) IConnectionPoint_Unadvise(watch->point, watch->cookie);
        IConnectionPoint_Release(watch->point);
    }
    IDispatch_Release(&watch->dispatch);
}

static HRESULT observe_events(struct observer **observer, struct live_session *session, IDispatch *object,
                              ITypeLib *library, const WCHAR *interface_name,
                              const struct notification *notifications, unsigned count)
{
    ITypeInfo *type = event_interface(library, interface_name);
    if (!type) return E_NOINTERFACE;
    struct observer *watch = calloc(1, sizeof(*watch));
    if (!watch) { ITypeInfo_Release(type); return E_OUTOFMEMORY; }
    *observer = watch;
    watch->dispatch.lpVtbl = &observer_vtable;
    watch->references = 1;
    watch->session = session;
    TYPEATTR *attr = NULL;
    HRESULT status = ITypeInfo_GetTypeAttr(type, &attr);
    if (SUCCEEDED(status))
    {
        watch->iid = attr->guid;
        ITypeInfo_ReleaseTypeAttr(type, attr);
        for (unsigned i = 0; i < count && watch->count < ARRAYSIZE(watch->ids); ++i)
        {
            WCHAR *name = notifications[i].name;
            if (SUCCEEDED(ITypeInfo_GetIDsOfNames(type, &name, 1, &watch->ids[watch->count])))
                watch->masks[watch->count++] = notifications[i].mask;
        }
    }
    ITypeInfo_Release(type);
    IConnectionPointContainer *container = NULL;
    if (SUCCEEDED(status))
        status = watch->count ? IDispatch_QueryInterface(object, &IID_IConnectionPointContainer,
                                                         (void **)&container) : DISP_E_UNKNOWNNAME;
    if (SUCCEEDED(status))
    {
        status = IConnectionPointContainer_FindConnectionPoint(container, &watch->iid, &watch->point);
        IConnectionPointContainer_Release(container);
    }
    if (SUCCEEDED(status))
        status = IConnectionPoint_Advise(watch->point, (IUnknown *)&watch->dispatch, &watch->cookie);
    if (FAILED(status)) stop_observing(observer);
    return status;
}

static HRESULT observe_document(struct observer **observer, struct live_session *session,
                                IDispatch *app, ITypeLib *library)
{
    stop_observing(observer);
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return S_FALSE;
    LONG kind = 0;
    live_long(doc, L"GetType", NULL, 0, &kind);
    const WCHAR *interfaces[] = {L"DPartDocEvents", L"DAssemblyDocEvents", L"DDrawingDocEvents"};
    const struct notification events[] = {
        {L"NewSelectionNotify", DIRTY_SELECTION}, {L"ClearSelectionsNotify", DIRTY_SELECTION},
        {L"RegenPostNotify", DIRTY_GEOMETRY}, {L"RegenPostNotify2", DIRTY_GEOMETRY},
        {L"ActiveConfigChangePostNotify", DIRTY_GEOMETRY}
    };
    HRESULT status = kind >= 1 && kind <= 3
        ? observe_events(observer, session, doc, library, interfaces[kind - 1], events, ARRAYSIZE(events))
        : E_NOINTERFACE;
    IDispatch_Release(doc);
    return status;
}

static DWORD WINAPI session_input(void *argument)
{
    struct live_session *session = argument;
    while (fgets(session->request, sizeof(session->request), stdin))
    {
        if (!strchr(session->request, '\n'))
        {
            int character;
            do { character = fgetc(stdin); } while (character != EOF && character != '\n');
        }
        session->request_tick = !strncmp(session->request, "profile\t", 8) ? dispatch_clock() : 0;
        if (!PostThreadMessageW(session->thread, LIVE_REQUEST, 0, 0)) break;
        WaitForSingleObject(session->consumed, INFINITE);
    }
    PostThreadMessageW(session->thread, LIVE_END, 0, 0);
    return 0;
}

static int live_session(IDispatch *app)
{
    if (!app)
    {
        int status = live_error("No running SOLIDWORKS COM session in this Wine prefix", MK_E_UNAVAILABLE);
        putchar('\n');
        return status;
    }
    struct live_session session = {.thread = GetCurrentThreadId(), .consumed = CreateEventW(NULL, FALSE, FALSE, NULL)};
    if (!session.consumed) return 2;
    MSG message;
    PeekMessageW(&message, NULL, WM_USER, WM_USER, PM_NOREMOVE);
    HANDLE reader = CreateThread(NULL, 0, session_input, &session, 0, NULL);
    if (!reader) { CloseHandle(session.consumed); return 2; }

    struct observer *application = NULL, *document = NULL;
    ITypeLib *library = event_library(app);
    const struct notification events[] = {
        {L"ActiveDocChangeNotify", DIRTY_DOCUMENT}, {L"ActiveModelDocChangeNotify", DIRTY_DOCUMENT},
        {L"CommandOpenPreNotify", DIRTY_COMMAND}, {L"CommandCloseNotify", DIRTY_COMMAND}
    };
    HRESULT app_status = observe_events(&application, &session, app, library,
                                        L"DSldWorksEvents", events, ARRAYSIZE(events));
    HRESULT doc_status = observe_document(&document, &session, app, library);
    printf(SESSION_EVENT "{\"kind\":\"ready\",\"application_events\":\"0x%08lx\","
           "\"document_events\":\"0x%08lx\"}\n", (unsigned long)app_status, (unsigned long)doc_status);
    fflush(stdout);
    unsigned sequence = 0;
    int received;
    while ((received = GetMessageW(&message, NULL, 0, 0)) > 0)
    {
        if (!message.hwnd && message.message == LIVE_END) break;
        if (!message.hwnd && message.message == LIVE_REQUEST)
        {
            live_request(app, session.request, FALSE, session.request_tick);
            fflush(stdout);
            SetEvent(session.consumed);
        }
        else if (!message.hwnd && message.message == LIVE_DIRTY)
        {
            unsigned dirty = session.dirty;
            LONGLONG event_tick = session.event_tick;
            session.dirty = 0;
            printf(SESSION_EVENT "{\"kind\":\"invalidate\",\"sequence\":%u,\"mask\":%u,"
                   "\"document_events\":\"0x%08lx\",\"callback_to_publish_ns\":%.0f}\n",
                   ++sequence, dirty, (unsigned long)doc_status, dispatch_ns(dispatch_clock() - event_tick));
            fflush(stdout);
            if (dirty & DIRTY_DOCUMENT)
            {
                LONGLONG rebind = dispatch_clock();
                doc_status = observe_document(&document, &session, app, library);
                printf(SESSION_EVENT "{\"kind\":\"document-subscription\",\"hresult\":\"0x%08lx\",\"rebind_ns\":%.0f}\n",
                       (unsigned long)doc_status, dispatch_ns(dispatch_clock() - rebind));
                fflush(stdout);
            }
        }
        else DispatchMessageW(&message);
    }
    stop_observing(&document);
    stop_observing(&application);
    if (library) ITypeLib_Release(library);
    if (received <= 0) ExitProcess(2); /* No stack use after an unexpected message-pump exit. */
    WaitForSingleObject(reader, INFINITE);
    CloseHandle(reader);
    CloseHandle(session.consumed);
    return 0;
}
