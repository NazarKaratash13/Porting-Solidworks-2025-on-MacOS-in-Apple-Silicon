#pragma once

static double dispatch_ns(LONGLONG ticks)
{
    LARGE_INTEGER frequency;
    QueryPerformanceFrequency(&frequency);
    return (double)ticks * 1.e9 / (double)frequency.QuadPart;
}

static HRESULT profile_cached_visible(IDispatch *app, BOOL *value, BOOL *hit)
{
    /* The live process holds exactly this app IDispatch until the STA exits. */
    static IDispatch *owner;
    static DISPID visible;
    *hit = owner == app;
    if (!*hit)
    {
        WCHAR *name = L"Visible";
        LONGLONG start = dispatch_clock();
        HRESULT status = IDispatch_GetIDsOfNames(app, &IID_NULL, &name, 1, LOCALE_USER_DEFAULT, &visible);
        dispatch_profile->names += dispatch_clock() - start;
        ++dispatch_profile->name_calls;
        if (FAILED(status)) return status;
        owner = app;
    }
    DISPPARAMS params = {0};
    VARIANT result;
    VariantInit(&result);
    LONGLONG start = dispatch_clock();
    HRESULT status = IDispatch_Invoke(app, visible, &IID_NULL, LOCALE_USER_DEFAULT, DISPATCH_PROPERTYGET,
                                      &params, &result, NULL, NULL);
    dispatch_profile->invokes += dispatch_clock() - start;
    ++dispatch_profile->invoke_calls;
    if (SUCCEEDED(status))
    {
        if (V_VT(&result) == VT_BOOL) *value = V_BOOL(&result) != VARIANT_FALSE;
        else status = DISP_E_TYPEMISMATCH;
    }
    VariantClear(&result);
    if (status == DISP_E_MEMBERNOTFOUND || status == DISP_E_UNKNOWNNAME) owner = NULL;
    return status;
}

static HRESULT profile_visibility_reads(IDispatch *app)
{
    IDispatch *doc = get_object(app, L"ActiveDoc", DISPATCH_PROPERTYGET);
    if (!doc) return E_FAIL;
    HRESULT status = S_OK;
    for (unsigned i = 0; i < ARRAYSIZE(visibility_options); ++i)
    {
        const struct visibility_option *option = &visibility_options[i];
        IDispatch *object = visibility_object(option, app, doc);
        BOOL value = FALSE;
        HRESULT read = visibility_read(object, option->property, &value);
        if (FAILED(read)) status = read;
        if (object) IDispatch_Release(object);
    }
    IDispatch_Release(doc);
    return status;
}

static int live_profile(IDispatch *app, const WCHAR *mode, LONGLONG began, LONGLONG queued)
{
    LONGLONG parse_time = dispatch_clock() - began;
    BOOL ping = !wcscmp(mode, L"ping");
    BOOL single = !wcscmp(mode, L"visible");
    BOOL cached = !wcscmp(mode, L"visible-cached");
    BOOL batch = !wcscmp(mode, L"visibility");
    BOOL grouped = !wcscmp(mode, L"visibility-in-progress");
    if (!ping && !single && !cached && !batch && !grouped)
        return live_error("Unknown profile operation", E_INVALIDARG);
    if (grouped && (!lab_armed() || !no_active_command(app)))
        return live_error("CommandInProgress experiment requires an idle disposable lab", E_ACCESSDENIED);

    BOOL previous = FALSE, visible = FALSE, hit = FALSE, restored = TRUE;
    HRESULT status = S_OK;
    LONGLONG setup_time = 0, restore_time = 0;
    if (grouped)
    {
        LONGLONG start = dispatch_clock();
        status = visibility_read(app, L"CommandInProgress", &previous);
        if (FAILED(status)) return live_error("Could not read CommandInProgress", status);
        status = visibility_write(app, L"CommandInProgress", TRUE);
        BOOL during = FALSE;
        if (SUCCEEDED(status)) status = visibility_read(app, L"CommandInProgress", &during);
        if (SUCCEEDED(status) && !during) status = E_FAIL;
        setup_time = dispatch_clock() - start;
    }

    struct dispatch_timings timings = {0};
    LONGLONG start = dispatch_clock();
    dispatch_profile = &timings;
    if (single) status = visibility_read(app, L"Visible", &visible);
    if (cached) status = profile_cached_visible(app, &visible, &hit);
    if ((batch || grouped) && SUCCEEDED(status)) status = profile_visibility_reads(app);
    dispatch_profile = NULL;
    LONGLONG body = dispatch_clock() - start;

    if (grouped)
    {
        start = dispatch_clock();
        HRESULT reset = visibility_write(app, L"CommandInProgress", previous);
        BOOL actual = FALSE;
        HRESULT verify = visibility_read(app, L"CommandInProgress", &actual);
        restored = SUCCEEDED(reset) && SUCCEEDED(verify) && actual == previous;
        restore_time = dispatch_clock() - start;
    }
    BOOL ok = SUCCEEDED(status) && restored;
    printf(LIVE_FRAME "{\"ok\":%s,\"hresult\":\"0x%08lx\",\"parse_ns\":%.0f,"
           "\"sta_queue_ns\":%.0f,\"body_ns\":%.0f,\"get_ids_ns\":%.0f,\"invoke_ns\":%.0f,"
           "\"get_ids_calls\":%u,\"invoke_calls\":%u,\"cache_hit\":%s,\"visible\":%s,"
           "\"setup_ns\":%.0f,\"restore_ns\":%.0f,\"restored\":%s}",
           ok ? "true" : "false", (unsigned long)status, dispatch_ns(parse_time),
           queued ? dispatch_ns(began - queued) : 0, dispatch_ns(body), dispatch_ns(timings.names),
           dispatch_ns(timings.invokes), timings.name_calls, timings.invoke_calls,
           hit ? "true" : "false", visible ? "true" : "false", dispatch_ns(setup_time),
           dispatch_ns(restore_time), restored ? "true" : "false");
    return ok ? 0 : 4;
}
