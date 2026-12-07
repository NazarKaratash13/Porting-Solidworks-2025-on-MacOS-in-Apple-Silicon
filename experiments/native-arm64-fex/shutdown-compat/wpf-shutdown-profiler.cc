#include <windows.h>
#include <bcrypt.h>
#include <cor.h>
#include <corprof.h>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <cwchar>

namespace {
constexpr GUID profilerId{0x86a1ca73,0x3e58,0x4ab7,{0xb7,0x60,0xe6,0xb0,0x79,0x91,0x52,0xc1}};
constexpr IID callback1{0x176fbed1,0xa55c,0x4796,{0x98,0xca,0xa9,0xda,0x0e,0xf8,0x83,0xe7}};
constexpr IID callback2{0x8a8cc829,0xccf2,0x49fe,{0xbb,0xae,0x0f,0x02,0x22,0x28,0x07,0x1a}};
constexpr IID callback3{0x4fd2ed52,0x7731,0x4b8d,{0x94,0x69,0x03,0xd2,0xcc,0x30,0x86,0xc5}};
constexpr IID callback4{0x7b63b2e3,0x107d,0x4d48,{0xb2,0xf6,0xf6,0x1e,0x22,0x94,0x70,0xd2}};
constexpr IID profilerInfo4{0x0d8fdcaa,0x6257,0x47bf,{0xb1,0xbf,0x94,0xda,0xc8,0x84,0x66,0xee}};
constexpr IID metadataImport{0x7dac8207,0xd3ae,0x4c75,{0x9b,0x67,0x92,0x80,0x1a,0x49,0x7d,0x44}};
constexpr unsigned targetILSize = 119;
constexpr BYTE targetDigest[] = {0xe6, 0xb6, 0xab, 0x31, 0xc5, 0x88, 0x76, 0x38, 0x61, 0xb7, 0xf7, 0x5b, 0x22, 0x41, 0x6f, 0xae, 0xe0, 0x49, 0xa, 0xdb, 0xe5, 0xef, 0xef, 0x67, 0xc3, 0xba, 0xa2, 0x4f, 0x6c, 0xd1, 0xcb, 0x4f};

bool matchesTargetBody(const BYTE* body) {
    // Fingerprint only. Instructions are sourced from the locally loaded runtime.
    BCRYPT_ALG_HANDLE algorithm = nullptr;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0)
        return false;
    BYTE actual[sizeof(targetDigest)]{};
    const auto status = BCryptHash(algorithm, nullptr, 0, const_cast<BYTE*>(body),
                                   targetILSize, actual, sizeof(actual));
    BCryptCloseAlgorithmProvider(algorithm, 0);
    return status >= 0 && !memcmp(actual, targetDigest, sizeof(actual));
}

void log(const char* line, HRESULT hr = S_OK) {
    fprintf(stderr, "cad-wpf-shutdown: %s hr=%08lx\n", line, static_cast<unsigned long>(hr));
    fflush(stderr);
}

unsigned load16(const BYTE* b) { return b[0] | unsigned(b[1]) << 8; }
unsigned load32(const BYTE* b) { return load16(b) | load16(b+2) << 16; }
void set16(BYTE* b, unsigned v) { b[0] = static_cast<BYTE>(v); b[1] = static_cast<BYTE>(v >> 8); }
void set32(BYTE* b, unsigned v) { set16(b, v); set16(b+2, v >> 16); }

bool movePostMessage(const BYTE* source, ULONG size, BYTE* output) {
    // Exact 4.8.4110.0 WindowsBase method body. Keep all other IL, locals,
    // handler types, and the original branch for errors other than 1400.
    if (size < 12 || size > 256 || load32(source+4) != targetILSize || (source[0] & 15) != 11) return false;
    const unsigned header = (load16(source) >> 12) * 4;
    const unsigned eh = (header + targetILSize + 3) & ~3u;
    if (header != 12 || eh+4 > size || !matchesTargetBody(source+header)) return false;
    const bool fat = source[eh] == 0x41;
    if (!fat && source[eh] != 1) return false;
    const BYTE* clause = source+eh+4;
    if (fat) {
        if (eh+28 != size || (load32(source+eh) >> 8) != 28 || load32(clause) ||
            load32(clause+4)!=45 || load32(clause+8)!=18 || load32(clause+12)!=63 || load32(clause+16)!=18) return false;
    } else {
        if (eh+16 != size || source[eh+1] != 16 || load16(clause) ||
            load16(clause+2)!=45 || clause[4]!=18 || load16(clause+5)!=63 || clause[7]!=18) return false;
    }
    memcpy(output,source,size);
    BYTE* il=output+header;
    // Reorder the original PostMessage block into the existing try.
    memcpy(il+61,source+header+81,37);
    il[98]=0xde;  // leave.s final ret. The PostMessage block's skip branch reaches this leave.
    il[99]=18;
    memcpy(il+100,source+header+63,18);
    BYTE* handler=output+eh+4;
    if (fat) { set32(handler+8,55); set32(handler+12,100); }
    else { handler[4]=55; set16(handler+5,100); }
    return true;
}

class Profiler final : public ICorProfilerCallback4 {
    std::atomic<ULONG> references{1};
    ICorProfilerInfo4* info = nullptr;
    std::atomic<ModuleID> selected{0};
    mdMethodDef method = mdMethodDefNil;
    HANDLE worker = nullptr;
    std::atomic<bool> complete{false};

    static DWORD WINAPI queue(void* self) {
        auto& p=*static_cast<Profiler*>(self);
        ModuleID module=p.selected.load();
        HRESULT hr=p.info->InitializeCurrentThread();
        if (SUCCEEDED(hr)) hr=p.info->RequestReJIT(1,&module,&p.method);
        log("requested WindowsBase ReJIT",hr);
        p.Release();
        return 0;
    }
public:
    ~Profiler() { if (worker) CloseHandle(worker); if (info) info->Release(); }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id, void** out) override {
        *out=nullptr;
        if (id!=IID_IUnknown && id!=callback1 && id!=callback2 && id!=callback3 && id!=callback4) return E_NOINTERFACE;
        *out=static_cast<ICorProfilerCallback4*>(this); AddRef(); return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++references; }
    ULONG STDMETHODCALLTYPE Release() override { ULONG n=--references; if (!n) delete this; return n; }
    HRESULT STDMETHODCALLTYPE Initialize(IUnknown* runtime) override {
        HRESULT hr=runtime->QueryInterface(profilerInfo4,reinterpret_cast<void**>(&info));
        if (SUCCEEDED(hr)) hr=info->SetEventMask(COR_PRF_MONITOR_MODULE_LOADS | COR_PRF_ENABLE_REJIT | COR_PRF_MONITOR_JIT_COMPILATION);
        log("initialize",hr);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE Shutdown() override {
        log(complete.load()?"shutdown after method compiled":"shutdown without confirmed ReJIT");
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE ModuleLoadFinished(ModuleID module,HRESULT status) override {
        if (FAILED(status) || selected.load()) return S_OK;
        WCHAR path[2048]={}; ULONG length=0;
        if (FAILED(info->GetModuleInfo(module,nullptr,ARRAYSIZE(path),&length,path,nullptr)) || length>=ARRAYSIZE(path)) return S_OK;
        const WCHAR* name=wcsrchr(path,L'\\');
        if (!name || (lstrcmpiW(name+1,L"WindowsBase.dll") && lstrcmpiW(name+1,L"WindowsBase.ni.dll"))) return S_OK;
        IUnknown* raw=nullptr;
        HRESULT hr=info->GetModuleMetaData(module,ofRead,metadataImport,&raw);
        if (FAILED(hr) || !raw) { log("metadata unavailable",hr); return S_OK; }
        auto* metadata=static_cast<IMetaDataImport*>(raw);
        mdTypeDef type=mdTypeDefNil;
        mdMethodDef target=mdMethodDefNil;
        hr=metadata->FindTypeDefByName(L"MS.Win32.ManagedWndProcTracker",mdTokenNil,&type);
        if (SUCCEEDED(hr)) hr=metadata->FindMethod(type,L"HookUpDefWindowProc",nullptr,0,&target);
        metadata->Release();
        if (FAILED(hr) || target==mdMethodDefNil) { log("method unavailable",hr); return S_OK; }
        LPCBYTE body=nullptr; ULONG size=0; BYTE check[256];
        hr=info->GetILFunctionBody(module,target,&body,&size);
        if (FAILED(hr) || !movePostMessage(body,size,check)) { log("WindowsBase IL fingerprint differs",hr); return S_OK; }
        ModuleID none=0;
        if (!selected.compare_exchange_strong(none,module)) return S_OK;
        method=target;
        AddRef();
        worker=CreateThread(nullptr,0,queue,this,0,nullptr);
        if (!worker) { Release(); log("could not start request thread",HRESULT_FROM_WIN32(GetLastError())); }
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetReJITParameters(ModuleID module,mdMethodDef target,ICorProfilerFunctionControl* control) override {
        if (module!=selected.load() || target!=method) return S_OK;
        LPCBYTE body=nullptr; ULONG size=0; BYTE patched[256];
        HRESULT hr=info->GetILFunctionBody(module,target,&body,&size);
        if (SUCCEEDED(hr) && movePostMessage(body,size,patched)) hr=control->SetILFunctionBody(size,patched);
        else if (SUCCEEDED(hr)) hr=E_INVALIDARG;
        log("supplied narrowed handler for PostMessage",hr);
        return hr;
    }
    HRESULT STDMETHODCALLTYPE ReJITError(ModuleID,mdMethodDef,FunctionID,HRESULT hr) override {
        log("ReJIT error",hr); return S_OK;
    }
    HRESULT STDMETHODCALLTYPE ReJITCompilationFinished(FunctionID,ReJITID,HRESULT hr,BOOL) override {
        complete=SUCCEEDED(hr); log("ReJIT compilation finished",hr); return S_OK;
    }
#include "callback-stubs.inc"
};

class Factory final : public IClassFactory {
    std::atomic<ULONG> references{1};
public:
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id, void** out) override {
        *out=nullptr;
        if (id!=IID_IUnknown && id!=IID_IClassFactory) return E_NOINTERFACE;
        *out=static_cast<IClassFactory*>(this); AddRef(); return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++references; }
    ULONG STDMETHODCALLTYPE Release() override { ULONG n=--references; if (!n) delete this; return n; }
    HRESULT STDMETHODCALLTYPE CreateInstance(IUnknown* outer,REFIID id,void** out) override {
        if (outer) return CLASS_E_NOAGGREGATION;
        auto* profiler=new Profiler;
        const HRESULT hr=profiler->QueryInterface(id,out);
        profiler->Release();
        return hr;
    }
    HRESULT STDMETHODCALLTYPE LockServer(BOOL) override { return S_OK; }
};
} // namespace

extern "C" __declspec(dllexport) HRESULT WINAPI DllGetClassObject(REFCLSID id,REFIID iid,void** out) {
    *out=nullptr;
    if (id!=profilerId) return CLASS_E_CLASSNOTAVAILABLE;
    WCHAR image[2048]={};
    if (!GetModuleFileNameW(nullptr,image,ARRAYSIZE(image))) return CLASS_E_CLASSNOTAVAILABLE;
    const WCHAR* name=wcsrchr(image,L'\\');
    if (!name || (lstrcmpiW(name+1,L"SLDWORKS.exe") && lstrcmpiW(name+1,L"WpfShutdownControl.exe")))
        return CLASS_E_CLASSNOTAVAILABLE;
    auto* factory=new Factory;
    const HRESULT hr=factory->QueryInterface(iid,out);
    factory->Release();
    return hr;
}
extern "C" __declspec(dllexport) HRESULT WINAPI DllCanUnloadNow() { return S_FALSE; }
