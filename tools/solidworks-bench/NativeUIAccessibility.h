#pragma once

#include <oleacc.h>
#include <uiautomationclient.h>

struct access_walk { unsigned count; DWORD limit; BOOL truncated; };

static BOOL access_next(struct access_walk *walk, unsigned depth)
{
    if (walk->count >= 512 || depth >= 16 || (LONG)(GetTickCount() - walk->limit) >= 0)
    {
        walk->truncated = TRUE;
        return FALSE;
    }
    if (walk->count++) putchar(',');
    return TRUE;
}

static void accessibility_bounds(RECT bounds)
{
    printf("[%ld,%ld,%ld,%ld]", bounds.left, bounds.top, bounds.right, bounds.bottom);
}

static void write_uia_boolean(HRESULT status, const BOOL *value)
{
    fputs(FAILED(status) ? "null" : *value ? "true" : "false", stdout);
}

static void uia_visit(IUIAutomationTreeWalker *walker, IUIAutomationElement *element,
                      unsigned parent, unsigned depth, struct access_walk *walk)
{
    if (!access_next(walk, depth)) return;
    unsigned node = walk->count;
    BSTR name = NULL, identifier = NULL, class_name = NULL;
    CONTROLTYPEID type = 0;
    BOOL enabled = FALSE, focused = FALSE, offscreen = FALSE;
    RECT bounds = {0};
    IUIAutomationElement_get_CurrentName(element, &name);
    IUIAutomationElement_get_CurrentAutomationId(element, &identifier);
    IUIAutomationElement_get_CurrentClassName(element, &class_name);
    IUIAutomationElement_get_CurrentControlType(element, &type);
    printf("{\"node\":%u,\"parent\":%u,\"type\":%d,\"name\":", node, parent, type);
    live_string(name); fputs(",\"automation_id\":", stdout); live_string(identifier);
    fputs(",\"class\":", stdout); live_string(class_name);
    SysFreeString(name); SysFreeString(identifier); SysFreeString(class_name);
    fputs(",\"enabled\":", stdout);
    write_uia_boolean(IUIAutomationElement_get_CurrentIsEnabled(element, &enabled), &enabled);
    fputs(",\"focused\":", stdout);
    write_uia_boolean(IUIAutomationElement_get_CurrentHasKeyboardFocus(element, &focused), &focused);
    fputs(",\"offscreen\":", stdout);
    write_uia_boolean(IUIAutomationElement_get_CurrentIsOffscreen(element, &offscreen), &offscreen);
    fputs(",\"bounds\":", stdout);
    if (SUCCEEDED(IUIAutomationElement_get_CurrentBoundingRectangle(element, &bounds)))
        accessibility_bounds(bounds);
    else fputs("null", stdout);
    putchar('}');

    IUIAutomationElement *child = NULL;
    IUIAutomationTreeWalker_GetFirstChildElement(walker, element, &child);
    while (child)
    {
        uia_visit(walker, child, node, depth + 1, walk);
        IUIAutomationElement *next = NULL;
        if (!walk->truncated) IUIAutomationTreeWalker_GetNextSiblingElement(walker, child, &next);
        IUIAutomationElement_Release(child);
        child = next;
    }
}

static HRESULT scan_raw_view(HWND frame, struct access_walk *walk)
{
    IUIAutomation *automation = NULL;
    IUIAutomationTreeWalker *walker = NULL;
    IUIAutomationElement *root = NULL;
    HRESULT status = CoCreateInstance(&CLSID_CUIAutomation, NULL, CLSCTX_INPROC_SERVER,
                                      &IID_IUIAutomation, (void **)&automation);
    if (SUCCEEDED(status)) status = IUIAutomation_get_RawViewWalker(automation, &walker);
    if (SUCCEEDED(status)) status = IUIAutomation_ElementFromHandle(automation, frame, &root);
    if (SUCCEEDED(status) && root && walker) uia_visit(walker, root, 0, 0, walk);
    if (root) IUIAutomationElement_Release(root);
    if (walker) IUIAutomationTreeWalker_Release(walker);
    if (automation) IUIAutomation_Release(automation);
    return status;
}

static void msaa_value(VARIANT *value)
{
    if (V_VT(value) == VT_I4) printf("%ld", V_I4(value));
    else if (V_VT(value) == VT_BSTR) live_string(V_BSTR(value));
    else fputs("null", stdout);
    VariantClear(value);
}

static void msaa_visit(IAccessible *object, VARIANT child, unsigned parent, unsigned depth,
                       struct access_walk *walk)
{
    if (!access_next(walk, depth)) return;
    unsigned node = walk->count;
    BSTR name = NULL;
    VARIANT value;
    LONG left = 0, top = 0, width = 0, height = 0;
    IAccessible_get_accName(object, child, &name);
    printf("{\"node\":%u,\"parent\":%u,\"name\":", node, parent);
    live_string(name);
    SysFreeString(name);
    VariantInit(&value);
    IAccessible_get_accRole(object, child, &value);
    fputs(",\"role\":", stdout);
    msaa_value(&value);
    VariantInit(&value);
    IAccessible_get_accState(object, child, &value);
    fputs(",\"state\":", stdout);
    msaa_value(&value);
    fputs(",\"bounds\":", stdout);
    if (SUCCEEDED(IAccessible_accLocation(object, &left, &top, &width, &height, child)))
        accessibility_bounds((RECT){left, top, left + width, top + height});
    else fputs("null", stdout);
    putchar('}');

    LONG total = 0;
    if (V_I4(&child) != CHILDID_SELF || FAILED(IAccessible_get_accChildCount(object, &total))) return;
    for (LONG offset = 0; offset < total && !walk->truncated;)
    {
        VARIANT children[16] = {0};
        LONG count = 0;
        HRESULT status = AccessibleChildren(object, offset, ARRAYSIZE(children), children, &count);
        if (FAILED(status) || count <= 0 || count > (LONG)ARRAYSIZE(children)) break;
        offset += count;
        for (LONG i = 0; i < count; ++i)
        {
            VARIANT *entry = &children[i];
            if (!walk->truncated && V_VT(entry) == VT_I4 && V_I4(entry) > 0)
                msaa_visit(object, *entry, node, depth + 1, walk);
            else if (!walk->truncated && V_VT(entry) == VT_DISPATCH && V_DISPATCH(entry))
            {
                IAccessible *nested = NULL;
                if (SUCCEEDED(IDispatch_QueryInterface(V_DISPATCH(entry), &IID_IAccessible, (void **)&nested)))
                {
                    msaa_visit(nested, integer(CHILDID_SELF), node, depth + 1, walk);
                    IAccessible_Release(nested);
                }
            }
            VariantClear(entry);
        }
    }
}

static int scan_accessibility(IDispatch *app)
{
    HWND frame = com_frame_window(app);
    if (!frame) return live_error("SOLIDWORKS frame unavailable for accessibility scan", E_FAIL);
    struct access_walk raw = {.limit = GetTickCount() + 3500};
    fputs(LIVE_FRAME "{\"ok\":true,\"uia_raw\":{\"nodes\":[", stdout);
    HRESULT status = scan_raw_view(frame, &raw);
    printf("],\"count\":%u,\"truncated\":%s,\"hresult\":\"0x%08lx\"},\"msaa\":{\"nodes\":[",
           raw.count, raw.truncated ? "true" : "false", (unsigned long)status);
    IAccessible *root = NULL;
    struct access_walk msaa = {.limit = GetTickCount() + 3500};
    status = AccessibleObjectFromWindow(frame, OBJID_CLIENT, &IID_IAccessible, (void **)&root);
    if (SUCCEEDED(status) && root)
    {
        msaa_visit(root, integer(CHILDID_SELF), 0, 0, &msaa);
        IAccessible_Release(root);
    }
    printf("],\"count\":%u,\"truncated\":%s,\"hresult\":\"0x%08lx\"}}",
           msaa.count, msaa.truncated ? "true" : "false", (unsigned long)status);
    return 0;
}
