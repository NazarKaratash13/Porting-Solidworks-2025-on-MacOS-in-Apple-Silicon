/*
 * CADNativeUI bridge: the guest half of the SOLIDWORKS menus in the macOS menu bar.
 *
 *   cadnativeui_bridge.exe
 *   cadnativeui_bridge.exe --open PATH...
 *
 * Started by the launcher next to SLDWORKS.exe; exits when SOLIDWORKS exits.
 * With --open it only hands PATH... to the bridge of the running session and
 * exits: the Mac launcher uses it when Finder opens documents while SOLIDWORKS runs.
 *
 * - SOLIDWORKS keeps its menu off the frame window (GetMenu is 0) and draws its
 *   own bar.  This asks IFrame::GetMenu for the current handle (it changes with
 *   the document type) and names it in the frame's window property
 *   "CADNativeUI.MenuBar", where WineMac reads it (winemac-native-menu.patch).
 *   The in-window bar is kept collapsed behind the SOLIDWORKS logo.
 * - Every call into SOLIDWORKS is served by its main thread whenever that thread
 *   pumps messages, also inside ExitApp: asking IFrame::GetMenu every 400 ms
 *   there left SOLIDWORKS rebuilding the menus of a half torn-down frame at
 *   100 % CPU after its window had closed.  The frame is therefore watched with
 *   plain Win32 calls, and GetMenu is asked only for a few ticks after the frame
 *   shows another document (its title changes), now and then as a fallback,
 *   and never while the frame is hidden or disabled by a modal dialog.
 * - WineMac hands over Finder panel results in WM_COPYDATA to the message-only
 *   window "CADNativeUI.Bridge": open, save as / export, Pack and Go.  They run
 *   through the SOLIDWORKS API as in tools/solidworks-v3-file-bridge.c, outside
 *   SOLIDWORKS's own message handling.
 * - With CADNATIVEUI_REALVIEW=1 (the launcher's Maximum graphics) a document that
 *   the frame shows for the first time gets RealView, a view setting that does not
 *   modify the document.
 *
 * Built with x86_64-w64-mingw32-gcc -municode (see build_bridge in build.py).
 */
#define COBJMACROS
#include <windows.h>
#include <oleauto.h>
#include <shellapi.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define POLL_MS 400
#define MENU_TICKS 3          /* GetMenu calls after a title change */
#define FALLBACK_TICKS 25     /* about every 10 s while nothing changes */
#define REQUEST_OPEN 1
#define REQUEST_SAVE_AS 2
#define REQUEST_PACK_AND_GO 3
#define WM_BRIDGE_REQUEST (WM_APP + 1)

static const GUID model_extension_iid = {0x99f4d4af,0xf268,0x4ee1,{0x8c,0x55,0x04,0x1f,0x7b,0xec,0xf8,0x79}};
static const WCHAR property_name[] = L"CADNativeUI.MenuBar";

static IDispatch *app, *frame;
static HWND frame_hwnd;
static LONG published_menu = -1;
static WCHAR frame_title[512];
static int menu_ticks = 5, idle_ticks;
static BOOL realview;

struct request
{
    ULONG_PTR kind;
    WCHAR text[1];
};

static HRESULT invoke(IDispatch *object, WCHAR *name, WORD flags, VARIANT *args, UINT count, VARIANT *result)
{
    DISPID id, named = DISPID_PROPERTYPUT;
    DISPPARAMS params = {args, NULL, count, 0};
    HRESULT hr = IDispatch_GetIDsOfNames(object, &IID_NULL, &name, 1, LOCALE_USER_DEFAULT, &id);
    VariantInit(result);
    if (FAILED(hr)) return hr;
    if (flags == DISPATCH_PROPERTYPUT)
    {
        params.rgdispidNamedArgs = &named;
        params.cNamedArgs = 1;
    }
    return IDispatch_Invoke(object, id, &IID_NULL, LOCALE_USER_DEFAULT, flags, &params, result, NULL, NULL);
}

static VARIANT integer(LONG value)
{
    VARIANT arg;
    VariantInit(&arg);
    V_VT(&arg) = VT_I4;
    V_I4(&arg) = value;
    return arg;
}

static VARIANT flag(BOOL value)
{
    VARIANT arg;
    VariantInit(&arg);
    V_VT(&arg) = VT_BOOL;
    V_BOOL(&arg) = value ? VARIANT_TRUE : VARIANT_FALSE;
    return arg;
}

static VARIANT string(const WCHAR *value)
{
    VARIANT arg;
    VariantInit(&arg);
    V_VT(&arg) = VT_BSTR;
    V_BSTR(&arg) = SysAllocString(value);
    return arg;
}

static VARIANT output_integer(LONG *value)
{
    VARIANT arg;
    VariantInit(&arg);
    V_VT(&arg) = VT_I4 | VT_BYREF;
    V_I4REF(&arg) = value;
    return arg;
}

static VARIANT no_object(void)
{
    VARIANT arg;
    VariantInit(&arg);
    V_VT(&arg) = VT_DISPATCH;
    V_DISPATCH(&arg) = NULL;
    return arg;
}

static BOOL get_long(IDispatch *object, WCHAR *name, WORD flags, LONG *value)
{
    VARIANT result;
    HRESULT hr = invoke(object, name, flags, NULL, 0, &result);
    BOOL ok = SUCCEEDED(hr) && SUCCEEDED(VariantChangeType(&result, &result, 0, VT_I4));
    if (ok) *value = V_I4(&result);
    VariantClear(&result);
    return ok;
}

/* SOLIDWORKS's own message box, owned by its frame. */
static void tell_user(const WCHAR *message)
{
    VARIANT result, args[] = {integer(2 /* swMbOk */), integer(1 /* swMbWarning */), string(message)};
    if (app) invoke(app, L"SendMsgToUser2", DISPATCH_METHOD, args, 3, &result);
    VariantClear(&result);
    VariantClear(&args[2]);
}

static const WCHAR *extension_of(const WCHAR *path)
{
    const WCHAR *slash = wcsrchr(path, L'\\'), *dot = wcsrchr(path, L'.');
    return dot && (!slash || dot > slash) ? dot : L"";
}

static LONG document_kind(const WCHAR *path)
{
    const WCHAR *ext = extension_of(path);
    if (!_wcsicmp(ext, L".sldprt")) return 1;
    if (!_wcsicmp(ext, L".sldasm")) return 2;
    if (!_wcsicmp(ext, L".slddrw")) return 3;
    return 0;
}

static BOOL one_of(const WCHAR *ext, const WCHAR *const *list)
{
    for (; *list; list++) if (!_wcsicmp(ext, *list)) return TRUE;
    return FALSE;
}

/* Native type of the document, or an export SOLIDWORKS offers for it. */
static BOOL can_save_as(const WCHAR *path, LONG kind, LONG *options)
{
    static const WCHAR *const model[] = {L".step", L".stp", L".igs", L".iges", L".x_t", L".x_b", L".stl", L".3mf",
                                         L".sat", L".wrl", L".eprt", L".easm", L".jpg", L".png", L".tif", NULL};
    static const WCHAR *const drawing[] = {L".pdf", L".dxf", L".dwg", L".edrw", L".jpg", L".png", L".tif", NULL};
    const WCHAR *ext = extension_of(path);

    if (document_kind(path) == kind) return TRUE;
    *options |= 2; /* swSaveAsOptions_Copy: an export does not rename the document */
    return kind == 3 ? one_of(ext, drawing) : (kind == 1 || kind == 2) && one_of(ext, model);
}

#define SW_STEP_AP 75 /* swUserPreferenceIntegerValue_e.swStepAP */

/* The Save As panel names .step AP214 and .stp AP203, as the SOLIDWORKS dialog
 * does; SOLIDWORKS writes the protocol of its STEP export option. */
static LONG step_protocol(const WCHAR *path)
{
    const WCHAR *ext = extension_of(path);
    return !_wcsicmp(ext, L".step") ? 214 : !_wcsicmp(ext, L".stp") ? 203 : 0;
}

static BOOL get_user_integer(LONG preference, LONG *value)
{
    VARIANT result, arg = integer(preference);
    BOOL ok = SUCCEEDED(invoke(app, L"GetUserPreferenceIntegerValue", DISPATCH_METHOD, &arg, 1, &result)) &&
              SUCCEEDED(VariantChangeType(&result, &result, 0, VT_I4));
    if (ok) *value = V_I4(&result);
    VariantClear(&result);
    return ok;
}

static void set_user_integer(LONG preference, LONG value)
{
    VARIANT result, args[] = {integer(value), integer(preference)};
    invoke(app, L"SetUserPreferenceIntegerValue", DISPATCH_METHOD, args, 2, &result);
    VariantClear(&result);
}

static IDispatch *active_document(void)
{
    VARIANT active;
    if (FAILED(invoke(app, L"ActiveDoc", DISPATCH_PROPERTYGET | DISPATCH_METHOD, NULL, 0, &active)) ||
        V_VT(&active) != VT_DISPATCH || !V_DISPATCH(&active))
    {
        VariantClear(&active);
        return NULL;
    }
    return V_DISPATCH(&active);
}

static BOOL document_is_saved(IDispatch *doc)
{
    VARIANT dirty;
    HRESULT hr = invoke(doc, L"GetSaveFlag", DISPATCH_METHOD, NULL, 0, &dirty);
    BOOL clean = SUCCEEDED(hr) && V_VT(&dirty) == VT_BOOL && !V_BOOL(&dirty);
    VariantClear(&dirty);
    return clean;
}

static void save_as(const WCHAR *path, LONG options)
{
    IDispatch *doc = active_document();
    VARIANT extension, result, args[7];
    LONG kind = 0, errors = 0, warnings = 0, protocol = step_protocol(path), saved_protocol = 0;
    WCHAR message[512];
    HRESULT hr = E_FAIL;

    if (!doc)
    {
        tell_user(L"There is no active document to save.");
        return;
    }
    options = (options & 2) | 1; /* swSaveAsOptions_Silent: the Finder panel already asked */
    if (!get_long(doc, L"GetType", DISPATCH_METHOD, &kind) || !can_save_as(path, kind, &options))
    {
        tell_user(L"SOLIDWORKS can't save this document in the chosen format.");
        IDispatch_Release(doc);
        return;
    }
    /* For this save only: the user's export option is put back below. */
    if (protocol && get_user_integer(SW_STEP_AP, &saved_protocol) && saved_protocol != protocol)
        set_user_integer(SW_STEP_AP, protocol);
    else
        protocol = 0;
    if (SUCCEEDED(hr = invoke(doc, L"Extension", DISPATCH_PROPERTYGET, NULL, 0, &extension)) &&
        V_VT(&extension) == VT_DISPATCH && V_DISPATCH(&extension))
    {
        args[0] = output_integer(&warnings);
        args[1] = output_integer(&errors);
        args[2] = no_object();
        args[3] = no_object();
        args[4] = integer(options);
        args[5] = integer(0 /* swSaveAsCurrentVersion */);
        args[6] = string(path);
        hr = invoke(V_DISPATCH(&extension), L"SaveAs3", DISPATCH_METHOD, args, 7, &result);
        if (SUCCEEDED(hr) && !(V_VT(&result) == VT_BOOL && V_BOOL(&result))) hr = E_FAIL;
        VariantClear(&result);
        VariantClear(&args[6]);
    }
    VariantClear(&extension);
    if (protocol) set_user_integer(SW_STEP_AP, saved_protocol);
    IDispatch_Release(doc);
    if (FAILED(hr) || errors)
    {
        swprintf(message, ARRAYSIZE(message), L"SOLIDWORKS could not save %ls (error 0x%lx, code 0x%lx).",
                 path, (unsigned long)hr, (unsigned long)errors);
        tell_user(message);
    }
}

static void open_paths(WCHAR *text)
{
    WCHAR *context = NULL, *path, message[512];

    for (path = wcstok(text, L"\n", &context); path; path = wcstok(NULL, L"\n", &context))
    {
        LONG kind = document_kind(path), errors = 0, warnings = 0;
        VARIANT result, title, activated;
        HRESULT hr;

        VariantInit(&result);
        if (kind)
        {
            VARIANT args[] = {output_integer(&warnings), output_integer(&errors), string(L""),
                              integer(1 /* swOpenDocOptions_Silent */), integer(kind), string(path)};
            hr = invoke(app, L"OpenDoc6", DISPATCH_METHOD, args, 6, &result);
            VariantClear(&args[2]);
            VariantClear(&args[5]);
        }
        else
        {
            VARIANT args[] = {output_integer(&errors), no_object(), string(L""), string(path)};
            hr = invoke(app, L"LoadFile4", DISPATCH_METHOD, args, 4, &result);
            VariantClear(&args[2]);
            VariantClear(&args[3]);
        }
        if (SUCCEEDED(hr) && V_VT(&result) == VT_DISPATCH && V_DISPATCH(&result))
        {
            if (SUCCEEDED(invoke(V_DISPATCH(&result), L"GetTitle", DISPATCH_METHOD, NULL, 0, &title)) &&
                V_VT(&title) == VT_BSTR)
            {
                LONG activation = 0;
                VARIANT args[] = {output_integer(&activation), integer(0), flag(FALSE), title};
                invoke(app, L"ActivateDoc3", DISPATCH_METHOD, args, 4, &activated);
                VariantClear(&activated);
                if (frame_hwnd && IsWindow(frame_hwnd)) SetForegroundWindow(frame_hwnd);
            }
            VariantClear(&title);
        }
        else
        {
            swprintf(message, ARRAYSIZE(message), L"SOLIDWORKS could not open %ls (error 0x%lx, code 0x%lx).",
                     path, (unsigned long)hr, (unsigned long)errors);
            tell_user(message);
        }
        VariantClear(&result);
    }
}

static BOOL pack_status_ok(const VARIANT *status)
{
    SAFEARRAY *array = V_ARRAY(status);
    LONG first, last, code, index;

    if (V_VT(status) != (VT_ARRAY | VT_I4) || !array || SafeArrayGetDim(array) != 1 ||
        FAILED(SafeArrayGetLBound(array, 1, &first)) || FAILED(SafeArrayGetUBound(array, 1, &last)) || first > last)
        return FALSE;
    for (index = first; index <= last; ++index)
        if (FAILED(SafeArrayGetElement(array, &index, &code)) || code) return FALSE;
    return TRUE;
}

/* `folder` is the Finder choice; the package goes to a new folder in it named after the document. */
static void pack_and_go(const WCHAR *folder, LONG mask)
{
    typedef HRESULT (STDMETHODCALLTYPE *get_pack_and_go)(IUnknown *, IDispatch **);
    typedef HRESULT (STDMETHODCALLTYPE *save_pack_and_go)(IUnknown *, IDispatch *, VARIANT *);
    static const WCHAR *const options[] = {L"IncludeDrawings", L"IncludeToolboxComponents",
                                           L"IncludeSimulationResults", L"FlattenToSingleFolder"};
    IDispatch *doc = active_document(), *pack = NULL;
    IUnknown *typed = NULL;
    VARIANT extended, title, result, statuses, args[2], value;
    WCHAR target[MAX_PATH], name[MAX_PATH], *dot, message[512];
    HRESULT hr = E_FAIL;
    BOOL packed = FALSE, created = FALSE;
    int i;

    VariantInit(&extended);
    VariantInit(&title);
    if (!doc)
    {
        tell_user(L"There is no active document for Pack and Go.");
        return;
    }
    if (!document_is_saved(doc))
    {
        tell_user(L"Save the document before Pack and Go.");
        goto done;
    }
    if (FAILED(invoke(doc, L"GetTitle", DISPATCH_METHOD, NULL, 0, &title)) || V_VT(&title) != VT_BSTR) goto done;
    lstrcpynW(name, V_BSTR(&title), ARRAYSIZE(name));
    if ((dot = wcsrchr(name, L'.'))) *dot = 0;
    for (i = 1; i < 100; i++)
    {
        if (i == 1) swprintf(target, ARRAYSIZE(target), L"%ls\\%ls", folder, name);
        else swprintf(target, ARRAYSIZE(target), L"%ls\\%ls %d", folder, name, i);
        if (GetFileAttributesW(target) == INVALID_FILE_ATTRIBUTES) break;
    }
    if (i == 100 || !CreateDirectoryW(target, NULL))
    {
        hr = HRESULT_FROM_WIN32(GetLastError());
        goto done;
    }
    created = TRUE;

    /* Dual-interface slots of IModelDocExtension in the installed x64 type library. */
    hr = invoke(doc, L"Extension", DISPATCH_PROPERTYGET, NULL, 0, &extended);
    if (FAILED(hr) || V_VT(&extended) != VT_DISPATCH || !V_DISPATCH(&extended) ||
        FAILED(hr = IDispatch_QueryInterface(V_DISPATCH(&extended), &model_extension_iid, (void **)&typed)))
        goto done;
    if (FAILED(hr = ((get_pack_and_go *)typed->lpVtbl)[219](typed, &pack)) || !pack) goto done;
    for (i = 0; i < 4; i++)
    {
        value = flag((mask >> i) & 1);
        if (FAILED(hr = invoke(pack, (WCHAR *)options[i], DISPATCH_PROPERTYPUT, &value, 1, &result))) goto done;
        VariantClear(&result);
    }
    /* SetSaveToName(Override, SaveToName): arguments go last first. */
    args[0] = string(target);
    args[1] = flag(TRUE);
    hr = invoke(pack, L"SetSaveToName", DISPATCH_METHOD, args, 2, &result);
    VariantClear(&args[0]);
    if (FAILED(hr) || !(V_VT(&result) == VT_BOOL && V_BOOL(&result))) goto done;
    VariantInit(&statuses);
    hr = ((save_pack_and_go *)typed->lpVtbl)[220](typed, pack, &statuses);
    packed = SUCCEEDED(hr) && pack_status_ok(&statuses);
    VariantClear(&statuses);

done:
    if (packed)
    {
        /* Show the package in Finder. */
        WCHAR quoted[MAX_PATH + 2];
        swprintf(quoted, ARRAYSIZE(quoted), L"\"%ls\"", target);
        ShellExecuteW(NULL, NULL, L"winebrowser.exe", quoted, NULL, SW_HIDE);
    }
    else if (V_VT(&title) == VT_BSTR && hr != S_OK)
    {
        swprintf(message, ARRAYSIZE(message), L"Pack and Go did not finish (0x%lx).", (unsigned long)hr);
        tell_user(message);
    }
    else if (V_VT(&title) == VT_BSTR)
        tell_user(L"Pack and Go could not copy every file.");
    if (!packed && created) RemoveDirectoryW(target); /* only while it is still empty */
    if (pack) IDispatch_Release(pack);
    if (typed) IUnknown_Release(typed);
    VariantClear(&extended);
    VariantClear(&title);
    IDispatch_Release(doc);
}

static void handle_request(struct request *request)
{
    WCHAR *newline = wcschr(request->text, L'\n');
    LONG number = newline ? wcstol(newline + 1, NULL, 10) : 0;

    switch (request->kind)
    {
    case REQUEST_OPEN:
        open_paths(request->text);
        break;
    case REQUEST_SAVE_AS:
        if (newline) *newline = 0;
        save_as(request->text, number);
        break;
    case REQUEST_PACK_AND_GO:
        if (newline) *newline = 0;
        pack_and_go(request->text, number & 15);
        break;
    }
}

/* RealView for the document the frame now shows, once per frame title: a document the user
 * turned it off in keeps that while it stays open. */
static void show_realview(const WCHAR *title)
{
    static WCHAR seen[32][ARRAYSIZE(frame_title)];
    static unsigned int count;
    IDispatch *doc;
    VARIANT extension, current, on, done;
    unsigned int i;

    for (i = 0; i < count && i < ARRAYSIZE(seen); i++)
        if (!wcscmp(seen[i], title)) return;
    if (!(doc = active_document())) return;
    wcscpy(seen[count++ % ARRAYSIZE(seen)], title);
    VariantInit(&current);
    if (SUCCEEDED(invoke(doc, L"Extension", DISPATCH_PROPERTYGET | DISPATCH_METHOD, NULL, 0, &extension)) &&
        V_VT(&extension) == VT_DISPATCH && V_DISPATCH(&extension) &&
        SUCCEEDED(invoke(V_DISPATCH(&extension), L"ViewDisplayRealView", DISPATCH_PROPERTYGET, NULL, 0, &current)) &&
        V_VT(&current) == VT_BOOL && !V_BOOL(&current))
    {
        on = flag(TRUE);
        invoke(V_DISPATCH(&extension), L"ViewDisplayRealView", DISPATCH_PROPERTYPUT, &on, 1, &done);
        VariantClear(&done);
    }
    VariantClear(&current);
    VariantClear(&extension);
    IDispatch_Release(doc);
}

/* Name the current menu on the frame; FALSE once SOLIDWORKS is gone. */
static BOOL publish_menu(void)
{
    WCHAR title[ARRAYSIZE(frame_title)];
    LONG hwnd, menu;

    if (!frame_hwnd)
    {
        if (!get_long(frame, L"GetHWnd", DISPATCH_METHOD, &hwnd) || !hwnd) return TRUE;
        frame_hwnd = (HWND)(ULONG_PTR)(DWORD)hwnd;
    }
    if (!IsWindow(frame_hwnd)) return FALSE;
    if (!IsWindowVisible(frame_hwnd) || !IsWindowEnabled(frame_hwnd)) return TRUE;
    title[0] = 0;
    GetWindowTextW(frame_hwnd, title, ARRAYSIZE(title));
    if (wcscmp(title, frame_title))
    {
        wcscpy(frame_title, title);
        menu_ticks = MENU_TICKS;
        if (realview && title[0]) show_realview(title);
    }
    if (menu_ticks > 0)
        menu_ticks--;
    else if (++idle_ticks < FALLBACK_TICKS)
        return TRUE;
    idle_ticks = 0;
    if (get_long(frame, L"GetMenu", DISPATCH_METHOD, &menu) && menu != published_menu &&
        SetPropW(frame_hwnd, property_name, (HANDLE)(ULONG_PTR)(DWORD)menu))
        published_menu = menu;
    return TRUE;
}

static LRESULT CALLBACK bridge_proc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
{
    if (message == WM_COPYDATA)
    {
        const COPYDATASTRUCT *data = (const COPYDATASTRUCT *)lparam;
        struct request *request;
        SIZE_T chars = data->cbData / sizeof(WCHAR);

        if (!data->lpData || !chars || chars > 32768 || data->dwData < REQUEST_OPEN ||
            data->dwData > REQUEST_PACK_AND_GO)
            return FALSE;
        if (!(request = malloc(sizeof(*request) + chars * sizeof(WCHAR)))) return FALSE;
        request->kind = data->dwData;
        memcpy(request->text, data->lpData, chars * sizeof(WCHAR));
        request->text[chars] = 0;
        /* Answer at once: SOLIDWORKS's thread waits for this reply. */
        if (!PostMessageW(hwnd, WM_BRIDGE_REQUEST, 0, (LPARAM)request))
        {
            free(request);
            return FALSE;
        }
        return TRUE;
    }
    return DefWindowProcW(hwnd, message, wparam, lparam);
}

static BOOL attach_solidworks(void)
{
    CLSID clsid;
    IUnknown *unknown = NULL;
    VARIANT result, pinned;
    ULONGLONG deadline = GetTickCount64() + 600000;
    HRESULT hr;

    if (FAILED(CLSIDFromProgID(L"SldWorks.Application", &clsid))) return FALSE;
    while (FAILED(hr = GetActiveObject(&clsid, NULL, &unknown)))
    {
        if (GetTickCount64() > deadline) return FALSE;
        Sleep(1000);
    }
    hr = IUnknown_QueryInterface(unknown, &IID_IDispatch, (void **)&app);
    IUnknown_Release(unknown);
    if (FAILED(hr)) return FALSE;
    if (FAILED(invoke(app, L"Frame", DISPATCH_PROPERTYGET | DISPATCH_METHOD, NULL, 0, &result)) ||
        V_VT(&result) != VT_DISPATCH || !V_DISPATCH(&result))
    {
        VariantClear(&result);
        return FALSE;
    }
    frame = V_DISPATCH(&result);
    /* The menus are in the macOS menu bar: keep the in-window bar behind the logo. */
    pinned = flag(FALSE);
    invoke(frame, L"MenuPinned", DISPATCH_PROPERTYPUT, &pinned, 1, &result);
    VariantClear(&result);
    return TRUE;
}

/* --open PATH...: WM_COPYDATA to the running session's bridge window. */
static int forward_open(int argc, WCHAR **argv)
{
    HWND bridge = FindWindowExW(HWND_MESSAGE, NULL, L"CADNativeUI.Bridge", NULL);
    COPYDATASTRUCT data;
    DWORD_PTR accepted = 0;
    size_t chars = 0;
    WCHAR *text;
    int i;

    if (!bridge) return 5;
    for (i = 2; i < argc; i++) chars += wcslen(argv[i]) + 1;
    if (chars < 2 || chars > 32768 || !(text = malloc(chars * sizeof(WCHAR)))) return 2;
    text[0] = 0;
    for (i = 2; i < argc; i++)
    {
        if (i > 2) wcscat(text, L"\n");
        wcscat(text, argv[i]);
    }
    data.dwData = REQUEST_OPEN;
    data.cbData = (DWORD)(wcslen(text) * sizeof(WCHAR));
    data.lpData = text;
    if (!SendMessageTimeoutW(bridge, WM_COPYDATA, 0, (LPARAM)&data, SMTO_ABORTIFHUNG, 10000, &accepted))
        accepted = 0;
    free(text);
    return accepted ? 0 : 6;
}

int wmain(int argc, WCHAR **argv)
{
    WNDCLASSW cls = {0};
    const WCHAR *graphics = _wgetenv(L"CADNATIVEUI_REALVIEW");
    HWND window;
    MSG msg;

    if (argc > 2 && !wcscmp(argv[1], L"--open")) return forward_open(argc, argv);
    realview = graphics && !wcscmp(graphics, L"1");
    if (FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) return 2;
    if (!attach_solidworks())
    {
        CoUninitialize();
        return 3;
    }
    cls.lpfnWndProc = bridge_proc;
    cls.hInstance = GetModuleHandleW(NULL);
    cls.lpszClassName = L"CADNativeUI.Bridge";
    if (!RegisterClassW(&cls) ||
        !(window = CreateWindowExW(0, cls.lpszClassName, NULL, 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, cls.hInstance, NULL)))
        return 4;
    SetTimer(window, 1, POLL_MS, NULL);
    publish_menu();
    while (GetMessageW(&msg, NULL, 0, 0) > 0)
    {
        if (msg.message == WM_TIMER && msg.hwnd == window)
        {
            if (!publish_menu()) break;
            continue;
        }
        if (msg.message == WM_BRIDGE_REQUEST && msg.hwnd == window)
        {
            handle_request((struct request *)msg.lParam);
            free((void *)msg.lParam);
            continue;
        }
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    if (frame_hwnd && IsWindow(frame_hwnd)) RemovePropW(frame_hwnd, property_name);
    DestroyWindow(window);
    if (frame) IDispatch_Release(frame);
    if (app) IDispatch_Release(app);
    CoUninitialize();
    return 0;
}
