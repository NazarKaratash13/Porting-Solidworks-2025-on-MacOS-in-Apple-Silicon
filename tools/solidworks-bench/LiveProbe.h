#pragma once

#include <locale.h>

#define LIVE_FRAME "SWV3-IPC/1\t"
#define LIVE_ANY (DISPATCH_PROPERTYGET | DISPATCH_METHOD)

static void live_string(const WCHAR *value)
{
    if (!value) { fputs("null", stdout); return; }
    const int size = WideCharToMultiByte(CP_UTF8, 0, value, -1, NULL, 0, NULL, NULL);
    char *text = size > 0 ? malloc(size) : NULL;
    if (!text || !WideCharToMultiByte(CP_UTF8, 0, value, -1, text, size, NULL, NULL))
    {
        free(text);
        fputs("null", stdout);
        return;
    }
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)text; *p; ++p)
    {
        if (*p < 0x20) printf("\\u%04x", (unsigned)*p);
        else
        {
            if (*p == '"' || *p == '\\') putchar('\\');
            putchar(*p);
        }
    }
    putchar('"');
    free(text);
}

static int live_error(const char *message, HRESULT status)
{
    printf(LIVE_FRAME "{\"ok\":false,\"error\":\"%s\",\"hresult\":\"0x%08lx\"}", message, (unsigned long)status);
    return 3;
}

static IDispatch *live_object(IDispatch *object, WCHAR *member, WORD flags, VARIANT *args, UINT count)
{
    VARIANT result;
    if (SUCCEEDED(invoke(object, member, flags, args, count, &result)) && V_VT(&result) == VT_DISPATCH)
        return V_DISPATCH(&result);
    VariantClear(&result);
    return NULL;
}

static void live_text(IDispatch *object, WCHAR *member)
{
    VARIANT result;
    invoke(object, member, LIVE_ANY, NULL, 0, &result);
    live_string(V_VT(&result) == VT_BSTR ? V_BSTR(&result) : NULL);
    VariantClear(&result);
}

static BOOL live_long(IDispatch *object, WCHAR *member, VARIANT *args, UINT count, LONG *value)
{
    VARIANT result;
    HRESULT status = invoke(object, member, LIVE_ANY, args, count, &result);
    BOOL valid = SUCCEEDED(status) && (V_VT(&result) == VT_I4 || V_VT(&result) == VT_I2);
    if (valid) *value = V_VT(&result) == VT_I4 ? V_I4(&result) : V_I2(&result);
    VariantClear(&result);
    return valid;
}

static void live_long_or_null(BOOL valid, const LONG *value)
{
    if (valid) printf("%ld", *value);
    else fputs("null", stdout);
}

static BOOL live_boolean(IDispatch *object, WCHAR *member, WORD flags)
{
    VARIANT result;
    HRESULT status = invoke(object, member, flags, NULL, 0, &result);
    BOOL value = SUCCEEDED(status) && V_VT(&result) == VT_BOOL && V_BOOL(&result);
    VariantClear(&result);
    return value;
}

struct live_geometry { double volume, mass; };

static BOOL live_geometry(IDispatch *doc, struct live_geometry *measured)
{
    IDispatch *extension = get_object(doc, L"Extension", DISPATCH_PROPERTYGET);
    IDispatch *mass = extension ? get_object(extension, L"CreateMassProperty2", DISPATCH_METHOD) : NULL;
    VARIANT units = bool_argument(TRUE), result;
    BOOL valid = FALSE;
    if (mass)
    {
        HRESULT status = invoke(mass, L"UseSystemUnits", DISPATCH_PROPERTYPUT, &units, 1, &result);
        VariantClear(&result);
        valid = SUCCEEDED(status) && real_property(mass, L"Volume", &measured->volume) &&
                real_property(mass, L"Mass", &measured->mass) && measured->volume > 0;
        IDispatch_Release(mass);
    }
    if (extension) IDispatch_Release(extension);
    return valid;
}

static void live_geometry_json(struct live_geometry measured)
{
    printf("{\"volume_m3\":%.17g,\"mass_kg\":%.17g}", measured.volume, measured.mass);
}

static void live_tree_items(IDispatch *first, unsigned depth, unsigned *remaining, BOOL *truncated)
{
    putchar('[');
    BOOL comma = FALSE;
    while (first && *remaining && depth < 64)
    {
        if (comma) putchar(',');
        comma = TRUE;
        --*remaining;
        fputs("{\"text\":", stdout);
        live_text(first, L"Text");
        LONG type = 0;
        fputs(",\"object_type\":", stdout);
        live_long_or_null(live_long(first, L"ObjectType", NULL, 0, &type), &type);
        fputs(",\"children\":", stdout);
        IDispatch *child = get_object(first, L"GetFirstChild", DISPATCH_METHOD);
        live_tree_items(child, depth + 1, remaining, truncated);
        putchar('}');
        IDispatch *next = get_object(first, L"GetNext", DISPATCH_METHOD);
        IDispatch_Release(first);
        first = next;
    }
    if (first)
    {
        *truncated = TRUE;
        IDispatch_Release(first);
    }
    putchar(']');
}

static void live_tree(IDispatch *doc)
{
    IDispatch *manager = get_object(doc, L"FeatureManager", DISPATCH_PROPERTYGET);
    VARIANT pane = integer(1); /* swFeatMgrPaneBottom */
    IDispatch *root = manager ? live_object(manager, L"GetFeatureTreeRootItem2", DISPATCH_METHOD, &pane, 1) : NULL;
    if (manager) IDispatch_Release(manager);
    if (!root) { fputs("null", stdout); return; }
    unsigned remaining = 2048;
    BOOL truncated = FALSE;
    fputs("{\"nodes\":", stdout);
    live_tree_items(root, 0, &remaining, &truncated);
    printf(",\"node_count\":%u,\"truncated\":%s}", 2048 - remaining, truncated ? "true" : "false");
}

static void live_selection(IDispatch *doc)
{
    IDispatch *manager = get_object(doc, L"SelectionManager", DISPATCH_PROPERTYGET);
    LONG count = 0;
    VARIANT any_mark = integer(-1);
    if (!manager || !live_long(manager, L"GetSelectedObjectCount2", &any_mark, 1, &count) || count < 0)
        fputs("null", stdout);
    else
    {
        printf("{\"count\":%ld,\"items\":[", count);
        for (LONG index = 1; index <= count && index <= 256; ++index)
        {
            const VARIANT item_index = integer(index);
            VARIANT args[] = {any_mark, item_index};
            LONG type = 0, mark = 0;
            printf("%s{\"index\":%ld,\"type\":", index > 1 ? "," : "", index);
            live_long_or_null(live_long(manager, L"GetSelectedObjectType3", args, 2, &type), &type);
            fputs(",\"mark\":", stdout);
            live_long_or_null(live_long(manager, L"GetSelectedObjectMark", &args[1], 1, &mark), &mark);
            IDispatch *item = live_object(manager, L"GetSelectedObject6", DISPATCH_METHOD, args, 2);
            if (item)
            {
                fputs(",\"name\":", stdout);
                live_text(item, L"Name");
                fputs(",\"feature_type\":", stdout);
                live_text(item, L"GetTypeName2");
                if (type == 2) /* swSelFACES */
                {
                    VARIANT area;
                    invoke(item, L"GetArea", DISPATCH_METHOD, NULL, 0, &area);
                    fputs(",\"area_m2\":", stdout);
                    if (V_VT(&area) == VT_R8 && isfinite(V_R8(&area))) printf("%.17g", V_R8(&area));
                    else fputs("null", stdout);
                    VariantClear(&area);
                }
                IDispatch_Release(item);
            }
            putchar('}');
        }
        printf("],\"truncated\":%s}", count > 256 ? "true" : "false");
    }
    if (manager) IDispatch_Release(manager);
}

static HRESULT running_command(IDispatch *app, LONG *command_id, BSTR *title, VARIANT_BOOL *active)
{
    VARIANT arguments[3] = {0}, result;
    V_VT(&arguments[0]) = VT_BOOL | VT_BYREF;
    V_BOOLREF(&arguments[0]) = active;
    V_VT(&arguments[1]) = VT_BSTR | VT_BYREF;
    V_BSTRREF(&arguments[1]) = title;
    arguments[2] = output_integer(command_id);
    HRESULT status = invoke(app, L"GetRunningCommandInfo", DISPATCH_METHOD, arguments, 3, &result);
    VariantClear(&result);
    return status;
}

static void live_command(IDispatch *app)
{
    LONG id = 0;
    BSTR title = NULL;
    VARIANT_BOOL active = VARIANT_FALSE;
    HRESULT status = running_command(app, &id, &title, &active);
    if (SUCCEEDED(status))
    {
        printf("{\"id\":%ld,\"ui_active\":%s,\"property_manager_title\":", id, active ? "true" : "false");
        live_string(title);
        putchar('}');
    }
    else printf("{\"hresult\":\"0x%08lx\"}", (unsigned long)status);
    SysFreeString(title);
}

static BOOL no_active_command(IDispatch *app)
{
    LONG id = 0;
    BSTR title = NULL;
    VARIANT_BOOL active = VARIANT_FALSE;
    HRESULT status = running_command(app, &id, &title, &active);
    SysFreeString(title);
    return SUCCEEDED(status) && !active;
}

static IDispatch *live_dimension(IDispatch *doc, const WCHAR *name)
{
    VARIANT dimension = string(name);
    IDispatch *result = live_object(doc, L"Parameter", LIVE_ANY, &dimension, 1);
    VariantClear(&dimension);
    return result;
}

static int live_snapshot(IDispatch *app, const WCHAR *parameter)
{
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return live_error("No active SOLIDWORKS document", E_FAIL);
    fputs(LIVE_FRAME "{\"ok\":true,\"revision\":", stdout);
    live_text(app, L"RevisionNumber");
    fputs(",\"path\":", stdout);
    live_text(doc, L"GetPathName");
    fputs(",\"title\":", stdout);
    live_text(doc, L"GetTitle");
    fputs(",\"running_command\":", stdout);
    live_command(app);
    fputs(",\"selection\":", stdout);
    live_selection(doc);
    fputs(",\"feature_tree\":", stdout);
    live_tree(doc);
    fputs(",\"geometry\":", stdout);
    struct live_geometry measured = {0};
    if (live_geometry(doc, &measured)) live_geometry_json(measured);
    else fputs("null", stdout);
    if (parameter)
    {
        double value = 0;
        IDispatch *dimension = live_dimension(doc, parameter);
        fputs(",\"verified_dimension\":{\"name\":", stdout);
        live_string(parameter);
        fputs(",\"metres\":", stdout);
        if (dimension && real_property(dimension, L"SystemValue", &value)) printf("%.17g", value);
        else fputs("null", stdout);
        if (dimension) IDispatch_Release(dimension);
        putchar('}');
    }
    putchar('}');
    IDispatch_Release(doc);
    return 0;
}

static BOOL saved_document(IDispatch *doc)
{
    VARIANT changed;
    HRESULT status = invoke(doc, L"GetSaveFlag", DISPATCH_METHOD, NULL, 0, &changed);
    BOOL saved = SUCCEEDED(status) && V_VT(&changed) == VT_BOOL && !V_BOOL(&changed);
    VariantClear(&changed);
    return saved;
}

static BOOL change_dimension(IDispatch *dimension, double value)
{
    LONG code = -1;
    VARIANT unused;
    VariantInit(&unused);
    VARIANT args[] = {unused, integer(1), real(value)}; /* swSetValue_InThisConfiguration */
    return live_long(dimension, L"SetSystemValue3", args, 3, &code) && code == 0;
}

static int live_edit(IDispatch *app, const WCHAR *source, const WCHAR *destination,
                     const WCHAR *name, const WCHAR *value)
{
    WCHAR *end = NULL;
    double requested = wcstod(value, &end);
    if (document_kind(source) != 1 || document_kind(destination) != 1 || !_wcsicmp(source, destination) ||
        GetFileAttributesW(destination) != INVALID_FILE_ATTRIBUTES || GetLastError() != ERROR_FILE_NOT_FOUND ||
        end == value || *end || !isfinite(requested) || requested <= 0 || requested > 10)
        return live_error("Expected a new SLDPRT destination and a finite dimension in (0, 10] metres", E_INVALIDARG);
    const WCHAR *filename = wcsrchr(source, L'\\');
    const WCHAR *output = wcsrchr(destination, L'\\');
    if (!filename || !output || filename - source != output - destination ||
        _wcsnicmp(source, destination, filename - source) || _wcsicmp(filename + 1, L"IPC-Control.SLDPRT"))
        return live_error("Operation requires a test copy named IPC-Control.SLDPRT and a sibling destination", E_INVALIDARG);
    if (!no_active_command(app) || !ready(app, source))
        return live_error("The expected test copy must be active with no running UI command", E_FAIL);

    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return live_error("The active document was closed", E_FAIL);
    IDispatch *dimension = live_dimension(doc, name);
    struct live_geometry before = {0}, after = {0};
    double old = 0, actual = 0;
    const char *error = NULL;
    if (!document_has_path(doc, source))
        error = "The active test document changed before the edit";
    else if (!saved_document(doc))
        error = "The test part has unsaved changes or its saved state is unavailable";
    else if (!dimension || !real_property(dimension, L"SystemValue", &old))
        error = "The requested test dimension is unavailable";
    else if (fabs(old - requested) <= 1e-10)
        error = "The requested depth is already set";
    else if (!live_geometry(doc, &before))
        error = "SOLIDWORKS did not provide the original volume";
    else if (!change_dimension(dimension, requested) || !live_boolean(doc, L"EditRebuild3", DISPATCH_METHOD) ||
             !real_property(dimension, L"SystemValue", &actual) || fabs(actual - requested) > 1e-10 ||
             !live_geometry(doc, &after) || fabs(before.volume - after.volume) <= before.volume * 1e-8)
        error = "Original SOLIDWORKS did not confirm the dimension and volume change; test copy may be edited";
    else if (!ready(app, source) || GetFileAttributesW(destination) != INVALID_FILE_ATTRIBUTES ||
             GetLastError() != ERROR_FILE_NOT_FOUND || save_document(doc, destination, 1))
        error = "Original SOLIDWORKS SaveAs3 failed; check the test copy and destination";

    if (dimension) IDispatch_Release(dimension);
    IDispatch_Release(doc);
    if (error) return live_error(error, E_FAIL);
    fputs(LIVE_FRAME "{\"ok\":true,\"operation\":\"SetSystemValue3 / EditRebuild3 / SaveAs3\",\"dimension\":", stdout);
    live_string(name);
    printf(",\"before_m\":%.17g,\"after_m\":%.17g,\"before\":", old, actual);
    live_geometry_json(before);
    fputs(",\"after\":", stdout);
    live_geometry_json(after);
    fputs(",\"saved\":", stdout);
    live_string(destination);
    putchar('}');
    return 0;
}

static int live_reopen(IDispatch *app, const WCHAR *path, const WCHAR *parameter)
{
    if (document_kind(path) != 1 || !ready(app, path))
        return live_error("The saved test result is not the active part", E_INVALIDARG);
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return live_error("The active document was closed", E_FAIL);
    VARIANT title, result;
    invoke(doc, L"GetTitle", DISPATCH_METHOD, NULL, 0, &title);
    BOOL saved = document_has_path(doc, path) && saved_document(doc);
    IDispatch_Release(doc);
    if (!saved || V_VT(&title) != VT_BSTR || !V_BSTR(&title))
    {
        VariantClear(&title);
        return live_error("Cannot close an unsaved or unidentified document", E_FAIL);
    }
    HRESULT status = invoke(app, L"CloseDoc", DISPATCH_METHOD, &title, 1, &result);
    VariantClear(&result);
    VariantClear(&title);
    VARIANT name = string(path);
    IDispatch *still_open = live_object(app, L"GetOpenDocumentByName", DISPATCH_METHOD, &name, 1);
    VariantClear(&name);
    if (still_open) IDispatch_Release(still_open);
    if (FAILED(status) || still_open || open_document(app, path) || !ready(app, path))
        return live_error("Could not close and reload the saved test part", E_FAIL);
    return live_snapshot(app, parameter);
}

#include "NativeUIScanner.h"
#include "NativeUIAccessibility.h"
#include "NativeUIEvents.h"
#include "LiveVisibility.h"
#include "NativeControl.h"
#include "LiveProfiling.h"

static int live_open(IDispatch *app, const WCHAR *path)
{
    if (!document_kind(path) || !no_active_command(app))
        return live_error("Expected a native SOLIDWORKS file with no active UI command", E_INVALIDARG);
    if (open_document(app, path) || !ready(app, path))
        return live_error("SOLIDWORKS did not open and activate the requested file", E_FAIL);
    fputs(LIVE_FRAME "{\"ok\":true,\"opened\":", stdout);
    live_string(path);
    putchar('}');
    return 0;
}


static int live_request(IDispatch *app, char *line, BOOL diagnostics, LONGLONG queued)
{
    LONGLONG began = !strncmp(line, "profile\t", 8) ? dispatch_clock() : 0;
    WCHAR request[16384];
    int status = 2;
    setlocale(LC_NUMERIC, "C");
    char *newline = strchr(line, '\n');
    if (newline) *newline = '\0';
    if (!newline || !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, line, -1, request, ARRAYSIZE(request)))
    {
        status = live_error("Invalid UTF-8 or unterminated IPC request", E_INVALIDARG);
        putchar('\n');
        return status;
    }
    WCHAR *args[6] = {request};
    unsigned count = 1;
    for (WCHAR *tab = request; (tab = wcschr(tab, L'\t')) && count < ARRAYSIZE(args);)
    {
        *tab++ = 0;
        args[count++] = tab;
    }
    if (!app) status = live_error("No running SOLIDWORKS COM session in this Wine prefix", MK_E_UNAVAILABLE);
    else if (!diagnostics && (!wcsncmp(args[0], L"scan", 4) || !wcsncmp(args[0], L"lab-", 4)))
        status = live_error("Scanner and visibility trials use a separate one-shot Probe", E_INVALIDARG);
    else if (count == 2 && !wcscmp(args[0], L"profile")) status = live_profile(app, args[1], began, queued);
    else if (count == 1 && !wcscmp(args[0], L"ping")) { fputs(LIVE_FRAME "{\"ok\":true,\"pong\":true}", stdout); status = 0; }
    else if (count == 1 && !wcscmp(args[0], L"command-state")) status = native_command_state(app);
    else if (count == 1 && !wcscmp(args[0], L"selection-state")) status = native_selection_state(app);
    else if (count == 3 && !wcscmp(args[0], L"select-feature")) status = native_select(app, args[1], args[2]);
    else if (count == 2 && !wcscmp(args[0], L"rebuild")) status = native_rebuild(app, args[1]);
    else if ((count == 1 || count == 2) && !wcscmp(args[0], L"snapshot")) status = live_snapshot(app, args[1]);
    else if (count == 1 && !wcscmp(args[0], L"scan")) status = scan_native_ui(app);
    else if (count == 1 && !wcscmp(args[0], L"scan-ax")) status = scan_accessibility(app);
    else if (count == 2 && !wcscmp(args[0], L"scan-events")) status = scan_ui_events(app, args[1]);
    else if (count == 1 && !wcscmp(args[0], L"visibility")) status = visibility_query(app);
    else if (count == 3 && !wcscmp(args[0], L"lab-visibility")) status = lab_visibility_trial(app, args[1], args[2]);
    else if (count == 2 && !wcscmp(args[0], L"lab-tree-redraw")) status = lab_tree_redraw(app, args[1]);
    else if (count == 2 && !wcscmp(args[0], L"lab-headless-open")) status = lab_headless_open(app, args[1]);
    else if (count == 2 && !wcscmp(args[0], L"open")) status = live_open(app, args[1]);
    else if (count == 5 && !wcscmp(args[0], L"edit-fixture")) status = live_edit(app, args[1], args[2], args[3], args[4]);
    else if ((count == 2 || count == 3) && !wcscmp(args[0], L"reopen")) status = live_reopen(app, args[1], args[2]);
    else status = live_error("Unknown IPC command or wrong number of arguments", E_INVALIDARG);
    putchar('\n');
    return status;
}

static int live_ipc(IDispatch *app)
{
    char line[16384];
    return fgets(line, sizeof(line), stdin) ? live_request(app, line, TRUE, 0) : 2;
}
