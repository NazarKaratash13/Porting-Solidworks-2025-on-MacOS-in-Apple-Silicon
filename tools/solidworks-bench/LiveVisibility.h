#pragma once

struct visibility_option {
    const WCHAR *name;
    WCHAR *object;
    WCHAR *property;
    BOOL trial;
};

static const struct visibility_option visibility_options[] = {
    {L"application", NULL, L"Visible", TRUE},
    {L"background", NULL, L"UserControlBackground", FALSE},
    {L"document", NULL, L"Visible", TRUE},
    {L"viewport-refresh", L"ActiveView", L"EnableGraphicsUpdate", TRUE},
    {L"tree-updates", L"FeatureManager", L"EnableFeatureTree", TRUE},
    {L"tree-input", L"FeatureManager", L"EnableFeatureTreeWindow", TRUE},
    {L"manager-tabs", L"ModelViewManager", L"FeatureManagerTabsVisible", TRUE},
};

static HRESULT visibility_read(IDispatch *object, WCHAR *property, BOOL *value)
{
    if (!object) return E_NOINTERFACE;
    VARIANT result;
    HRESULT status = invoke(object, property, DISPATCH_PROPERTYGET, NULL, 0, &result);
    if (SUCCEEDED(status))
    {
        if (V_VT(&result) == VT_BOOL) *value = V_BOOL(&result) != VARIANT_FALSE;
        else status = DISP_E_TYPEMISMATCH;
    }
    VariantClear(&result);
    return status;
}

static HRESULT visibility_write(IDispatch *object, WCHAR *property, BOOL enabled)
{
    VARIANT value = bool_argument(enabled), result;
    HRESULT status = invoke(object, property, DISPATCH_PROPERTYPUT, &value, 1, &result);
    VariantClear(&result);
    return status;
}

static IDispatch *visibility_object(const struct visibility_option *option, IDispatch *app, IDispatch *doc)
{
    if (!option->object)
    {
        IDispatch *target = wcscmp(option->name, L"document") ? app : doc;
        if (target) IDispatch_AddRef(target);
        return target;
    }
    return doc ? get_object(doc, option->object, DISPATCH_PROPERTYGET) : NULL;
}

static void visibility_field(HRESULT status, BOOL value)
{
    printf("{\"hresult\":\"0x%08lx\",\"value\":%s}", (unsigned long)status,
           FAILED(status) ? "null" : value ? "true" : "false");
}

static BOOL lab_armed(void)
{
    WCHAR opt_in[4];
    DWORD marker = GetFileAttributesW(L"C:\\sw-v3-native-ui-lab");
    return GetEnvironmentVariableW(L"SWV3_NATIVE_UI_LAB", opt_in, ARRAYSIZE(opt_in)) == 1 &&
           opt_in[0] == L'1' && marker != INVALID_FILE_ATTRIBUTES && !(marker & FILE_ATTRIBUTE_DIRECTORY);
}

static int visibility_query(IDispatch *app)
{
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    fputs(LIVE_FRAME "{\"ok\":true,\"active_mode\":\"compatibility-fallback\","
          "\"virtual_ui_available\":false,\"headless_interactive_available\":false,\"properties\":{", stdout);
    for (unsigned i = 0; i < ARRAYSIZE(visibility_options); ++i)
    {
        const struct visibility_option *option = &visibility_options[i];
        IDispatch *object = visibility_object(option, app, doc);
        if (i) putchar(',');
        live_string(option->name);
        putchar(':');
        BOOL value = FALSE;
        HRESULT status = visibility_read(object, option->property, &value);
        visibility_field(status, value);
        if (object) IDispatch_Release(object);
    }
    fputs("},\"document_visible\":{\"kind\":\"open-time flag\",\"tested\":false}}", stdout);
    if (doc) IDispatch_Release(doc);
    return 0;
}

static int lab_visibility_trial(IDispatch *app, const WCHAR *expected, const WCHAR *name)
{
    if (!lab_armed())
        return live_error("Visibility trials require the marker in a disposable prefix and SWV3_NATIVE_UI_LAB=1", E_ACCESSDENIED);
    const struct visibility_option *option = NULL;
    for (unsigned i = 0; i < ARRAYSIZE(visibility_options); ++i)
        if (!wcscmp(visibility_options[i].name, name)) option = &visibility_options[i];
    if (!option || !option->trial || document_kind(expected) != 1 || !ready(app, expected) || !no_active_command(app))
        return live_error("Unsupported visibility trial or wrong active fixture", E_INVALIDARG);

    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return live_error("No active fixture", E_FAIL);
    IDispatch *object = visibility_object(option, app, doc);
    struct live_geometry before = {0}, during = {0}, after = {0};
    BOOL original = FALSE, changed = FALSE, restored = FALSE;
    HRESULT initial = visibility_read(object, option->property, &original);
    if (!document_has_path(doc, expected) || FAILED(initial) || !live_geometry(doc, &before))
    {
        if (object) IDispatch_Release(object);
        IDispatch_Release(doc);
        return live_error("Fixture or initial property could not be read", FAILED(initial) ? initial : E_FAIL);
    }

    HWND frame = com_frame_window(app);
    const BOOL frame_before = frame && IsWindowVisible(frame);
    HRESULT set_status = visibility_write(object, option->property, !original);
    HRESULT during_status = visibility_read(object, option->property, &changed);
    const BOOL frame_during = frame && IsWindow(frame) && IsWindowVisible(frame);
    const BOOL active_during = ready(app, expected);
    IDispatch *view = get_object(doc, L"ActiveView", DISPATCH_PROPERTYGET);
    const BOOL view_during = view != NULL;
    if (view) IDispatch_Release(view);
    const BOOL geometry_during = live_geometry(doc, &during);
    HRESULT restore_status = visibility_write(object, option->property, original);
    HRESULT after_status = visibility_read(object, option->property, &restored);
    const BOOL frame_after = frame && IsWindow(frame) && IsWindowVisible(frame);
    const BOOL geometry_after = live_geometry(doc, &after);
    const BOOL restored_ok = SUCCEEDED(restore_status) && SUCCEEDED(after_status) &&
                             restored == original && frame_after == frame_before && ready(app, expected) &&
                             geometry_after && fabs(after.volume - before.volume) <= before.volume * 1e-10;
    IDispatch_Release(object);
    IDispatch_Release(doc);
    printf(LIVE_FRAME "{\"ok\":%s,\"trial\":", restored_ok ? "true" : "false");
    live_string(name);
    fputs(",\"before\":", stdout); visibility_field(initial, original);
    printf(",\"write_hresult\":\"0x%08lx\",\"during\":", (unsigned long)set_status);
    visibility_field(during_status, changed);
    printf(",\"restore_hresult\":\"0x%08lx\",\"after\":", (unsigned long)restore_status);
    visibility_field(after_status, restored);
    printf(",\"frame_visible\":[%s,%s,%s],\"document_active_during\":%s,\"view_object_during\":%s,\"before_geometry\":",
           frame_before ? "true" : "false", frame_during ? "true" : "false", frame_after ? "true" : "false",
           active_during ? "true" : "false", view_during ? "true" : "false");
    live_geometry_json(before);
    fputs(",\"during_geometry\":", stdout);
    if (geometry_during) live_geometry_json(during); else fputs("null", stdout);
    putchar('}');
    return restored_ok ? 0 : 4;
}

static HRESULT set_part_open_visibility(IDispatch *app, BOOL visible)
{
    VARIANT args[] = {integer(1), bool_argument(visible)}, result;
    HRESULT status = invoke(app, L"DocumentVisible", DISPATCH_METHOD, args, ARRAYSIZE(args), &result);
    VariantClear(&result);
    return status;
}

static int lab_headless_open(IDispatch *app, const WCHAR *path)
{
    if (!lab_armed())
        return live_error("Headless opening requires the disposable visibility lab", E_ACCESSDENIED);
    const WCHAR *filename = wcsrchr(path, L'\\');
    if (!filename || _wcsicmp(filename + 1, L"IPC-Hidden.SLDPRT") ||
        GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES || !no_active_command(app))
        return live_error("Expected IPC-Hidden.SLDPRT and no running command", E_INVALIDARG);
    VARIANT pathname = string(path);
    IDispatch *existing = live_object(app, L"GetOpenDocumentByName", DISPATCH_METHOD, &pathname, 1);
    if (existing)
    {
        IDispatch_Release(existing);
        VariantClear(&pathname);
        return live_error("The hidden fixture must start closed", E_INVALIDARG);
    }

    LONG errors = 0, warnings = 0;
    HRESULT hidden = set_part_open_visibility(app, FALSE);
    VARIANT args[] = {output_integer(&warnings), output_integer(&errors), string(L""),
                      integer(1), integer(1), pathname}, opened;
    VariantInit(&opened);
    HRESULT status = SUCCEEDED(hidden)
        ? invoke(app, L"OpenDoc6", DISPATCH_METHOD, args, ARRAYSIZE(args), &opened) : hidden;
    HRESULT restored = set_part_open_visibility(app, TRUE);
    VariantClear(&args[2]);
    VariantClear(&pathname);
    IDispatch *doc = V_VT(&opened) == VT_DISPATCH ? V_DISPATCH(&opened) : NULL;
    if (FAILED(status) || !doc || !document_has_path(doc, path))
    {
        VariantClear(&opened);
        return live_error("DocumentVisible(false) did not open the expected fixture", status);
    }

    BOOL visible = FALSE;
    HRESULT read_status = visibility_read(doc, L"Visible", &visible);
    IDispatch *view = get_object(doc, L"ActiveView", DISPATCH_PROPERTYGET);
    BOOL has_view = view != NULL;
    if (view) IDispatch_Release(view);
    struct live_geometry geometry = {0};
    BOOL measured = live_geometry(doc, &geometry);
    VARIANT title, close_result;
    VariantInit(&close_result);
    invoke(doc, L"GetTitle", DISPATCH_METHOD, NULL, 0, &title);
    HRESULT closed = saved_document(doc) && V_VT(&title) == VT_BSTR
        ? invoke(app, L"CloseDoc", DISPATCH_METHOD, &title, 1, &close_result) : E_ABORT;
    VariantClear(&close_result);
    VariantClear(&title);
    VariantClear(&opened);
    BOOL ok = SUCCEEDED(restored) && SUCCEEDED(read_status) && !visible && !has_view && SUCCEEDED(closed) && measured && !errors;
    printf(LIVE_FRAME "{\"ok\":%s,\"trial\":\"headless-document-open\",\"path\":", ok ? "true" : "false");
    live_string(path);
    fputs(",\"document_visible\":", stdout); visibility_field(read_status, visible);
    printf(",\"active_view_exists\":%s,\"restore_open_policy\":\"0x%08lx\",\"close_hresult\":\"0x%08lx\","
           "\"open_errors\":%ld,\"open_warnings\":%ld,\"geometry\":",
           has_view ? "true" : "false", (unsigned long)restored, (unsigned long)closed, errors, warnings);
    if (measured) live_geometry_json(geometry); else fputs("null", stdout);
    putchar('}');
    return ok ? 0 : 4;
}

static BOOL CALLBACK visible_feature_tree(HWND window, LPARAM target)
{
    WCHAR class_name[64] = {0};
    if (IsWindowVisible(window) && GetClassNameW(window, class_name, ARRAYSIZE(class_name)) &&
        !_wcsicmp(class_name, L"SysTreeView32"))
    {
        *(HWND *)target = window;
        return FALSE;
    }
    return TRUE;
}

static int lab_tree_redraw(IDispatch *app, const WCHAR *path)
{
    if (!lab_armed()) return live_error("WM_SETREDRAW requires the disposable visibility lab", E_ACCESSDENIED);
    if (document_kind(path) != 1 || !ready(app, path) || !no_active_command(app))
        return live_error("The expected part must be active with no running command", E_INVALIDARG);
    HWND frame = com_frame_window(app), tree = NULL;
    if (frame) EnumChildWindows(frame, visible_feature_tree, (LPARAM)&tree);
    if (!tree || GetPropW(tree, L"SysSetRedraw")) return live_error("No eligible visible tree control", E_FAIL);
    DWORD_PTR ignored;
    BOOL disabled = SendMessageTimeoutW(tree, WM_SETREDRAW, FALSE, 0, SMTO_ABORTIFHUNG, 700, &ignored) != 0;
    BOOL visible = IsWindowVisible(tree);
    BOOL enabled = IsWindowEnabled(tree);
    BOOL redraw_marker = GetPropW(tree, L"SysSetRedraw") != NULL;
    BOOL restored = IsWindow(tree) &&
        SendMessageTimeoutW(tree, WM_SETREDRAW, TRUE, 0, SMTO_ABORTIFHUNG, 700, &ignored) != 0 &&
        IsWindowVisible(tree);
    if (restored) RedrawWindow(tree, NULL, NULL, RDW_ERASE | RDW_FRAME | RDW_INVALIDATE | RDW_ALLCHILDREN);
    printf(LIVE_FRAME "{\"ok\":%s,\"trial\":\"WM_SETREDRAW\",\"class\":\"SysTreeView32\","
           "\"signal_delivered\":%s,\"visible_during\":%s,\"enabled_during\":%s,"
           "\"redraw_marker_during\":%s,\"restored_visible\":%s}",
           disabled && restored ? "true" : "false", disabled ? "true" : "false",
           visible ? "true" : "false", enabled ? "true" : "false", redraw_marker ? "true" : "false",
           restored ? "true" : "false");
    return disabled && restored ? 0 : 4;
}
