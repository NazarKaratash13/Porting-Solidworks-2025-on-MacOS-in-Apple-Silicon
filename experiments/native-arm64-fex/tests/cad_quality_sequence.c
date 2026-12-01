/* Included in the laboratory SolidWorks COM probe after the reference helpers. */

struct quality_part {
    IDispatch *document;
    IUnknown *identity;
    LONG original;
    unsigned occurrences;
};

static BOOL quality_value(IDispatch *document, WCHAR *method, LONG *value)
{
    VARIANT result;
    HRESULT hr = invoke(document, method, DISPATCH_METHOD, NULL, 0, &result);
    BOOL valid = SUCCEEDED(hr) && (V_VT(&result) == VT_I2 || V_VT(&result) == VT_I4);
    if (valid) *value = V_VT(&result) == VT_I2 ? V_I2(&result) : V_I4(&result);
    VariantClear(&result);
    return valid;
}

static int report_open_documents(IDispatch *app)
{
    LONG count;
    if (!quality_value(app, L"GetDocumentCount", &count) || count < 0) return 4;
    printf("open-documents %ld\n", (long)count);
    return 0;
}

static IDispatch *quality_component(SAFEARRAY *components, VARTYPE type, LONG index)
{
    IDispatch *component = NULL;
    if (type == VT_DISPATCH) {
        HRESULT hr = SafeArrayGetElement(components, &index, &component);
        return SUCCEEDED(hr) ? component : NULL;
    }
    if (type == VT_VARIANT) {
        VARIANT element;
        VariantInit(&element);
        if (SUCCEEDED(SafeArrayGetElement(components, &index, &element)) && V_VT(&element) == VT_DISPATCH) {
            component = V_DISPATCH(&element);
            V_VT(&element) = VT_EMPTY;
        }
        VariantClear(&element);
    }
    return component;
}

static BOOL set_quality_value(IDispatch *document, LONG quality)
{
    VARIANT arg = integer(quality), result;
    HRESULT hr = invoke(document, L"SetTessellationQuality", DISPATCH_METHOD, &arg, 1, &result);
    VariantClear(&result);
    return SUCCEEDED(hr);
}

static int sequence_quality(IDispatch *app, const WCHAR *fixture, BOOL apply)
{
    VARIANT components, nested = bool_argument(FALSE);
    struct quality_part *parts = NULL;
    IDispatch *assembly = NULL;
    unsigned unique = 0, occurrences = 0, subassemblies = 0, unavailable = 0;
    LONG lower, upper, original = -1;
    int status = 3;

    VariantInit(&components);
    if (!ready(app, fixture) || !(assembly = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET)))
        return 3;
    if (!quality_value(assembly, L"GetTessellationQuality", &original)) goto done;
    HRESULT hr = invoke(assembly, L"GetComponents", DISPATCH_METHOD, &nested, 1, &components);
    if (FAILED(hr) || !(V_VT(&components) & VT_ARRAY) || !V_ARRAY(&components) ||
        SafeArrayGetDim(V_ARRAY(&components)) != 1 ||
        FAILED(SafeArrayGetLBound(V_ARRAY(&components), 1, &lower)) ||
        FAILED(SafeArrayGetUBound(V_ARRAY(&components), 1, &upper)) ||
        (LONGLONG)upper - lower + 1 != 733) {
        fprintf(stderr, "Component inventory failed hr=%08lx vt=%u\n", (unsigned long)hr, V_VT(&components));
        goto done;
    }
    parts = calloc(733, sizeof(*parts));
    if (!parts) goto done;
    for (unsigned index = 0; index < 733; ++index) {
        IDispatch *component = quality_component(V_ARRAY(&components), V_VT(&components) & VT_TYPEMASK, lower + index);
        IDispatch *doc = component ? get_object(component, L"GetModelDoc2", DISPATCH_METHOD) : NULL;
        if (component) IDispatch_Release(component);
        IUnknown *identity = NULL;
        if (!doc || FAILED(IDispatch_QueryInterface(doc, &IID_IUnknown, (void **)&identity)) || !identity) {
            ++unavailable;
            if (identity) IUnknown_Release(identity);
            if (doc) IDispatch_Release(doc);
            continue;
        }
        unsigned part = 0;
        while (part < unique && parts[part].identity != identity) ++part;
        if (part == unique) {
            LONG type = 0, quality = -1;
            if (!quality_value(doc, L"GetType", &type) || type != 1 ||
                !quality_value(doc, L"GetTessellationQuality", &quality)) {
                if (type == 2) ++subassemblies;
                else ++unavailable;
                IUnknown_Release(identity);
                IDispatch_Release(doc);
                continue;
            }
            parts[unique++] = (struct quality_part){doc, identity, quality, 0};
        } else {
            IUnknown_Release(identity);
            IDispatch_Release(doc);
        }
        ++parts[part].occurrences;
        ++occurrences;
    }
    printf("quality-inventory assembly=%ld unique=%u parts=%u subassemblies=%u unavailable=%u\n",
           (long)original, unique, occurrences, subassemblies, unavailable);
    fflush(stdout);
    if (!unique || unavailable) goto done;
    status = 0;
    if (!apply) goto done;

    /* A completed setter and readback delimit each part before the next setter. */
    status = 4;
    unsigned changed = 0;
    for (unsigned part = 0; part < unique; ++part) {
        struct quality_part *current = &parts[part];
        LONG observed = -1;
        if (current->original != 106) {
            if (!set_quality_value(current->document, 106)) goto done;
            ++changed;
        }
        if (!quality_value(current->document, L"GetTessellationQuality", &observed) || observed != 106) {
            fprintf(stderr, "Part %u rejected maximum quality, read %ld\n", part, (long)observed);
            goto done;
        }
        printf("quality-part %u/%u occurrences=%u before=%ld after=%ld\n",
               part + 1, unique, current->occurrences, (long)current->original, (long)observed);
        fflush(stdout);
    }
    printf("quality-parts-applied %u changed=%u\n", unique, changed);
    fflush(stdout);
    if (original != 106 && !set_quality_value(assembly, 106)) goto done;
    LONG observed = -1;
    if (!quality_value(assembly, L"GetTessellationQuality", &observed) || observed != 106 ||
        !ready(app, fixture))
        goto done;
    VARIANT redraw;
    hr = invoke(assembly, L"GraphicsRedraw2", DISPATCH_METHOD, NULL, 0, &redraw);
    VariantClear(&redraw);
    if (FAILED(hr)) goto done;
    for (unsigned part = 0; part < unique; ++part) {
        if (!quality_value(parts[part].document, L"GetTessellationQuality", &observed) || observed != 106)
            goto done;
    }
    printf("quality-sequence applied=106 unique=%u occurrences=%u\n", unique, occurrences);
    status = 0;

done:
    for (unsigned part = 0; part < unique; ++part) {
        IUnknown_Release(parts[part].identity);
        IDispatch_Release(parts[part].document);
    }
    free(parts);
    VariantClear(&components);
    if (assembly) IDispatch_Release(assembly);
    return status;
}

static int queued_quality_wheel(IDispatch *app, const WCHAR *fixture)
{
    if (!ready(app, fixture)) return 3;
    HWND root = GetAncestor(com_frame_window(app), GA_ROOT);
    RECT rect;
    if (!root || !GetWindowRect(root, &rect)) return 4;
    POINT point = {(rect.left + rect.right) / 2, rect.top + (rect.bottom - rect.top) * 55 / 100};
    HWND viewport = WindowFromPoint(point);
    if (!viewport || GetAncestor(viewport, GA_ROOT) != root) return 4;
    WCHAR kind[96] = L"";
    GetClassNameW(viewport, kind, ARRAYSIZE(kind));
    printf("queued-wheel target=%ls\n", kind);
    LPARAM position = MAKELPARAM(point.x, point.y);
    double before, observed[2];
    if (!camera_scale(app, &before) || before <= 0.0) return 5;
    for (unsigned block = 0; block < 2; ++block) {
        int delta = block ? -WHEEL_DELTA : WHEEL_DELTA;
        for (unsigned step = 0; step < 3; ++step) {
            if (!PostMessageW(viewport, WM_MOUSEWHEEL, MAKEWPARAM(0, (WORD)delta), position)) return 6;
            Sleep(150);
        }
        Sleep(600);
        if (!camera_scale(app, &observed[block])) return 5;
        printf("queued-wheel block=%u scale=%.9g\n", block + 1, observed[block]);
        fflush(stdout);
    }
    double inward = observed[0] - before, outward = observed[1] - observed[0];
    if (fabs(inward) <= before * 1e-6 || inward * outward >= 0.0) return 7;
    printf("queued-wheel 6 %.9g %.9g %.9g\n", before, observed[0], observed[1]);
    return 0;
}
