/* Exercise the network configuration WQL query from an x86-64 Wine guest. */
#define COBJMACROS
#include <windows.h>
#include <oleauto.h>
#include <wbemidl.h>
#include <stdio.h>

static HRESULT inspect(IWbemServices *services, const WCHAR *query, BOOL enabled_only,
                       unsigned int *rows, unsigned int *violations)
{
    static const WCHAR valid_mac[] = L"0123456789abcdefABCDEF";
    IEnumWbemClassObject *objects = NULL;
    BSTR language = SysAllocString(L"WQL"), statement = SysAllocString(query);
    HRESULT hr = E_OUTOFMEMORY;
    if (language && statement)
        hr = IWbemServices_ExecQuery(services, language, statement,
                                     WBEM_FLAG_FORWARD_ONLY | WBEM_FLAG_RETURN_IMMEDIATELY,
                                     NULL, &objects);
    SysFreeString(statement);
    SysFreeString(language);
    if (FAILED(hr)) return hr;

    while (TRUE)
    {
        IWbemClassObject *object = NULL;
        ULONG returned = 0;
        VARIANT enabled, mac, description, index;
        BOOL has_mac, flag;
        unsigned int i;

        hr = IEnumWbemClassObject_Next(objects, 3000, 1, &object, &returned);
        if (!returned)
        {
            if (hr == WBEM_S_FALSE) hr = S_OK;
            else if (SUCCEEDED(hr)) hr = E_FAIL;
            break;
        }
        VariantInit(&enabled);
        VariantInit(&mac);
        VariantInit(&description);
        VariantInit(&index);
        hr = IWbemClassObject_Get(object, L"IPEnabled", 0, &enabled, NULL, NULL);
        if (SUCCEEDED(hr)) hr = IWbemClassObject_Get(object, L"MACAddress", 0, &mac, NULL, NULL);
        if (SUCCEEDED(hr)) hr = IWbemClassObject_Get(object, L"Description", 0, &description, NULL, NULL);
        if (SUCCEEDED(hr)) hr = IWbemClassObject_Get(object, L"Index", 0, &index, NULL, NULL);

        if (SUCCEEDED(hr))
        {
            flag = V_VT(&enabled) == VT_BOOL && V_BOOL(&enabled) == VARIANT_TRUE;
            has_mac = V_VT(&mac) == VT_BSTR && SysStringLen(V_BSTR(&mac)) == 17;
            for (i = 0; has_mac && i < 17; ++i)
                has_mac = i % 3 == 2 ? V_BSTR(&mac)[i] == L':' :
                         wcschr(valid_mac, V_BSTR(&mac)[i]) != NULL && V_BSTR(&mac)[i] != 0;
            ++*rows;
            if (V_VT(&enabled) != VT_BOOL || (flag && !has_mac) || (enabled_only && !flag))
                ++*violations;
            printf("row filtered=%u index=%lu enabled=%u mac_type=%u valid_mac=%u description_type=%u\n",
                   enabled_only, (unsigned long)(V_VT(&index) == VT_I4 ? V_I4(&index) : 0),
                   flag, V_VT(&mac), has_mac, V_VT(&description));
        }
        VariantClear(&index);
        VariantClear(&description);
        VariantClear(&mac);
        VariantClear(&enabled);
        IWbemClassObject_Release(object);
        if (FAILED(hr)) break;
    }
    IEnumWbemClassObject_Release(objects);
    return hr;
}

int main(void)
{
    IWbemLocator *locator = NULL;
    IWbemServices *services = NULL;
    unsigned int all = 0, matches = 0, all_invalid = 0, match_invalid = 0;
    BSTR name = NULL;
    HRESULT hr = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    if (FAILED(hr)) return 3;
    hr = CoCreateInstance(&CLSID_WbemLocator, NULL, CLSCTX_INPROC_SERVER,
                          &IID_IWbemLocator, (void **)&locator);
    if (SUCCEEDED(hr))
    {
        name = SysAllocString(L"ROOT\\CIMV2");
        hr = name ? IWbemLocator_ConnectServer(locator, name, NULL, NULL, NULL, 0, NULL, NULL,
                                              &services) : E_OUTOFMEMORY;
    }
    if (SUCCEEDED(hr))
        hr = inspect(services, L"SELECT * FROM Win32_NetworkAdapterConfiguration",
                     FALSE, &all, &all_invalid);
    if (SUCCEEDED(hr))
        hr = inspect(services, L"SELECT * FROM Win32_NetworkAdapterConfiguration WHERE IPEnabled = TRUE",
                     TRUE, &matches, &match_invalid);
    printf("wmi hr=%08lx total=%u enabled=%u invalid_total=%u invalid_enabled=%u\n",
           (unsigned long)hr, all, matches, all_invalid, match_invalid);
    SysFreeString(name);
    if (services) IWbemServices_Release(services);
    if (locator) IWbemLocator_Release(locator);
    CoUninitialize();
    if (FAILED(hr) || !matches || all < matches) return 3;
    return all_invalid || match_invalid ? 2 : 0;
}
