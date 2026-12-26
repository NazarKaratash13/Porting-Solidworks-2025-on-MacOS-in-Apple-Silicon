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
 * - SOLIDWORKS announces every file prompt of its own (PromptForFilenameNotify):
 *   File > Open and Save As, saving an untitled document from the toolbar, with
 *   Ctrl+S or while closing it, inserting a component.  The sink answers with a
 *   Finder panel and SOLIDWORKS opens, saves or exports the chosen file itself.
 *   That works in every interface language, unlike comparing menu titles, which
 *   broke the panels in all languages but English before v0.7.0.
 *   Before that SOLIDWORKS asks about a document other open documents refer to
 *   (new name, copy, copy and open); what the user chose there is set in the panel.
 *   Pack and Go and the Excel design table are intercepted as commands
 *   (CommandOpenPreNotify, numbers of swCommands_e).
 * - A panel is asked for with a serial number in the frame's window property
 *   "CADNativeUI.Panel" and the request in this program's window text; WineMac
 *   takes the property away and sends the answer in WM_COPYDATA to the
 *   message-only window "CADNativeUI.Bridge".  When nobody takes it, or the user
 *   asks for it, the dialog of SOLIDWORKS appears as on Windows.
 * - Copies, several documents, imports and Pack and Go run through the SOLIDWORKS
 *   API as in tools/solidworks-v3-file-bridge.c, outside SOLIDWORKS's own message
 *   handling.
 * - Excel design tables are the launcher's work (design_tables.py): the command
 *   leaves a request file for it in the "requests" folder next to this program.
 * - With CADNATIVEUI_REALVIEW=1 (the launcher's Maximum graphics) a document that
 *   the frame shows for the first time gets RealView, a view setting that does not
 *   modify the document.
 * - With CADNATIVEUI_NEW_UNITS a new document gets the unit system chosen in the
 *   launcher (FileNewNotify2).
 *
 * - Two lines on the standard output tell launch.py how far the start has come:
 *   "attached" once SOLIDWORKS answers and "ready" once it has finished starting
 *   (StartupProcessCompleted), which the Mac launcher shows.
 *
 * Built with x86_64-w64-mingw32-gcc -municode (see build_bridge in build.py).
 */
#define COBJMACROS
#include <windows.h>
#include <commctrl.h>
#include <oleauto.h>
#include <olectl.h>
#include <shellapi.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

#define WM_MACDRV_NATIVE_MENU 0x80001040 /* WineMac: look at the frame's properties now */
#define POLL_MS 400
#define MENU_TICKS 3          /* GetMenu calls after a title change */
#define FALLBACK_TICKS 25     /* about every 10 s while nothing changes */
#define RETURN_TICKS 38       /* 15 s of a SOLIDWORKS that does not go on closing */
#define SHOWN_TICKS 5         /* 2 s of a window that was hidden for another reason */
#define HIDDEN_TICKS 75       /* 30 s without a window after the user has quit */
#define SESSION_OVER 10       /* exit code: launch.py waits for the rest of SOLIDWORKS, but not forever */
#define BUSY_MS 100           /* SOLIDWORKS that does not answer a message in this time is busy */
#define LETGO_TICKS 50        /* 20 s for SOLIDWORKS to leave before its objects are let go anyway */
#define SETTLE_TICKS 3        /* 1.2 s of a SOLIDWORKS that answers, with the same title, before calls */
#define QUIT_PATIENCE_MS 5000 /* for SOLIDWORKS to leave by itself once its window is gone */
#define REQUEST_OPEN 1
#define REQUEST_SAVE_AS 2
#define REQUEST_PACK_AND_GO 3
#define REQUEST_PANEL_RESULT 6
#define WM_BRIDGE_REQUEST (WM_APP + 1)
#define PANEL_PATIENCE 4000   /* for WineMac to take a panel request, in ms */
#define POLL_TIMER 1
#define CHOICE_TIMER 2
#define CHOICE_MS 20          /* a press of a button takes longer */
#define CHOICE_VALID_MS 5000  /* from the question of SOLIDWORKS to its file prompt */
#define OPEN_THE_COPY 0x100   /* with the options of REQUEST_SAVE_AS */

enum { PANEL_CANCELLED, PANEL_ACCEPTED, PANEL_WINDOWS_DIALOG };

/* swCommands_e, as CommandOpenPreNotify reports them in every language */
#define SW_COMMAND_INSERT_FAMILY_TABLE 410
#define SW_COMMAND_EDIT_FAMILY_TABLE 866
#define SW_COMMAND_EDIT_FAMILY_TABLE_OPEN 867
#define SW_COMMAND_PACK_AND_GO 2295
#define MENU_PACK_AND_GO 40781 /* the menu identifier behind it */
#define SW_PROMPT_CANCELLED 26 /* swPrompForFilenameCause_e: tells, does not ask */

static const GUID model_extension_iid = {0x99f4d4af,0xf268,0x4ee1,{0x8c,0x55,0x04,0x1f,0x7b,0xec,0xf8,0x79}};
static const WCHAR property_name[] = L"CADNativeUI.MenuBar";
static const WCHAR panel_property[] = L"CADNativeUI.Panel";
static const WCHAR frame_property[] = L"CADNativeUI.Frame"; /* on the bridge's window, for the driver */

static IDispatch *app, *frame;
static HWND frame_hwnd;
static DWORD frame_thread, frame_process; /* the main thread of SOLIDWORKS, and its process */
static BOOL closing; /* SOLIDWORKS said so; the user may still keep it open */
static unsigned int call_depth, call_sequence; /* calls of this bridge into SOLIDWORKS that have not returned */
static BOOL lifecycle_trace; /* CADNATIVEUI_LIFECYCLE=1: "DIAG" lines on stderr for tools/compat_lab/lifecycle_evidence.py */
static LONG published_menu = -1;
static WCHAR frame_title[512];
static int menu_ticks = 5, idle_ticks, settled;
static BOOL realview_due;
static BOOL realview, design_tables;
static HWND bridge_window;
static LONG panel_serial;

/* The Finder panel being answered: one at a time. */
static struct
{
    LONG serial;
    BOOL answered, pack;      /* pack: nobody waits, the answer starts Pack and Go */
    ULONGLONG asked;
    LONG status, options;
    WCHAR *paths;             /* separated by newlines */
} panel;

enum text { TEXT_NO_DOCUMENT, TEXT_FORMAT, TEXT_SAVE, TEXT_OPEN, TEXT_SAVE_FIRST, TEXT_PACK, TEXT_COUNT };

/* Messages in the interface language of SOLIDWORKS (CADNATIVEUI_LANGUAGE, a locale such as ru_RU). */
static const struct
{
    const WCHAR *language, *text[TEXT_COUNT];
} texts[] =
{
    {L"en", {L"There is no active document.", L"SOLIDWORKS can't save this document in the chosen format.",
             L"SOLIDWORKS could not save %ls", L"SOLIDWORKS could not open %ls",
             L"Save the document first.", L"Pack and Go could not copy every file."}},
    {L"ru", {L"Нет активного документа.", L"SOLIDWORKS не может сохранить этот документ в выбранном формате.",
             L"SOLIDWORKS не удалось сохранить %ls", L"SOLIDWORKS не удалось открыть %ls",
             L"Сначала сохраните документ.", L"Pack and Go: не удалось скопировать все файлы."}},
    {L"zh_TW", {L"沒有使用中的文件。", L"SOLIDWORKS 無法以所選格式儲存此文件。", L"SOLIDWORKS 無法儲存 %ls",
                L"SOLIDWORKS 無法開啟 %ls", L"請先儲存文件。", L"Pack and Go 無法複製所有檔案。"}},
    {L"zh", {L"没有活动文档。", L"SOLIDWORKS 无法以所选格式保存此文档。", L"SOLIDWORKS 无法保存 %ls",
             L"SOLIDWORKS 无法打开 %ls", L"请先保存文档。", L"Pack and Go 无法复制所有文件。"}},
    {L"de", {L"Es ist kein Dokument aktiv.", L"SOLIDWORKS kann das Dokument nicht in diesem Format speichern.",
             L"SOLIDWORKS konnte %ls nicht speichern", L"SOLIDWORKS konnte %ls nicht öffnen",
             L"Speichern Sie das Dokument zuerst.", L"Pack and Go konnte nicht alle Dateien kopieren."}},
    {L"fr", {L"Aucun document actif.", L"SOLIDWORKS ne peut pas enregistrer ce document dans ce format.",
             L"SOLIDWORKS n’a pas pu enregistrer %ls", L"SOLIDWORKS n’a pas pu ouvrir %ls",
             L"Enregistrez d’abord le document.", L"Composition à emporter n’a pas pu copier tous les fichiers."}},
    {L"it", {L"Nessun documento attivo.", L"SOLIDWORKS non può salvare il documento in questo formato.",
             L"SOLIDWORKS non è riuscito a salvare %ls", L"SOLIDWORKS non è riuscito ad aprire %ls",
             L"Salvare prima il documento.", L"Pack and Go non è riuscito a copiare tutti i file."}},
    {L"ja", {L"アクティブなドキュメントがありません。", L"このドキュメントは選択したフォーマットで保存できません。",
             L"%ls を保存できませんでした", L"%ls を開けませんでした",
             L"先にドキュメントを保存してください。", L"Pack and Go は一部のファイルをコピーできませんでした。"}},
    {L"ko", {L"활성 문서가 없습니다.", L"이 문서를 선택한 포맷으로 저장할 수 없습니다.", L"%ls을(를) 저장하지 못했습니다",
             L"%ls을(를) 열지 못했습니다", L"먼저 문서를 저장하십시오.", L"Pack and Go가 일부 파일을 복사하지 못했습니다."}},
    {L"es", {L"No hay ningún documento activo.", L"SOLIDWORKS no puede guardar el documento en ese formato.",
             L"SOLIDWORKS no pudo guardar %ls", L"SOLIDWORKS no pudo abrir %ls",
             L"Guarde primero el documento.", L"Pack and Go no pudo copiar todos los archivos."}},
    {L"pt", {L"Não há documento ativo.", L"O SOLIDWORKS não pode salvar o documento nesse formato.",
             L"O SOLIDWORKS não conseguiu salvar %ls", L"O SOLIDWORKS não conseguiu abrir %ls",
             L"Salve o documento primeiro.", L"O Pack and Go não conseguiu copiar todos os arquivos."}},
    {L"pl", {L"Brak aktywnego dokumentu.", L"SOLIDWORKS nie może zapisać dokumentu w tym formacie.",
             L"SOLIDWORKS nie zapisał %ls", L"SOLIDWORKS nie otworzył %ls",
             L"Najpierw zapisz dokument.", L"Pack and Go nie skopiował wszystkich plików."}},
    {L"cs", {L"Žádný aktivní dokument.", L"SOLIDWORKS nemůže dokument v tomto formátu uložit.",
             L"SOLIDWORKS nemohl uložit %ls", L"SOLIDWORKS nemohl otevřít %ls",
             L"Nejprve dokument uložte.", L"Pack and Go nezkopíroval všechny soubory."}},
    {L"tr", {L"Etkin belge yok.", L"SOLIDWORKS bu belgeyi seçilen biçimde kaydedemez.", L"SOLIDWORKS %ls dosyasını kaydedemedi",
             L"SOLIDWORKS %ls dosyasını açamadı", L"Önce belgeyi kaydedin.", L"Pack and Go tüm dosyaları kopyalayamadı."}},
};

static const WCHAR *text_of(enum text key)
{
    static int language = -1;
    if (language < 0)
    {
        const WCHAR *value = _wgetenv(L"CADNATIVEUI_LANGUAGE");
        unsigned int i;
        language = 0;
        for (i = 0; value && i < ARRAYSIZE(texts); i++)
            if (!wcsncmp(value, texts[i].language, wcslen(texts[i].language)))
            {
                language = i;
                break;
            }
    }
    return texts[language].text[key];
}

struct request
{
    ULONG_PTR kind;
    WCHAR text[1];
};

/* Diagnosis only (off unless CADNATIVEUI_LIFECYCLE=1): thread, nesting of calls into SOLIDWORKS, closing. */
static void trace_lifecycle(const char *format, ...)
{
    va_list args;

    if (!lifecycle_trace) return;
    fprintf(stderr, "DIAG tick=%llu ", (unsigned long long)GetTickCount64());
    va_start(args, format);
    vfprintf(stderr, format, args);
    va_end(args);
    fprintf(stderr, " depth=%u thread=%lu closing=%d\n", call_depth, (unsigned long)GetCurrentThreadId(), closing);
    fflush(stderr);
}

static HRESULT invoke(IDispatch *object, WCHAR *name, WORD flags, VARIANT *args, UINT count, VARIANT *result)
{
    DISPID id, named = DISPID_PROPERTYPUT;
    DISPPARAMS params = {args, NULL, count, 0};
    unsigned int sequence = ++call_sequence;
    HRESULT hr;

    VariantInit(result);
    if (!object) return E_POINTER; /* let_go() */
    ++call_depth;
    trace_lifecycle("COM_BEGIN seq=%u method=%ls flags=%u", sequence, name, flags);
    hr = IDispatch_GetIDsOfNames(object, &IID_NULL, &name, 1, LOCALE_USER_DEFAULT, &id);
    if (SUCCEEDED(hr))
    {
        if (flags == DISPATCH_PROPERTYPUT)
        {
            params.rgdispidNamedArgs = &named;
            params.cNamedArgs = 1;
        }
        hr = IDispatch_Invoke(object, id, &IID_NULL, LOCALE_USER_DEFAULT, flags, &params, result, NULL, NULL);
    }
    trace_lifecycle("COM_END seq=%u hr=%08lx", sequence, (unsigned long)hr);
    --call_depth;
    return hr;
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

static void call_with_string(IDispatch *object, WCHAR *name, const WCHAR *value)
{
    VARIANT result, arg = string(value);
    invoke(object, name, DISPATCH_METHOD, &arg, 1, &result);
    VariantClear(&result);
    VariantClear(&arg);
}

/* SOLIDWORKS's own message box, owned by its frame. */
static void tell_user(const WCHAR *message)
{
    VARIANT result, args[] = {integer(2 /* swMbOk */), integer(1 /* swMbWarning */), string(message)};
    if (app) invoke(app, L"SendMsgToUser2", DISPATCH_METHOD, args, 3, &result);
    VariantClear(&result);
    VariantClear(&args[2]);
}

static void tell_failure(enum text key, const WCHAR *path, HRESULT hr, LONG code)
{
    WCHAR message[1024], detail[64];
    swprintf(message, ARRAYSIZE(message) - ARRAYSIZE(detail), text_of(key), path);
    swprintf(detail, ARRAYSIZE(detail), L"\n\n(0x%lx, %ld)", (unsigned long)hr, code);
    wcscat(message, detail);
    tell_user(message);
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
                                         L".sat", L".wrl", L".eprt", L".easm", L".jpg", L".png", L".tif",
                                         L".amf", L".ply", L".ifc", L".pdf", L".prtdot", L".asmdot", L".sldprt", NULL};
    static const WCHAR *const drawing[] = {L".pdf", L".dxf", L".dwg", L".edrw", L".jpg", L".png", L".tif",
                                           L".drwdot", NULL};
    const WCHAR *ext = extension_of(path);

    if (document_kind(path) == kind) return TRUE;
    *options |= 2; /* swSaveAsOptions_Copy: an export does not rename the document */
    return kind == 3 ? one_of(ext, drawing) : (kind == 1 || kind == 2) && one_of(ext, model);
}

#define SW_STEP_AP 75 /* swUserPreferenceIntegerValue_e.swStepAP */
#define SW_UNIT_SYSTEM 263 /* swUserPreferenceIntegerValue_e.swUnitSystem */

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

static BOOL solidworks_has_closed(void)
{
    return closing && !IsWindowVisible(frame_hwnd);
}

static BOOL document_is_saved(IDispatch *doc)
{
    VARIANT dirty;
    HRESULT hr = invoke(doc, L"GetSaveFlag", DISPATCH_METHOD, NULL, 0, &dirty);
    BOOL clean = SUCCEEDED(hr) && V_VT(&dirty) == VT_BOOL && !V_BOOL(&dirty);
    VariantClear(&dirty);
    return clean;
}

static BOOL save_as(const WCHAR *path, LONG options)
{
    IDispatch *doc = active_document();
    VARIANT extension, result, args[7];
    LONG kind = 0, errors = 0, warnings = 0, protocol = step_protocol(path), saved_protocol = 0;
    HRESULT hr = E_FAIL;

    if (!doc)
    {
        tell_user(text_of(TEXT_NO_DOCUMENT));
        return FALSE;
    }
    options = (options & 2) | 1; /* swSaveAsOptions_Silent: the Finder panel already asked */
    if (!get_long(doc, L"GetType", DISPATCH_METHOD, &kind) || !can_save_as(path, kind, &options))
    {
        tell_user(text_of(TEXT_FORMAT));
        IDispatch_Release(doc);
        return FALSE;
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
    if (SUCCEEDED(hr) && !errors) return TRUE;
    tell_failure(TEXT_SAVE, path, hr, errors);
    return FALSE;
}

static void open_paths(WCHAR *text)
{
    WCHAR *context = NULL, *path;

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
        if (solidworks_has_closed())
        {
            VariantClear(&result); /* the user quit while the file was opening: nothing to report, nothing to open */
            return;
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
            tell_failure(TEXT_OPEN, path, hr, errors);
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
    WCHAR target[MAX_PATH], name[MAX_PATH], *dot;
    HRESULT hr = E_FAIL;
    BOOL packed = FALSE, created = FALSE;
    int i;

    VariantInit(&extended);
    VariantInit(&title);
    if (!doc)
    {
        tell_user(text_of(TEXT_NO_DOCUMENT));
        return;
    }
    if (!document_is_saved(doc))
    {
        tell_user(text_of(TEXT_SAVE_FIRST));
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
    else if (V_VT(&title) == VT_BSTR)
        tell_failure(TEXT_PACK, L"", hr, 0);
    if (!packed && created) RemoveDirectoryW(target); /* only while it is still empty */
    if (pack) IDispatch_Release(pack);
    if (typed) IUnknown_Release(typed);
    VariantClear(&extended);
    VariantClear(&title);
    IDispatch_Release(doc);
}

static BOOL post_request(ULONG_PTR kind, const WCHAR *text)
{
    SIZE_T chars = wcslen(text) + 1;
    struct request *request = malloc(sizeof(*request) + chars * sizeof(WCHAR));

    if (!request) return FALSE;
    request->kind = kind;
    memcpy(request->text, text, chars * sizeof(WCHAR));
    /* Answer at once: SOLIDWORKS's thread waits for this reply. */
    if (PostMessageW(bridge_window, WM_BRIDGE_REQUEST, 0, (LPARAM)request)) return TRUE;
    free(request);
    return FALSE;
}

/* ------------------------------------------------------------------ Finder panels */

static void forget_panel(void)
{
    free(panel.paths);
    memset(&panel, 0, sizeof(panel));
}

/* Ask WineMac for a panel; the answer comes in WM_COPYDATA (panel_answer). */
static BOOL request_panel(const WCHAR *mode, LONG kind, LONG cause, const WCHAR *suggested, BOOL copy)
{
    WCHAR text[2048];

    if (!bridge_window || !frame_hwnd || panel.serial || !IsWindow(frame_hwnd)) return FALSE;
    forget_panel();
    panel.serial = ++panel_serial;
    panel.asked = GetTickCount64();
    swprintf(text, ARRAYSIZE(text), L"%ld\n%ls\n%ld\n%ld\n%.900ls\n%d", panel.serial, mode, kind, cause,
             suggested ? suggested : L"", copy);
    SetWindowTextW(bridge_window, text);
    if (!SetPropW(frame_hwnd, panel_property, (HANDLE)(LONG_PTR)panel.serial))
    {
        forget_panel();
        return FALSE;
    }
    SendNotifyMessageW(frame_hwnd, WM_MACDRV_NATIVE_MENU, 0, 0);
    return TRUE;
}

/* One Finder panel at a time: what would open a second one does nothing, as behind a modal dialog. */
static BOOL panel_is_open(void)
{
    if (!panel.serial) return FALSE;
    MessageBeep(MB_OK);
    return TRUE;
}

static BOOL panel_not_taken(void)
{
    return GetPropW(frame_hwnd, panel_property) && GetTickCount64() - panel.asked > PANEL_PATIENCE;
}

/* "serial\nstatus\noptions[\npath…]" */
static void panel_answer(const WCHAR *text)
{
    WCHAR *end;
    LONG serial = wcstol(text, &end, 10);

    if (!panel.serial || serial != panel.serial || panel.answered || *end != L'\n') return;
    panel.status = wcstol(end + 1, &end, 10);
    if (*end == L'\n') panel.options = wcstol(end + 1, &end, 10);
    if (*end == L'\n') panel.paths = _wcsdup(end + 1);
    panel.answered = TRUE;
    if (!panel.pack) return;
    if (panel.status == PANEL_ACCEPTED && panel.paths)
    {
        WCHAR request[1200];
        swprintf(request, ARRAYSIZE(request), L"%.1100ls\n%ld", panel.paths, panel.options);
        post_request(REQUEST_PACK_AND_GO, request);
    }
    end = panel.status == PANEL_WINDOWS_DIALOG ? L"" : NULL;
    forget_panel();
    if (end) post_request(REQUEST_PACK_AND_GO, L"");
}

/* Inside a SOLIDWORKS event: its main thread waits here as it would in its own dialog. Requests
 * posted to the window meanwhile stay queued for the main loop. */
static LONG wait_for_panel(void)
{
    LONG status = PANEL_CANCELLED;
    MSG msg;

    while (!panel.answered && IsWindow(frame_hwnd))
    {
        MsgWaitForMultipleObjects(0, NULL, FALSE, 100, QS_ALLINPUT);
        while (PeekMessageW(&msg, NULL, 0, WM_APP - 1, PM_REMOVE))
        {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if (!panel.answered && panel_not_taken())
        {
            RemovePropW(frame_hwnd, panel_property);
            return PANEL_WINDOWS_DIALOG;
        }
    }
    if (panel.answered) status = panel.status;
    return status;
}

/* ------------------------------------------------------------------ the question before Save As */

/* "This file is being referenced by other open documents": SOLIDWORKS's own Save As dialog would go on
 * with the answer, PromptForFilenameNotify does not have it.  A button gets the focus when it is pressed,
 * so the last one that had it is the answer. */
enum { CHOICE_RENAME = IDYES, CHOICE_COPY = IDNO, CHOICE_COPY_AND_OPEN = IDIGNORE };

static HWND question;
static LONG choice;
static ULONGLONG choice_time;

static BOOL is_command_link(HWND dialog, int id)
{
    HWND button = GetDlgItem(dialog, id);
    return button && (GetWindowLongW(button, GWL_STYLE) & BS_TYPEMASK) >= BS_COMMANDLINK;
}

static void watch_question(void)
{
    GUITHREADINFO info = {.cbSize = sizeof(info)};
    LONG id;

    if (!question)
    {
        HWND dialog = IsWindowEnabled(frame_hwnd) ? NULL : GetWindow(frame_hwnd, GW_ENABLEDPOPUP);

        if (!dialog || dialog == frame_hwnd || !is_command_link(dialog, CHOICE_RENAME) ||
            !is_command_link(dialog, CHOICE_COPY) || !is_command_link(dialog, CHOICE_COPY_AND_OPEN))
            return;
        question = dialog;
        choice = 0;
        SetTimer(bridge_window, CHOICE_TIMER, CHOICE_MS, NULL);
    }
    if (!IsWindow(question) || !IsWindowVisible(question))
    {
        question = NULL;
        KillTimer(bridge_window, CHOICE_TIMER);
        return;
    }
    if (GetGUIThreadInfo(GetWindowThreadProcessId(question, NULL), &info) && info.hwndFocus &&
        GetParent(info.hwndFocus) == question &&
        ((id = GetDlgCtrlID(info.hwndFocus)) == CHOICE_RENAME || id == CHOICE_COPY || id == CHOICE_COPY_AND_OPEN))
        choice = id;
    choice_time = GetTickCount64();
}

/* The answer to a question just asked, once. */
static LONG take_choice(void)
{
    LONG taken = GetTickCount64() - choice_time < CHOICE_VALID_MS ? choice : 0;
    choice = 0;
    return taken;
}

/* ------------------------------------------------------------------ SOLIDWORKS events */

static LONG step_preference = -1; /* the user's STEP protocol while an export chose another */
static BOOL pass_pack_and_go;     /* the user asked for the dialog of SOLIDWORKS */

static void restore_step_preference(void)
{
    if (step_preference >= 0) set_user_integer(SW_STEP_AP, step_preference);
    step_preference = -1;
}

static BOOL is_native(const WCHAR *path)
{
    static const WCHAR *const other[] = {L".prtdot", L".asmdot", L".drwdot", L".sldlfp", L".sldblk", NULL};
    return document_kind(path) || one_of(extension_of(path), other);
}

/* PromptForFilenameNotify: S_FALSE with a name makes SOLIDWORKS use it, S_FALSE alone cancels the
 * command and S_OK shows the Windows dialog. */
static LONG answer_prompt(LONG open, const WCHAR *suggested, LONG kind, LONG cause)
{
    LONG status, protocol, options, current, answer;
    WCHAR *paths, *second;

    if (cause == SW_PROMPT_CANCELLED) return S_OK;
    answer = open ? 0 : take_choice();
    if (panel_is_open()) return S_FALSE;
    restore_step_preference();
    if (!request_panel(open ? L"open" : L"save", kind, cause, suggested,
                       answer == CHOICE_COPY || answer == CHOICE_COPY_AND_OPEN))
        return S_OK;
    status = wait_for_panel();
    paths = panel.paths;
    options = panel.options;
    panel.paths = NULL;
    forget_panel();
    if (status != PANEL_ACCEPTED || !paths)
    {
        free(paths);
        return status == PANEL_WINDOWS_DIALOG ? S_OK : S_FALSE;
    }
    second = wcschr(paths, L'\n');
    if (open && cause <= 1 && (second || !is_native(paths)))
        post_request(REQUEST_OPEN, paths);
    else if (!open && (options & 2))
    {
        WCHAR request[1200];
        if (answer == CHOICE_COPY_AND_OPEN) options |= OPEN_THE_COPY;
        swprintf(request, ARRAYSIZE(request), L"%.1100ls\n%ld", paths, options);
        post_request(REQUEST_SAVE_AS, request);
    }
    else
    {
        if (second) *second = 0;
        if (!open && (protocol = step_protocol(paths)) && get_user_integer(SW_STEP_AP, &current) && current != protocol)
        {
            set_user_integer(SW_STEP_AP, protocol);
            step_preference = current;
        }
        call_with_string(app, L"SetPromptFilename", paths);
    }
    free(paths);
    return S_FALSE;
}

/* One request file for the launcher, complete once it has its name. */
static BOOL leave_request(const WCHAR *kind, LONG command)
{
    static LONG serial;
    WCHAR folder[MAX_PATH], temporary[MAX_PATH + 32], target[MAX_PATH + 32], *slash;
    char line[160];
    DWORD written = 0;
    HANDLE file;
    int length;

    if (!GetModuleFileNameW(NULL, folder, ARRAYSIZE(folder)) || !(slash = wcsrchr(folder, L'\\'))) return FALSE;
    wcscpy(slash, L"\\requests");
    swprintf(temporary, ARRAYSIZE(temporary), L"%ls\\.%ld", folder, ++serial);
    swprintf(target, ARRAYSIZE(target), L"%ls\\%ld.request", folder, serial);
    file = CreateFileW(temporary, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, 0, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    length = snprintf(line, sizeof(line), "%ls %ld\n", kind, command);
    WriteFile(file, line, length, &written, NULL);
    CloseHandle(file);
    return (int)written == length && MoveFileExW(temporary, target, MOVEFILE_REPLACE_EXISTING);
}

/* CommandOpenPreNotify: S_FALSE keeps SOLIDWORKS from running the command. */
static LONG command_opens(LONG command)
{
    IDispatch *doc;
    VARIANT path;
    LONG taken = S_OK;

    switch (command)
    {
    case SW_COMMAND_PACK_AND_GO:
        if (pass_pack_and_go)
        {
            pass_pack_and_go = FALSE;
            break;
        }
        if (panel_is_open()) return S_FALSE;
        VariantInit(&path);
        if ((doc = active_document()))
        {
            invoke(doc, L"GetPathName", DISPATCH_METHOD, NULL, 0, &path);
            IDispatch_Release(doc);
        }
        if (request_panel(L"pack", 0, 0, V_VT(&path) == VT_BSTR ? V_BSTR(&path) : NULL, FALSE))
        {
            panel.pack = TRUE;
            taken = S_FALSE;
        }
        VariantClear(&path);
        break;
    case SW_COMMAND_INSERT_FAMILY_TABLE:
    case SW_COMMAND_EDIT_FAMILY_TABLE:
    case SW_COMMAND_EDIT_FAMILY_TABLE_OPEN:
        /* Windows Excel would be needed to edit the table inside SOLIDWORKS. */
        if (design_tables && leave_request(L"design-table", command)) taken = S_FALSE;
        break;
    }
    return taken;
}

/* The unit system chosen in the launcher (CADNATIVEUI_NEW_UNITS, a number of swUnitSystem_e), for a document
 * that was just made.  Its template keeps its own units, and so does every document that is opened. */
static void set_new_units(const DISPPARAMS *params)
{
    const WCHAR *choice = _wgetenv(L"CADNATIVEUI_NEW_UNITS");
    const VARIANT *made = params->cArgs ? &params->rgvarg[params->cArgs - 1] : NULL;
    LONG units = choice ? wcstol(choice, NULL, 10) : 0;
    VARIANT extension, result, args[] = {integer(units), integer(0 /* swDetailingNoOptionSpecified */),
                                         integer(SW_UNIT_SYSTEM)};

    if (units < 1 || !made || V_VT(made) != VT_DISPATCH || !V_DISPATCH(made)) return;
    if (SUCCEEDED(invoke(V_DISPATCH(made), L"Extension", DISPATCH_PROPERTYGET | DISPATCH_METHOD, NULL, 0, &extension)) &&
        V_VT(&extension) == VT_DISPATCH && V_DISPATCH(&extension))
    {
        invoke(V_DISPATCH(&extension), L"SetUserPreferenceInteger", DISPATCH_METHOD, args, 3, &result);
        VariantClear(&result);
    }
    VariantClear(&extension);
}

static IConnectionPoint *event_point;
static DWORD event_cookie;

/* Never from inside an event: SOLIDWORKS then drops its side of the sink in the middle of its own call, and its
 * main thread waits for the answer until this process ends. */
static void leave_events(void)
{
    IConnectionPoint *point = event_point;

    if (!point) return;
    trace_lifecycle("UNADVISE_BEGIN");
    event_point = NULL;
    IConnectionPoint_Unadvise(point, event_cookie);
    IConnectionPoint_Release(point);
    trace_lifecycle("UNADVISE_END");
}

static GUID events_iid;
static DISPID event_prompt, event_command, event_command_close, event_new, event_destroy;
static LONG sink_references = 1;

static HRESULT STDMETHODCALLTYPE sink_query(IDispatch *sink, REFIID iid, void **object)
{
    if (IsEqualGUID(iid, &IID_IUnknown) || IsEqualGUID(iid, &IID_IDispatch) || IsEqualGUID(iid, &events_iid))
    {
        InterlockedIncrement(&sink_references);
        *object = sink;
        return S_OK;
    }
    *object = NULL;
    return E_NOINTERFACE;
}

static ULONG STDMETHODCALLTYPE sink_add(IDispatch *sink)
{
    (void)sink;
    return InterlockedIncrement(&sink_references);
}

static ULONG STDMETHODCALLTYPE sink_release(IDispatch *sink)
{
    (void)sink;
    return InterlockedDecrement(&sink_references); /* static storage */
}

static HRESULT STDMETHODCALLTYPE sink_count(IDispatch *sink, UINT *count)
{
    (void)sink;
    *count = 0;
    return S_OK;
}

static HRESULT STDMETHODCALLTYPE sink_info(IDispatch *sink, UINT index, LCID lcid, ITypeInfo **info)
{
    (void)sink; (void)index; (void)lcid;
    *info = NULL;
    return E_NOTIMPL;
}

static HRESULT STDMETHODCALLTYPE sink_names(IDispatch *sink, REFIID iid, LPOLESTR *names, UINT count, LCID lcid, DISPID *ids)
{
    (void)sink; (void)iid; (void)names; (void)count; (void)lcid; (void)ids;
    return DISP_E_UNKNOWNNAME;
}

/* Argument `index` in declaration order; IDispatch passes them last first. */
static LONG event_long(const DISPPARAMS *params, UINT index)
{
    VARIANT value;
    LONG number = 0;
    VariantInit(&value);
    if (index < params->cArgs &&
        SUCCEEDED(VariantChangeType(&value, &params->rgvarg[params->cArgs - 1 - index], 0, VT_I4)))
        number = V_I4(&value);
    VariantClear(&value);
    return number;
}

static const WCHAR *event_string(const DISPPARAMS *params, UINT index)
{
    const VARIANT *value = index < params->cArgs ? &params->rgvarg[params->cArgs - 1 - index] : NULL;
    return value && V_VT(value) == VT_BSTR && V_BSTR(value) ? V_BSTR(value) : L"";
}

static HRESULT STDMETHODCALLTYPE sink_invoke(IDispatch *sink, DISPID id, REFIID iid, LCID lcid, WORD flags,
                                             DISPPARAMS *params, VARIANT *result, EXCEPINFO *exception, UINT *bad)
{
    LONG answer = S_OK;

    (void)sink; (void)iid; (void)lcid; (void)flags; (void)exception; (void)bad;
    trace_lifecycle("EVENT_BEGIN id=%ld", (long)id);
    if (id == event_command) trace_lifecycle("COMMAND_PRE command=%ld", (long)event_long(params, 0));
    if (id == event_prompt)
        answer = answer_prompt(event_long(params, 0), event_string(params, 1), event_long(params, 2), event_long(params, 3));
    else if (id == event_command)
        answer = command_opens(event_long(params, 0));
    else if (id == event_command_close)
        restore_step_preference();
    else if (id == event_new)
        set_new_units(params);
    else if (id == event_destroy)
    {
        closing = TRUE; /* follow_window() does the rest, once SOLIDWORKS has left */
        trace_lifecycle("DestroyNotify");
    }
    if (result)
    {
        V_VT(result) = VT_I4;
        V_I4(result) = answer;
    }
    trace_lifecycle("EVENT_END id=%ld", (long)id);
    return answer;
}

static IDispatchVtbl sink_vtable = {sink_query, sink_add, sink_release, sink_count, sink_info, sink_names, sink_invoke};
static IDispatch sink = {&sink_vtable};

/* sldworks.tlb next to the registered SLDWORKS.exe. */
static BOOL type_library_path(WCHAR *path, DWORD chars)
{
    WCHAR key[80], guid[40], *slash, *start = path;
    DWORD size = (chars - 16) * sizeof(WCHAR);
    CLSID clsid;

    if (FAILED(CLSIDFromProgID(L"SldWorks.Application", &clsid)) || !StringFromGUID2(&clsid, guid, ARRAYSIZE(guid)))
        return FALSE;
    swprintf(key, ARRAYSIZE(key), L"CLSID\\%ls\\LocalServer32", guid);
    if (RegGetValueW(HKEY_CLASSES_ROOT, key, NULL, RRF_RT_REG_SZ, NULL, path, &size)) return FALSE;
    if (*start == L'"') memmove(start, start + 1, (wcslen(start + 1) + 1) * sizeof(WCHAR));
    if (!(slash = wcsrchr(path, L'\\'))) return FALSE;
    wcscpy(slash, L"\\sldworks.tlb");
    return GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES;
}

/* Event identifiers by name: they belong to the installed version. */
static BOOL read_events(void)
{
    static WCHAR *const names[] = {L"PromptForFilenameNotify", L"CommandOpenPreNotify", L"CommandCloseNotify",
                                   L"FileNewNotify2", L"DestroyNotify"};
    DISPID *ids[] = {&event_prompt, &event_command, &event_command_close, &event_new, &event_destroy};
    WCHAR path[MAX_PATH + 16];
    ITypeLib *library = NULL;
    BOOL found = FALSE;
    UINT i, j, count;

    if (!type_library_path(path, ARRAYSIZE(path)) || FAILED(LoadTypeLibEx(path, REGKIND_NONE, &library))) return FALSE;
    count = ITypeLib_GetTypeInfoCount(library);
    for (i = 0; i < count && !found; i++)
    {
        BSTR name = NULL;
        ITypeInfo *info = NULL;
        TYPEATTR *attributes = NULL;

        if (SUCCEEDED(ITypeLib_GetDocumentation(library, i, &name, NULL, NULL, NULL)) && name &&
            !wcscmp(name, L"DSldWorksEvents") && SUCCEEDED(ITypeLib_GetTypeInfo(library, i, &info)) &&
            SUCCEEDED(ITypeInfo_GetTypeAttr(info, &attributes)))
        {
            events_iid = attributes->guid;
            ITypeInfo_ReleaseTypeAttr(info, attributes);
            found = TRUE;
            for (j = 0; j < ARRAYSIZE(names); j++)
                if (FAILED(ITypeInfo_GetIDsOfNames(info, (WCHAR **)&names[j], 1, ids[j]))) found = FALSE;
        }
        if (info) ITypeInfo_Release(info);
        SysFreeString(name);
    }
    ITypeLib_Release(library);
    return found;
}

/* Without the events every dialog is the one of SOLIDWORKS. */
static BOOL watch_events(void)
{
    const WCHAR *windows_dialogs = _wgetenv(L"CADNATIVEUI_WINDOWS_FILE_DIALOGS");
    IConnectionPointContainer *container;
    IConnectionPoint *point = NULL;
    HRESULT hr;

    if ((windows_dialogs && windows_dialogs[0]) || !read_events() ||
        FAILED(IDispatch_QueryInterface(app, &IID_IConnectionPointContainer, (void **)&container)))
        return FALSE;
    hr = IConnectionPointContainer_FindConnectionPoint(container, &events_iid, &point);
    IConnectionPointContainer_Release(container);
    if (FAILED(hr)) return FALSE;
    if (FAILED(IConnectionPoint_Advise(point, (IUnknown *)&sink, &event_cookie)))
    {
        IConnectionPoint_Release(point);
        return FALSE;
    }
    event_point = point;
    return TRUE;
}

/* ------------------------------------------------------------------ requests */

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
        if (save_as(request->text, number) && (number & OPEN_THE_COPY)) open_paths(request->text);
        break;
    case REQUEST_PACK_AND_GO:
        if (!request->text[0])
        {
            pass_pack_and_go = TRUE;
            PostMessageW(frame_hwnd, WM_COMMAND, MENU_PACK_AND_GO, 0);
            break;
        }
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

static void report(const char *stage)
{
    puts(stage);
    fflush(stdout);
}

/* Tell launch.py, once, that SOLIDWORKS has finished starting.  Only called for a visible, enabled frame that
 * has answered for SETTLE_TICKS.  A SOLIDWORKS without the property counts as started by then; any other error
 * (it is busy) is asked again at the next tick. */
static void report_ready(void)
{
    static BOOL reported;
    VARIANT result;
    HRESULT hr;

    if (reported) return;
    hr = invoke(app, L"StartupProcessCompleted", DISPATCH_PROPERTYGET | DISPATCH_METHOD, NULL, 0, &result);
    if (SUCCEEDED(hr)) reported = V_VT(&result) != VT_BOOL || V_BOOL(&result);
    else reported = hr == DISP_E_UNKNOWNNAME || hr == DISP_E_MEMBERNOTFOUND;
    VariantClear(&result);
    if (reported) report("ready");
}

/* Name the current menu on the frame; FALSE once SOLIDWORKS is gone. */
static BOOL publish_menu(void)
{
    WCHAR title[ARRAYSIZE(frame_title)];
    LONG hwnd, menu;
    DWORD_PTR answer;

    if (!frame_hwnd)
    {
        if (!get_long(frame, L"GetHWnd", DISPATCH_METHOD, &hwnd) || !hwnd) return TRUE;
        frame_hwnd = (HWND)(ULONG_PTR)(DWORD)hwnd;
        frame_thread = GetWindowThreadProcessId(frame_hwnd, &frame_process);
        SetPropW(bridge_window, frame_property, frame_hwnd);
    }
    if (!IsWindow(frame_hwnd)) return FALSE;
    if (closing || !IsWindowVisible(frame_hwnd) || !IsWindowEnabled(frame_hwnd)) return TRUE;
    /* A call made while SOLIDWORKS is still in the middle of something, such as closing a document (it answers
     * messages then too), may be carried out while the user quits, which SOLIDWORKS does not survive
     * (slduiu.dll reads through a null pointer, and its crash reporter stays behind for good).  The title
     * changes exactly then: SOLIDWORKS is only called once it has answered at once with the same title for
     * SETTLE_TICKS in a row. */
    if (!SendMessageTimeoutW(frame_hwnd, WM_NULL, 0, 0, SMTO_ABORTIFHUNG, BUSY_MS, &answer))
    {
        trace_lifecycle("MENU_BUSY");
        settled = 0;
        return TRUE;
    }
    title[0] = 0;
    GetWindowTextW(frame_hwnd, title, ARRAYSIZE(title));
    if (wcscmp(title, frame_title))
    {
        wcscpy(frame_title, title);
        menu_ticks = MENU_TICKS;
        realview_due = realview && title[0];
        settled = 0;
    }
    if (settled < SETTLE_TICKS)
    {
        settled++;
        return TRUE;
    }
    report_ready();
    if (realview_due)
    {
        realview_due = FALSE;
        show_realview(title);
    }
    if (menu_ticks > 0)
        menu_ticks--;
    else if (++idle_ticks < FALLBACK_TICKS)
        return TRUE;
    idle_ticks = 0;
    trace_lifecycle("MENU_CALL");
    if (get_long(frame, L"GetMenu", DISPATCH_METHOD, &menu) && menu != published_menu &&
        SetPropW(frame_hwnd, property_name, (HANDLE)(ULONG_PTR)(DWORD)menu))
    {
        published_menu = menu;
        SendNotifyMessageW(frame_hwnd, WM_MACDRV_NATIVE_MENU, 0, 0);
    }
    return TRUE;
}

static LRESULT CALLBACK bridge_proc(HWND hwnd, UINT message, WPARAM wparam, LPARAM lparam)
{
    if (message == WM_COPYDATA)
    {
        const COPYDATASTRUCT *data = (const COPYDATASTRUCT *)lparam;
        SIZE_T chars = data->cbData / sizeof(WCHAR);
        BOOL accepted = FALSE;
        WCHAR *text;

        if (!data->lpData || !chars || chars > 32768 || !(text = malloc((chars + 1) * sizeof(WCHAR)))) return FALSE;
        memcpy(text, data->lpData, chars * sizeof(WCHAR));
        text[chars] = 0;
        if (data->dwData == REQUEST_PANEL_RESULT)
        {
            panel_answer(text);
            accepted = TRUE;
        }
        else if (data->dwData >= REQUEST_OPEN && data->dwData <= REQUEST_PACK_AND_GO)
            accepted = post_request(data->dwData, text);
        free(text);
        return accepted;
    }
    return DefWindowProcW(hwnd, message, wparam, lparam);
}

static BOOL attach_solidworks(DWORD patience)
{
    CLSID clsid;
    IUnknown *unknown = NULL;
    VARIANT result, pinned;
    ULONGLONG deadline = GetTickCount64() + patience;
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

/* SOLIDWORKS hides its window first and then tears itself down.  An object of it that another program still
 * holds keeps its process running for good, or makes it fail inside CoUninitialize on the way out. */
static void let_go(void)
{
    trace_lifecycle("RELEASE_BEGIN");
    leave_events();
    if (frame) IDispatch_Release(frame);
    if (app) IDispatch_Release(app);
    frame = app = NULL;
    trace_lifecycle("RELEASE_END");
}

static BOOL solidworks_running(void)
{
    HANDLE process = frame_process ? OpenProcess(SYNCHRONIZE, FALSE, frame_process) : NULL;
    DWORD state;

    if (!process) return FALSE;
    state = WaitForSingleObject(process, 0);
    CloseHandle(process);
    return state == WAIT_TIMEOUT;
}

/* Let go of SOLIDWORKS once its window is hidden, also when DestroyNotify did not come, but not while it
 * tears itself down: anything called in it then, Unadvise and Release too, may be carried out in the middle,
 * which SOLIDWORKS does not survive (slduiu.dll reads through a null pointer; its crash reporter stays behind
 * and keeps the session from ending).  So its objects are let go when it has left, or after LETGO_TICKS.
 * A macro may hide the window too, and the user may cancel closing after DestroyNotify: a window that has
 * been there and ready for a while is taken up again (still subscribed, unless it was let go).
 * Returns FALSE when the user has quit and the window has stayed hidden. */
static BOOL follow_window(void)
{
    static BOOL shown;
    static int ready, hidden, waited;
    DWORD_PTR answer;

    if (!frame_hwnd) return TRUE;
    if (!IsWindowVisible(frame_hwnd))
    {
        ready = 0;
        if ((shown || closing) && (app || event_point) /* not while SOLIDWORKS is still starting */
            && (++waited >= LETGO_TICKS || !solidworks_running()))
            let_go();
        return !closing || ++hidden < HIDDEN_TICKS;
    }
    shown = TRUE;
    hidden = waited = 0;
    if (app && !closing) return TRUE;
    if (!IsWindowEnabled(frame_hwnd) || !SendMessageTimeoutW(frame_hwnd, WM_NULL, 0, 0, SMTO_ABORTIFHUNG, 100, &answer))
        ready = 0;
    else if (++ready >= (closing ? RETURN_TICKS : SHOWN_TICKS))
    {
        ready = 0;
        closing = FALSE;
        if (!app && !attach_solidworks(0)) let_go();
        if (app && !event_point) watch_events();
        frame_title[0] = 0; /* ask for the menu again */
    }
    return TRUE;
}

/* SOLIDWORKS leaves once its window is gone and no other program holds one of its objects.  If the user quits
 * while it is still answering a call of this bridge, such as opening an assembly, which goes on for seconds
 * after the document shows, it forgets to: its main thread then waits for messages without a window, for good.
 * The quit message it lost is posted again. */
static void finish_quit(void)
{
    HANDLE process;

    if (!frame_thread || !(process = OpenProcess(SYNCHRONIZE, FALSE, frame_process))) return;
    if (WaitForSingleObject(process, QUIT_PATIENCE_MS) == WAIT_TIMEOUT)
        PostThreadMessageW(frame_thread, WM_QUIT, 0, 0);
    CloseHandle(process);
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
    const WCHAR *graphics = _wgetenv(L"CADNATIVEUI_REALVIEW"), *tables = _wgetenv(L"CADNATIVEUI_DESIGN_TABLES");
    HWND window;
    BOOL frame_gone = FALSE;
    MSG msg;

    if (argc > 2 && !wcscmp(argv[1], L"--open")) return forward_open(argc, argv);
    realview = graphics && !wcscmp(graphics, L"1");
    lifecycle_trace = (graphics = _wgetenv(L"CADNATIVEUI_LIFECYCLE")) && !wcscmp(graphics, L"1");
    design_tables = tables && !wcscmp(tables, L"1");
    if (FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) return 2;
    if (!attach_solidworks(600000))
    {
        let_go();
        CoUninitialize();
        return 3;
    }
    report("attached");
    cls.lpfnWndProc = bridge_proc;
    cls.hInstance = GetModuleHandleW(NULL);
    cls.lpszClassName = L"CADNativeUI.Bridge";
    if (!RegisterClassW(&cls) ||
        !(window = CreateWindowExW(0, cls.lpszClassName, NULL, 0, 0, 0, 0, 0, HWND_MESSAGE, NULL, cls.hInstance, NULL)))
        return 4;
    bridge_window = window;
    SetTimer(window, POLL_TIMER, POLL_MS, NULL);
    publish_menu();
    watch_events();
    while (GetMessageW(&msg, NULL, 0, 0) > 0)
    {
        if (msg.message == WM_TIMER && msg.hwnd == window && msg.wParam == CHOICE_TIMER)
        {
            watch_question();
            continue;
        }
        if (msg.message == WM_TIMER && msg.hwnd == window)
        {
            if ((frame_gone = !publish_menu())) break;
            if (frame_hwnd && event_point) watch_question();
            if (!follow_window()) break;
            if (panel.pack && panel_not_taken())
            {
                RemovePropW(frame_hwnd, panel_property);
                forget_panel();
                post_request(REQUEST_PACK_AND_GO, L"");
            }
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
    if (frame_gone) /* see follow_window(); SOLIDWORKS may still send events, so messages are dispatched */
    {
        ULONGLONG until = GetTickCount64() + LETGO_TICKS * POLL_MS;
        HANDLE process = OpenProcess(SYNCHRONIZE, FALSE, frame_process);

        while (process && GetTickCount64() < until &&
               MsgWaitForMultipleObjects(1, &process, FALSE, (DWORD)(until - GetTickCount64()), QS_ALLINPUT)
                   == WAIT_OBJECT_0 + 1)
            while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE))
            {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        if (process) CloseHandle(process);
        trace_lifecycle("FRAME_GONE_WAIT_END");
    }
    DestroyWindow(window);
    let_go();
    if (frame_gone) finish_quit();
    CoUninitialize();
    return SESSION_OVER;
}
