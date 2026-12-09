/* Included by the existing COM probe after cad_edit_workflow.c. */
static BOOL replay_path(const WCHAR *path)
{
    const WCHAR prefix[] = L"C:\\CADNativeUIReplay-";
    if (_wcsnicmp(path, prefix, ARRAYSIZE(prefix) - 1)) return FALSE;
    const WCHAR *separator = wcschr(path + ARRAYSIZE(prefix) - 1, L'\\');
    return separator && !_wcsicmp(separator, L"\\Control.SLDPRT");
}

static int replay_boss_count(IDispatch *app, const WCHAR *path)
{
    if (!replay_path(path) || !ready(app, path)) return 3;
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return 4;
    unsigned features = 0, bosses = 0;
    WCHAR last[128] = L"";
    IDispatch *feature = get_object(doc, L"FirstFeature", DISPATCH_METHOD);
    IDispatch_Release(doc);
    while (feature && features < 1024) {
        VARIANT type;
        VariantInit(&type);
        invoke(feature, L"GetTypeName2", DISPATCH_METHOD, NULL, 0, &type);
        /* SOLIDWORKS 2025 types the Boss-Extrude accepted here as "ICE"; the
           control part already holds one as "Extrusion". */
        if (V_VT(&type) == VT_BSTR && V_BSTR(&type) &&
            (!wcscmp(V_BSTR(&type), L"Boss") || !wcscmp(V_BSTR(&type), L"BossThin") ||
             !wcscmp(V_BSTR(&type), L"Extrusion") || !wcscmp(V_BSTR(&type), L"ICE")))
            bosses++;
        if (V_VT(&type) == VT_BSTR && V_BSTR(&type)) {
            VARIANT name;
            VariantInit(&name);
            invoke(feature, L"Name", DISPATCH_PROPERTYGET, NULL, 0, &name);
            _snwprintf(last, ARRAYSIZE(last) - 1, L"%ls:%ls", V_BSTR(&type),
                       V_VT(&name) == VT_BSTR && V_BSTR(&name) ? V_BSTR(&name) : L"?");
            VariantClear(&name);
        }
        features++;
        VariantClear(&type);
        IDispatch *next = get_object(feature, L"GetNextFeature", DISPATCH_METHOD);
        IDispatch_Release(feature);
        feature = next;
    }
    if (feature) {
        IDispatch_Release(feature);
        return 5;
    }
    printf("cad_state features=%u bosses=%u last=%ls\n", features, bosses, last);
    return features ? 0 : 6;
}

static int replay_open_boss(IDispatch *app, const WCHAR *path)
{
    if (!replay_path(path) || !ready(app, path)) return 3;
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return 4;
    IDispatch *manager = get_object(doc, L"SketchManager", DISPATCH_PROPERTYGET);
    IDispatch *extension = get_object(doc, L"Extension", DISPATCH_PROPERTYGET);
    IDispatch *sketch = NULL, *feature = NULL, *circle = NULL;
    int status = 5;
    if (!manager || !extension) goto done;

    VARIANT callout;
    VariantInit(&callout);
    V_VT(&callout) = VT_DISPATCH;
    VARIANT selection[] = {integer(0), callout, integer(0), bool_argument(FALSE),
        workflow_double(0.), workflow_double(0.), workflow_double(0.),
        string(L"PLANE"), string(L"Front Plane")};
    BOOL selected = workflow_bool(extension, L"SelectByID2", selection, ARRAYSIZE(selection));
    VariantClear(&selection[7]);
    VariantClear(&selection[8]);
    if (!selected || !workflow_toggle_sketch(manager, FALSE)) goto done;
    sketch = get_object(manager, L"ActiveSketch", DISPATCH_PROPERTYGET);
    if (sketch) {
        VARIANT points[] = {workflow_double(.012), workflow_double(0.),
                            workflow_double(.023), workflow_double(.021)};
        circle = workflow_dispatch(manager, L"CreateCircleByRadius", points, ARRAYSIZE(points));
    }
    BOOL closed = workflow_toggle_sketch(manager, TRUE);
    if (!circle || !closed || !(feature = workflow_find_sketch_feature(doc, sketch))) goto done;
    VARIANT select_args[] = {integer(0), bool_argument(FALSE)};
    if (!workflow_bool(feature, L"Select2", select_args, ARRAYSIZE(select_args))) goto done;

    /* swCommands_ExtrudedBossBase opens the real PropertyManager. Acceptance
       and cancellation are driven by mouse events from the macOS harness. */
    VARIANT command[] = {string(L""), integer(8)};
    status = workflow_bool(app, L"RunCommand", command, ARRAYSIZE(command)) ? 0 : 6;
    VariantClear(&command[0]);

done:
    if (circle) IDispatch_Release(circle);
    if (feature) IDispatch_Release(feature);
    if (sketch) IDispatch_Release(sketch);
    if (manager) IDispatch_Release(manager);
    if (extension) IDispatch_Release(extension);
    IDispatch_Release(doc);
    return status;
}
