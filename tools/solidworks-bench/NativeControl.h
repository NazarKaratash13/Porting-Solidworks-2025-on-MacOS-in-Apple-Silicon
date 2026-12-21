#pragma once

static int native_command_state(IDispatch *app)
{
    fputs(LIVE_FRAME "{\"ok\":true,\"running_command\":", stdout);
    live_command(app);
    putchar('}');
    return 0;
}

static int native_selection_state(IDispatch *app)
{
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return live_error("No active SOLIDWORKS document", E_FAIL);
    fputs(LIVE_FRAME "{\"ok\":true,\"path\":", stdout);
    live_text(doc, L"GetPathName");
    fputs(",\"selection\":", stdout);
    live_selection(doc);
    putchar('}');
    IDispatch_Release(doc);
    return 0;
}

static IDispatch *native_feature(IDispatch *doc, const WCHAR *name)
{
    IDispatch *feature = get_object(doc, L"FirstFeature", DISPATCH_METHOD);
    IDispatch *found = NULL;
    unsigned count = 0;
    while (feature && count++ < 2048)
    {
        VARIANT label;
        invoke(feature, L"Name", DISPATCH_PROPERTYGET, NULL, 0, &label);
        BOOL matches = V_VT(&label) == VT_BSTR && V_BSTR(&label) && !wcscmp(name, V_BSTR(&label));
        VariantClear(&label);
        if (matches)
        {
            if (found) { IDispatch_Release(found); found = NULL; break; }
            IDispatch_AddRef(feature);
            found = feature;
        }
        IDispatch *next = get_object(feature, L"GetNextFeature", DISPATCH_METHOD);
        IDispatch_Release(feature);
        feature = next;
    }
    if (feature)
    {
        IDispatch_Release(feature);
        if (found) IDispatch_Release(found);
        return NULL;
    }
    return found;
}

static int native_select(IDispatch *app, const WCHAR *path, const WCHAR *name)
{
    if (!lab_armed() || !ready(app, path) || !no_active_command(app))
        return live_error("Selection requires the active laboratory document and no UI command", E_ACCESSDENIED);
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return live_error("No active document", E_FAIL);
    IDispatch *feature = document_has_path(doc, path) ? native_feature(doc, name) : NULL;
    IDispatch_Release(doc);
    if (!feature) return live_error("Feature name is missing or ambiguous in the active model", E_INVALIDARG);
    VARIANT args[] = {integer(0), bool_argument(FALSE)}, selected;
    HRESULT status = invoke(feature, L"Select2", DISPATCH_METHOD, args, ARRAYSIZE(args), &selected);
    BOOL ok = SUCCEEDED(status) && V_VT(&selected) == VT_BOOL && V_BOOL(&selected);
    VariantClear(&selected);
    IDispatch_Release(feature);
    return ok ? native_selection_state(app) : live_error("SOLIDWORKS rejected feature selection", status);
}

static int native_rebuild(IDispatch *app, const WCHAR *path)
{
    if (!lab_armed() || !ready(app, path) || !no_active_command(app))
        return live_error("Rebuild requires the active laboratory document and no UI command", E_ACCESSDENIED);
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return live_error("No active document", E_FAIL);
    BOOL rebuilt = document_has_path(doc, path) && live_boolean(doc, L"EditRebuild3", DISPATCH_METHOD);
    IDispatch_Release(doc);
    if (!rebuilt) return live_error("SOLIDWORKS did not confirm the rebuild", E_FAIL);
    fputs(LIVE_FRAME "{\"ok\":true,\"rebuilt\":true}", stdout);
    return 0;
}
