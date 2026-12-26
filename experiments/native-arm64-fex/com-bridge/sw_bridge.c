/*
 * SwBridge: JSON-lines bridge between the SOLIDWORKS MCP server on the macOS host
 * and the SOLIDWORKS COM API inside the Wine prefix.
 *
 * Protocol (UTF-8, one JSON object per line):
 *   request   {"id": 7, "op": "invoke", ...}
 *   response  {"id": 7, "ok": true, "result": ...}
 *             {"id": 7, "ok": false, "error": {"code": "...", "message": "...", "hresult": "0x..."}}
 *   event     {"event": "ready" | "solidworks_exited", ...}
 *
 * COM requests run in arrival order on the main thread (multithreaded apartment,
 * so no message pump is required and the bridge never blocks SOLIDWORKS broadcasts).
 * Window inspection requests are answered by the reader thread, so a modal
 * SOLIDWORKS dialog that blocks a COM call can still be inspected and dismissed.
 *
 * Object references are exchanged as integer handles: {"$h": 12, "type": "IFeature"}.
 * Handle 1 is ISldWorks after "connect".
 */
#define _WIN32_WINNT 0x0A00
#define __USE_MINGW_ANSI_STDIO 1
#define COBJMACROS
#include <windows.h>
#include <ole2.h>
#include <oleauto.h>
#include <tlhelp32.h>
#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define BRIDGE_VERSION "1.0.0"
#if defined(__aarch64__)
#define BRIDGE_ARCH "arm64"
#elif defined(__x86_64__)
#define BRIDGE_ARCH "x86_64"
#else
#define BRIDGE_ARCH "unknown"
#endif

#define JSON_MAX_DEPTH 64
#define MAX_HANDLES 4000000u
#define APP_HANDLE 1
#define LEAVE_MS 2000 /* for a call still running when the host closes its end */

/* ------------------------------------------------------------------------ */
/* Memory and string buffers                                                */
/* ------------------------------------------------------------------------ */

static void fatal_oom(void)
{
    static const char message[] = "{\"event\":\"fatal\",\"message\":\"out of memory\"}\n";
    DWORD written;
    WriteFile(GetStdHandle(STD_OUTPUT_HANDLE), message, sizeof(message) - 1, &written, NULL);
    ExitProcess(70);
}

static void *xmalloc(size_t size)
{
    void *p = malloc(size ? size : 1);
    if (!p) fatal_oom();
    return p;
}

static void *xcalloc(size_t count, size_t size)
{
    void *p = calloc(count ? count : 1, size ? size : 1);
    if (!p) fatal_oom();
    return p;
}

static void *xrealloc(void *old, size_t size)
{
    void *p = realloc(old, size ? size : 1);
    if (!p) fatal_oom();
    return p;
}

static WCHAR *xwcsdup(const WCHAR *s)
{
    size_t n = wcslen(s);
    WCHAR *copy = xmalloc((n + 1) * sizeof(WCHAR));
    memcpy(copy, s, (n + 1) * sizeof(WCHAR));
    return copy;
}

typedef struct {
    char *data;
    size_t len, cap;
} StrBuf;

static void sb_reserve(StrBuf *b, size_t extra)
{
    if (b->data && b->len + extra + 1 <= b->cap) return;
    size_t cap = b->cap ? b->cap : 64;
    while (cap < b->len + extra + 1) cap *= 2;
    b->data = xrealloc(b->data, cap);
    b->cap = cap;
    b->data[b->len] = 0;
}

static void sb_add(StrBuf *b, const char *s, size_t n)
{
    sb_reserve(b, n);
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = 0;
}

static void sb_cstr(StrBuf *b, const char *s) { sb_add(b, s, strlen(s)); }
static void sb_char(StrBuf *b, char c) { sb_add(b, &c, 1); }

static void sb_vfmt(StrBuf *b, const char *fmt, va_list ap)
{
    va_list copy;
    va_copy(copy, ap);
    int n = vsnprintf(NULL, 0, fmt, copy);
    va_end(copy);
    if (n <= 0) return;
    sb_reserve(b, (size_t)n);
    vsnprintf(b->data + b->len, (size_t)n + 1, fmt, ap);
    b->len += (size_t)n;
}

static void sb_fmt(StrBuf *b, const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    sb_vfmt(b, fmt, ap);
    va_end(ap);
}

static void sb_free(StrBuf *b)
{
    free(b->data);
    b->data = NULL;
    b->len = b->cap = 0;
}

static void sb_json_utf8(StrBuf *b, const char *s, size_t n)
{
    sb_reserve(b, n + 2);
    sb_char(b, '"');
    for (size_t i = 0; i < n; ++i) {
        unsigned char c = (unsigned char)s[i];
        switch (c) {
        case '"': sb_add(b, "\\\"", 2); break;
        case '\\': sb_add(b, "\\\\", 2); break;
        case '\n': sb_add(b, "\\n", 2); break;
        case '\r': sb_add(b, "\\r", 2); break;
        case '\t': sb_add(b, "\\t", 2); break;
        case '\b': sb_add(b, "\\b", 2); break;
        case '\f': sb_add(b, "\\f", 2); break;
        default:
            if (c < 0x20) sb_fmt(b, "\\u%04x", c);
            else sb_char(b, (char)c);
        }
    }
    sb_char(b, '"');
}

static void sb_json_wide(StrBuf *b, const WCHAR *w, int n)
{
    if (!w) {
        sb_cstr(b, "\"\"");
        return;
    }
    if (n < 0) n = (int)wcslen(w);
    if (!n) {
        sb_cstr(b, "\"\"");
        return;
    }
    int size = WideCharToMultiByte(CP_UTF8, 0, w, n, NULL, 0, NULL, NULL);
    if (size <= 0) {
        sb_cstr(b, "\"\"");
        return;
    }
    char *utf8 = xmalloc((size_t)size + 1);
    WideCharToMultiByte(CP_UTF8, 0, w, n, utf8, size, NULL, NULL);
    sb_json_utf8(b, utf8, (size_t)size);
    free(utf8);
}

static void sb_json_bstr(StrBuf *b, BSTR s) { sb_json_wide(b, s, s ? (int)SysStringLen(s) : 0); }

static void sb_double(StrBuf *b, double value)
{
    if (!isfinite(value)) {
        sb_cstr(b, "null");
        return;
    }
    char text[64];
    snprintf(text, sizeof(text), "%.15g", value);
    if (strtod(text, NULL) != value) snprintf(text, sizeof(text), "%.17g", value);
    sb_cstr(b, text);
}

static WCHAR *utf8_to_wide(const char *s, size_t n)
{
    int size = n ? MultiByteToWideChar(CP_UTF8, 0, s, (int)n, NULL, 0) : 0;
    WCHAR *w = xmalloc(((size_t)(size > 0 ? size : 0) + 1) * sizeof(WCHAR));
    if (size > 0) MultiByteToWideChar(CP_UTF8, 0, s, (int)n, w, size);
    w[size > 0 ? size : 0] = 0;
    return w;
}

static BSTR utf8_to_bstr(const char *s, size_t n)
{
    int size = n ? MultiByteToWideChar(CP_UTF8, 0, s, (int)n, NULL, 0) : 0;
    BSTR result = SysAllocStringLen(NULL, (UINT)(size > 0 ? size : 0));
    if (!result) fatal_oom();
    if (size > 0) MultiByteToWideChar(CP_UTF8, 0, s, (int)n, result, size);
    return result;
}

static void sb_guid(StrBuf *b, const GUID *guid)
{
    WCHAR text[64];
    if (StringFromGUID2(guid, text, ARRAYSIZE(text))) sb_json_wide(b, text, -1);
    else sb_cstr(b, "null");
}

static void base64(StrBuf *b, const unsigned char *data, size_t n)
{
    static const char table[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    sb_reserve(b, (n + 2) / 3 * 4 + 2);
    sb_char(b, '"');
    for (size_t i = 0; i < n; i += 3) {
        unsigned v = (unsigned)data[i] << 16;
        if (i + 1 < n) v |= (unsigned)data[i + 1] << 8;
        if (i + 2 < n) v |= data[i + 2];
        char out[4] = {table[(v >> 18) & 63], table[(v >> 12) & 63],
                       i + 1 < n ? table[(v >> 6) & 63] : '=', i + 2 < n ? table[v & 63] : '='};
        sb_add(b, out, 4);
    }
    sb_char(b, '"');
}

/* ------------------------------------------------------------------------ */
/* JSON parser                                                              */
/* ------------------------------------------------------------------------ */

typedef enum { J_NULL, J_BOOL, J_NUMBER, J_STRING, J_ARRAY, J_OBJECT } JKind;

typedef struct JValue {
    JKind kind;
    int boolean;
    double number;
    int integral;
    long long integer;
    char *str;
    size_t len;
    struct JValue **items;
    char **keys;
    size_t count;
} JValue;

typedef struct {
    const char *p, *end;
    int depth;
    const char *error;
} JParser;

static void jfree(JValue *v)
{
    if (!v) return;
    free(v->str);
    for (size_t i = 0; i < v->count; ++i) {
        jfree(v->items[i]);
        if (v->keys) free(v->keys[i]);
    }
    free(v->items);
    free(v->keys);
    free(v);
}

static JValue *jnew(JKind kind)
{
    JValue *v = xcalloc(1, sizeof(*v));
    v->kind = kind;
    return v;
}

static void jskip(JParser *ps)
{
    while (ps->p < ps->end && (*ps->p == ' ' || *ps->p == '\t' || *ps->p == '\n' || *ps->p == '\r')) ++ps->p;
}

static int hex_digit(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static void utf8_put(StrBuf *b, unsigned cp)
{
    char out[4];
    if (cp < 0x80) {
        out[0] = (char)cp;
        sb_add(b, out, 1);
    } else if (cp < 0x800) {
        out[0] = (char)(0xC0 | (cp >> 6));
        out[1] = (char)(0x80 | (cp & 0x3F));
        sb_add(b, out, 2);
    } else if (cp < 0x10000) {
        out[0] = (char)(0xE0 | (cp >> 12));
        out[1] = (char)(0x80 | ((cp >> 6) & 0x3F));
        out[2] = (char)(0x80 | (cp & 0x3F));
        sb_add(b, out, 3);
    } else {
        out[0] = (char)(0xF0 | (cp >> 18));
        out[1] = (char)(0x80 | ((cp >> 12) & 0x3F));
        out[2] = (char)(0x80 | ((cp >> 6) & 0x3F));
        out[3] = (char)(0x80 | (cp & 0x3F));
        sb_add(b, out, 4);
    }
}

static int parse_hex4(JParser *ps, unsigned *out)
{
    if (ps->end - ps->p < 4) return 0;
    unsigned v = 0;
    for (int i = 0; i < 4; ++i) {
        int d = hex_digit(ps->p[i]);
        if (d < 0) return 0;
        v = v * 16 + (unsigned)d;
    }
    ps->p += 4;
    *out = v;
    return 1;
}

static char *jparse_string(JParser *ps, size_t *length)
{
    StrBuf b = {0};
    sb_reserve(&b, 0);
    ++ps->p; /* opening quote */
    while (ps->p < ps->end) {
        unsigned char c = (unsigned char)*ps->p++;
        if (c == '"') {
            *length = b.len;
            return b.data;
        }
        if (c == '\\') {
            if (ps->p >= ps->end) break;
            char e = *ps->p++;
            switch (e) {
            case '"': sb_char(&b, '"'); break;
            case '\\': sb_char(&b, '\\'); break;
            case '/': sb_char(&b, '/'); break;
            case 'b': sb_char(&b, '\b'); break;
            case 'f': sb_char(&b, '\f'); break;
            case 'n': sb_char(&b, '\n'); break;
            case 'r': sb_char(&b, '\r'); break;
            case 't': sb_char(&b, '\t'); break;
            case 'u': {
                unsigned cp;
                if (!parse_hex4(ps, &cp)) {
                    ps->error = "invalid \\u escape";
                    sb_free(&b);
                    return NULL;
                }
                if (cp >= 0xD800 && cp <= 0xDBFF) {
                    unsigned low;
                    if (ps->end - ps->p >= 6 && ps->p[0] == '\\' && ps->p[1] == 'u') {
                        ps->p += 2;
                        if (parse_hex4(ps, &low) && low >= 0xDC00 && low <= 0xDFFF)
                            cp = 0x10000 + ((cp - 0xD800) << 10) + (low - 0xDC00);
                        else
                            cp = 0xFFFD;
                    } else {
                        cp = 0xFFFD;
                    }
                } else if (cp >= 0xDC00 && cp <= 0xDFFF) {
                    cp = 0xFFFD;
                }
                utf8_put(&b, cp);
                break;
            }
            default:
                ps->error = "invalid escape";
                sb_free(&b);
                return NULL;
            }
        } else if (c < 0x20) {
            ps->error = "control character in string";
            sb_free(&b);
            return NULL;
        } else {
            sb_char(&b, (char)c);
        }
    }
    ps->error = "unterminated string";
    sb_free(&b);
    return NULL;
}

static JValue *jparse_value(JParser *ps);

static JValue *jparse_number(JParser *ps)
{
    const char *start = ps->p;
    int integral = 1;
    if (ps->p < ps->end && *ps->p == '-') ++ps->p;
    while (ps->p < ps->end && *ps->p >= '0' && *ps->p <= '9') ++ps->p;
    if (ps->p < ps->end && *ps->p == '.') {
        integral = 0;
        ++ps->p;
        while (ps->p < ps->end && *ps->p >= '0' && *ps->p <= '9') ++ps->p;
    }
    if (ps->p < ps->end && (*ps->p == 'e' || *ps->p == 'E')) {
        integral = 0;
        ++ps->p;
        if (ps->p < ps->end && (*ps->p == '+' || *ps->p == '-')) ++ps->p;
        while (ps->p < ps->end && *ps->p >= '0' && *ps->p <= '9') ++ps->p;
    }
    size_t n = (size_t)(ps->p - start);
    char text[96];
    if (!n || n >= sizeof(text) || (n == 1 && *start == '-')) {
        ps->error = "invalid number";
        return NULL;
    }
    memcpy(text, start, n);
    text[n] = 0;
    JValue *v = jnew(J_NUMBER);
    v->number = strtod(text, NULL);
    v->integral = integral;
    if (integral) {
        errno = 0;
        v->integer = strtoll(text, NULL, 10);
        if (errno == ERANGE) v->integral = 0;
    }
    return v;
}

static int jappend(JValue *container, JValue *item, char *key, size_t *cap)
{
    if (container->count == *cap) {
        *cap = *cap ? *cap * 2 : 8;
        container->items = xrealloc(container->items, *cap * sizeof(JValue *));
        if (container->kind == J_OBJECT) container->keys = xrealloc(container->keys, *cap * sizeof(char *));
    }
    container->items[container->count] = item;
    if (container->kind == J_OBJECT) container->keys[container->count] = key;
    ++container->count;
    return 1;
}

static JValue *jparse_value(JParser *ps)
{
    jskip(ps);
    if (ps->p >= ps->end) {
        ps->error = "unexpected end of input";
        return NULL;
    }
    if (++ps->depth > JSON_MAX_DEPTH) {
        ps->error = "nesting too deep";
        return NULL;
    }
    JValue *v = NULL;
    char c = *ps->p;
    if (c == '{') {
        size_t cap = 0;
        v = jnew(J_OBJECT);
        ++ps->p;
        jskip(ps);
        if (ps->p < ps->end && *ps->p == '}') {
            ++ps->p;
        } else {
            for (;;) {
                jskip(ps);
                if (ps->p >= ps->end || *ps->p != '"') {
                    ps->error = "expected object key";
                    goto fail;
                }
                size_t keylen;
                char *key = jparse_string(ps, &keylen);
                if (!key) goto fail;
                jskip(ps);
                if (ps->p >= ps->end || *ps->p != ':') {
                    free(key);
                    ps->error = "expected ':'";
                    goto fail;
                }
                ++ps->p;
                JValue *item = jparse_value(ps);
                if (!item) {
                    free(key);
                    goto fail;
                }
                jappend(v, item, key, &cap);
                jskip(ps);
                if (ps->p < ps->end && *ps->p == ',') {
                    ++ps->p;
                    continue;
                }
                if (ps->p < ps->end && *ps->p == '}') {
                    ++ps->p;
                    break;
                }
                ps->error = "expected ',' or '}'";
                goto fail;
            }
        }
    } else if (c == '[') {
        size_t cap = 0;
        v = jnew(J_ARRAY);
        ++ps->p;
        jskip(ps);
        if (ps->p < ps->end && *ps->p == ']') {
            ++ps->p;
        } else {
            for (;;) {
                JValue *item = jparse_value(ps);
                if (!item) goto fail;
                jappend(v, item, NULL, &cap);
                jskip(ps);
                if (ps->p < ps->end && *ps->p == ',') {
                    ++ps->p;
                    continue;
                }
                if (ps->p < ps->end && *ps->p == ']') {
                    ++ps->p;
                    break;
                }
                ps->error = "expected ',' or ']'";
                goto fail;
            }
        }
    } else if (c == '"') {
        v = jnew(J_STRING);
        v->str = jparse_string(ps, &v->len);
        if (!v->str) goto fail;
    } else if (ps->end - ps->p >= 4 && !memcmp(ps->p, "true", 4)) {
        v = jnew(J_BOOL);
        v->boolean = 1;
        ps->p += 4;
    } else if (ps->end - ps->p >= 5 && !memcmp(ps->p, "false", 5)) {
        v = jnew(J_BOOL);
        ps->p += 5;
    } else if (ps->end - ps->p >= 4 && !memcmp(ps->p, "null", 4)) {
        v = jnew(J_NULL);
        ps->p += 4;
    } else if (c == '-' || (c >= '0' && c <= '9')) {
        v = jparse_number(ps);
        if (!v) return NULL;
    } else {
        ps->error = "unexpected character";
        return NULL;
    }
    --ps->depth;
    return v;
fail:
    jfree(v);
    return NULL;
}

static JValue *jget(const JValue *obj, const char *key)
{
    if (!obj || obj->kind != J_OBJECT) return NULL;
    for (size_t i = 0; i < obj->count; ++i)
        if (!strcmp(obj->keys[i], key)) return obj->items[i];
    return NULL;
}

static const char *jget_str(const JValue *obj, const char *key)
{
    JValue *v = jget(obj, key);
    return v && v->kind == J_STRING ? v->str : NULL;
}

static int jget_int(const JValue *obj, const char *key, long long *out)
{
    JValue *v = jget(obj, key);
    if (!v || v->kind != J_NUMBER) return 0;
    *out = v->integral ? v->integer : (long long)v->number;
    return 1;
}

static int jget_bool(const JValue *obj, const char *key, int fallback)
{
    JValue *v = jget(obj, key);
    if (!v) return fallback;
    if (v->kind == J_BOOL) return v->boolean;
    if (v->kind == J_NUMBER) return v->number != 0;
    return fallback;
}

static int jis_true(const JValue *obj, const char *key)
{
    JValue *v = jget(obj, key);
    return v && v->kind == J_BOOL && v->boolean;
}

/* ------------------------------------------------------------------------ */
/* Output, responses and errors                                             */
/* ------------------------------------------------------------------------ */

static HANDLE g_out;
static CRITICAL_SECTION g_out_lock;

static void emit(StrBuf *b)
{
    sb_char(b, '\n');
    EnterCriticalSection(&g_out_lock);
    const char *p = b->data;
    size_t left = b->len;
    while (left) {
        DWORD chunk = left > (1u << 20) ? (1u << 20) : (DWORD)left, written = 0;
        if (!WriteFile(g_out, p, chunk, &written, NULL) || !written) {
            LeaveCriticalSection(&g_out_lock);
            ExitProcess(3); /* the host closed the pipe */
        }
        p += written;
        left -= written;
    }
    LeaveCriticalSection(&g_out_lock);
}

static void put_id(StrBuf *b, const JValue *id)
{
    if (id && id->kind == J_NUMBER && id->integral) sb_fmt(b, "%lld", id->integer);
    else if (id && id->kind == J_STRING) sb_json_utf8(b, id->str, id->len);
    else sb_cstr(b, "null");
}

static void ok_begin(StrBuf *b, const JValue *id)
{
    sb_cstr(b, "{\"id\":");
    put_id(b, id);
    sb_cstr(b, ",\"ok\":true,\"result\":");
}

static void ok_end(StrBuf *b)
{
    sb_char(b, '}');
    emit(b);
    sb_free(b);
}

static const char *hresult_name(HRESULT hr)
{
    switch ((unsigned long)hr) {
    case 0x80004001: return "E_NOTIMPL";
    case 0x80004002: return "E_NOINTERFACE";
    case 0x80004003: return "E_POINTER";
    case 0x80004004: return "E_ABORT";
    case 0x80004005: return "E_FAIL";
    case 0x8000FFFF: return "E_UNEXPECTED";
    case 0x80070005: return "E_ACCESSDENIED";
    case 0x80070006: return "E_HANDLE";
    case 0x8007000E: return "E_OUTOFMEMORY";
    case 0x80070057: return "E_INVALIDARG";
    case 0x80020003: return "DISP_E_MEMBERNOTFOUND";
    case 0x80020004: return "DISP_E_PARAMNOTFOUND";
    case 0x80020005: return "DISP_E_TYPEMISMATCH";
    case 0x80020006: return "DISP_E_UNKNOWNNAME";
    case 0x80020007: return "DISP_E_NONAMEDARGS";
    case 0x80020008: return "DISP_E_BADVARTYPE";
    case 0x80020009: return "DISP_E_EXCEPTION";
    case 0x8002000A: return "DISP_E_OVERFLOW";
    case 0x8002000B: return "DISP_E_BADINDEX";
    case 0x8002000E: return "DISP_E_BADPARAMCOUNT";
    case 0x8002000F: return "DISP_E_PARAMNOTOPTIONAL";
    case 0x80010001: return "RPC_E_CALL_REJECTED";
    case 0x80010105: return "RPC_E_SERVERFAULT";
    case 0x80010108: return "RPC_E_DISCONNECTED";
    case 0x8001010A: return "RPC_E_SERVERCALL_RETRYLATER";
    case 0x8001010D: return "RPC_E_CANTCALLOUT_ININPUTSYNCCALL";
    case 0x8001011D: return "RPC_E_UNEXPECTED";
    case 0x800706BA: return "RPC_S_SERVER_UNAVAILABLE";
    case 0x800706BE: return "RPC_S_CALL_FAILED";
    case 0x800706BF: return "RPC_S_CALL_FAILED_DNE";
    case 0x800401E3: return "MK_E_UNAVAILABLE";
    case 0x800401F3: return "CO_E_CLASSSTRING";
    case 0x80080005: return "CO_E_SERVER_EXEC_FAILURE";
    case 0x80029C4A: return "TYPE_E_CANTLOADLIBRARY";
    case 0x8002802B: return "TYPE_E_ELEMENTNOTFOUND";
    default: return NULL;
    }
}

static void error_begin(StrBuf *b, const JValue *id, const char *code, HRESULT hr, const char *message)
{
    sb_cstr(b, "{\"id\":");
    put_id(b, id);
    sb_cstr(b, ",\"ok\":false,\"error\":{\"code\":");
    sb_json_utf8(b, code, strlen(code));
    sb_cstr(b, ",\"message\":");
    sb_json_utf8(b, message, strlen(message));
    if (hr) {
        sb_fmt(b, ",\"hresult\":\"0x%08lX\"", (unsigned long)hr);
        const char *name = hresult_name(hr);
        if (name) {
            sb_cstr(b, ",\"hresult_name\":");
            sb_json_utf8(b, name, strlen(name));
        }
    }
}

static void error_end(StrBuf *b)
{
    sb_cstr(b, "}}");
    emit(b);
    sb_free(b);
}

static void send_error(const JValue *id, const char *code, HRESULT hr, const char *fmt, ...)
{
    StrBuf message = {0}, b = {0};
    va_list ap;
    va_start(ap, fmt);
    sb_vfmt(&message, fmt, ap);
    va_end(ap);
    error_begin(&b, id, code, hr, message.data ? message.data : "");
    error_end(&b);
    sb_free(&message);
}

/* ------------------------------------------------------------------------ */
/* Global COM state, type information and handles                           */
/* ------------------------------------------------------------------------ */

static IDispatch *g_app;
static CRITICAL_SECTION g_leave_lock;
static HANDLE g_main_done; /* set once the main thread makes no more calls for the host */
static volatile LONG g_connected;
static volatile DWORD g_sw_pid;
static volatile ULONG_PTR g_sw_frame;
static WCHAR g_sw_dir[MAX_PATH * 2];
static HANDLE g_watch_thread;

#define MAX_TYPELIBS 16
static ITypeLib *g_typelibs[MAX_TYPELIBS];
static WCHAR *g_typelib_paths[MAX_TYPELIBS];
static int g_typelib_count;

enum { K_FUNC, K_GET, K_PUT, K_PUTREF, K_COUNT };
static const char *const k_kind_names[K_COUNT] = {"method", "get", "put", "putref"};

typedef struct TypeEntry TypeEntry;

typedef struct {
    WCHAR *name;
    MEMBERID memid;
    FUNCDESC *fd[K_COUNT];
    VARDESC *vd;
} Member;

struct TypeEntry {
    GUID guid;
    WCHAR *name;
    ITypeInfo *info;
    int local;
    TYPEKIND kind;
    Member *members;
    size_t member_count;
    int members_loaded;
    TypeEntry *next;
};

static TypeEntry *g_types;

#define MAX_HANDLE_IFACES 8

typedef struct {
    IDispatch *disp;
    TypeEntry *type;
    int resolved;
    HRESULT type_hr;
    TypeEntry *ifaces[MAX_HANDLE_IFACES]; /* interfaces confirmed by QueryInterface */
    int iface_count;
} Handle;

static Handle **g_handles;
static size_t g_handle_next = 1, g_handle_cap, g_handle_live;

static long long handle_add(IDispatch *disp, TypeEntry *type)
{
    /* Takes ownership of one reference. */
    if (g_handle_next >= MAX_HANDLES) {
        IDispatch_Release(disp);
        return 0;
    }
    if (g_handle_next >= g_handle_cap) {
        size_t cap = g_handle_cap ? g_handle_cap * 2 : 1024;
        g_handles = xrealloc(g_handles, cap * sizeof(Handle *));
        memset(g_handles + g_handle_cap, 0, (cap - g_handle_cap) * sizeof(Handle *));
        g_handle_cap = cap;
    }
    Handle *h = xcalloc(1, sizeof(*h));
    h->disp = disp;
    h->type = type;
    h->resolved = type != NULL;
    g_handles[g_handle_next] = h;
    ++g_handle_live;
    return (long long)g_handle_next++;
}

static Handle *handle_get(long long id)
{
    if (id <= 0 || (size_t)id >= g_handle_next) return NULL;
    return g_handles[id];
}

static int handle_release(long long id)
{
    Handle *h = handle_get(id);
    if (!h) return 0;
    IDispatch_Release(h->disp);
    free(h);
    g_handles[id] = NULL;
    --g_handle_live;
    return 1;
}

static void handles_reset(void)
{
    for (size_t i = 1; i < g_handle_next; ++i) handle_release((long long)i);
    g_handle_next = 1;
    g_handle_live = 0;
}

static ITypeInfo *dispatch_view(ITypeInfo *ti)
{
    /* Prefer the dispinterface view of dual interfaces: [retval] becomes the result. */
    TYPEATTR *attr = NULL;
    if (SUCCEEDED(ITypeInfo_GetTypeAttr(ti, &attr))) {
        BOOL dual = attr->typekind == TKIND_INTERFACE && (attr->wTypeFlags & TYPEFLAG_FDUAL);
        ITypeInfo_ReleaseTypeAttr(ti, attr);
        if (dual) {
            HREFTYPE ref;
            ITypeInfo *view = NULL;
            if (SUCCEEDED(ITypeInfo_GetRefTypeOfImplType(ti, (UINT)-1, &ref)) &&
                SUCCEEDED(ITypeInfo_GetRefTypeInfo(ti, ref, &view)) && view)
                return view;
        }
    }
    ITypeInfo_AddRef(ti);
    return ti;
}

static TypeEntry *type_find(const GUID *guid)
{
    for (TypeEntry *t = g_types; t; t = t->next)
        if (IsEqualGUID(&t->guid, guid)) return t;
    return NULL;
}

static TypeEntry *type_create(ITypeInfo *info, const GUID *guid, int local)
{
    TypeEntry *t = xcalloc(1, sizeof(*t));
    t->guid = *guid;
    t->info = info;
    ITypeInfo_AddRef(info);
    t->local = local;
    TYPEATTR *attr = NULL;
    if (SUCCEEDED(ITypeInfo_GetTypeAttr(info, &attr))) {
        t->kind = attr->typekind;
        ITypeInfo_ReleaseTypeAttr(info, attr);
    }
    BSTR name = NULL;
    ITypeInfo_GetDocumentation(info, MEMBERID_NIL, &name, NULL, NULL, NULL);
    t->name = xwcsdup(name ? name : L"");
    SysFreeString(name);
    t->next = g_types;
    g_types = t;
    return t;
}

static TypeEntry *type_for_info(ITypeInfo *ti, int local)
{
    ITypeInfo *view = dispatch_view(ti);
    TYPEATTR *attr = NULL;
    TypeEntry *t = NULL;
    if (SUCCEEDED(ITypeInfo_GetTypeAttr(view, &attr))) {
        GUID guid = attr->guid;
        ITypeInfo_ReleaseTypeAttr(view, attr);
        t = type_find(&guid);
        if (!t) t = type_create(view, &guid, local);
    }
    ITypeInfo_Release(view);
    return t;
}

static ITypeInfo *local_typeinfo(const GUID *guid)
{
    for (int i = 0; i < g_typelib_count; ++i) {
        ITypeInfo *ti = NULL;
        if (SUCCEEDED(ITypeLib_GetTypeInfoOfGuid(g_typelibs[i], guid, &ti)) && ti) {
            ITypeInfo *view = dispatch_view(ti);
            ITypeInfo_Release(ti);
            return view;
        }
    }
    return NULL;
}

/* SOLIDWORKS objects do not answer IDispatch::GetTypeInfo. Their interfaces are
 * found with one IMultiQI round trip over a list of common API interfaces; the
 * first supported entry (most specific first) becomes the reported type. */
static const WCHAR *const k_probe_names[] = {
    L"IPartDoc", L"IAssemblyDoc", L"IDrawingDoc", L"IModelDoc2", L"ISldWorks",
    L"IFeature", L"IComponent2", L"IConfiguration", L"IMate2", L"IBody2", L"IFace2", L"IEdge",
    L"IVertex", L"ILoop2", L"ICoEdge", L"ISketchLine", L"ISketchArc", L"ISketchSpline",
    L"ISketchEllipse", L"ISketchParabola", L"ISketchPoint", L"ISketchText", L"ISketchSegment",
    L"ISketch", L"ISketchBlockInstance", L"IDisplayDimension", L"IDimension", L"INote",
    L"IAnnotation", L"IView", L"ISheet", L"IBomTableAnnotation", L"ITableAnnotation",
    L"IRefPlane", L"IRefAxis", L"IRefPoint", L"IMathTransform", L"IMathPoint", L"IMathVector",
    L"IMathUtility", L"IMassProperty2", L"IMassProperty", L"IModelView", L"IModelDocExtension",
    L"ISelectionMgr", L"IFeatureManager", L"ISketchManager", L"IConfigurationManager",
    L"ICustomPropertyManager", L"IEquationMgr", L"IModelViewManager", L"IFrame", L"ISurface",
    L"ICurve", L"IAttribute", L"IBodyFolder", L"IFeatureFolder", L"ILayerMgr", L"ILayer",
    L"IDrawingComponent", L"IDimXpertManager", L"IEnvironment", L"IMaterialVisualPropertiesData",
    L"IAssemblyDocExtension", L"IPartDocExtension"};
static TypeEntry *g_probe_types[ARRAYSIZE(k_probe_names)];
static int g_probe_ready;

static void probe_prepare(void)
{
    if (g_probe_ready) return;
    g_probe_ready = 1;
    for (int l = 0; l < g_typelib_count; ++l) {
        UINT count = ITypeLib_GetTypeInfoCount(g_typelibs[l]);
        for (UINT i = 0; i < count; ++i) {
            BSTR name = NULL;
            if (FAILED(ITypeLib_GetDocumentation(g_typelibs[l], (INT)i, &name, NULL, NULL, NULL)) || !name) continue;
            for (size_t p = 0; p < ARRAYSIZE(k_probe_names); ++p) {
                if (g_probe_types[p] || wcscmp(name, k_probe_names[p])) continue;
                ITypeInfo *ti = NULL;
                if (SUCCEEDED(ITypeLib_GetTypeInfo(g_typelibs[l], i, &ti)) && ti) {
                    g_probe_types[p] = type_for_info(ti, 1);
                    ITypeInfo_Release(ti);
                }
                break;
            }
            SysFreeString(name);
        }
    }
}

static void probe_interfaces(Handle *h)
{
    probe_prepare();
    IMultiQI *multi = NULL;
    if (FAILED(IDispatch_QueryInterface(h->disp, &IID_IMultiQI, (void **)&multi)) || !multi) return;
    MULTI_QI query[ARRAYSIZE(k_probe_names)];
    TypeEntry *candidates[ARRAYSIZE(k_probe_names)];
    ULONG n = 0;
    for (size_t p = 0; p < ARRAYSIZE(k_probe_names); ++p) {
        if (!g_probe_types[p]) continue;
        candidates[n] = g_probe_types[p];
        query[n].pIID = &g_probe_types[p]->guid;
        query[n].pItf = NULL;
        query[n].hr = E_NOINTERFACE;
        ++n;
    }
    if (n) IMultiQI_QueryMultipleInterfaces(multi, n, query);
    for (ULONG i = 0; i < n; ++i) {
        if (SUCCEEDED(query[i].hr) && query[i].pItf) {
            if (h->iface_count < MAX_HANDLE_IFACES) h->ifaces[h->iface_count++] = candidates[i];
            IUnknown_Release(query[i].pItf);
        }
    }
    IMultiQI_Release(multi);
    if (h->iface_count) h->type = h->ifaces[0];
}

static TypeEntry *handle_type(Handle *h)
{
    if (h->resolved) return h->type;
    h->resolved = 1;
    probe_interfaces(h);
    if (h->type) return h->type;
    ITypeInfo *remote = NULL;
    h->type_hr = IDispatch_GetTypeInfo(h->disp, 0, LOCALE_USER_DEFAULT, &remote);
    if (FAILED(h->type_hr) || !remote) return NULL;
    TYPEATTR *attr = NULL;
    h->type_hr = ITypeInfo_GetTypeAttr(remote, &attr);
    if (FAILED(h->type_hr) || !attr) {
        ITypeInfo_Release(remote);
        return NULL;
    }
    GUID guid = attr->guid;
    ITypeInfo_ReleaseTypeAttr(remote, attr);
    TypeEntry *t = type_find(&guid);
    if (!t) {
        ITypeInfo *local = local_typeinfo(&guid);
        if (local) {
            t = type_create(local, &guid, 1);
            ITypeInfo_Release(local);
        } else {
            t = type_create(remote, &guid, 0);
        }
    }
    ITypeInfo_Release(remote);
    h->type = t;
    return t;
}

static Member *member_by_memid(TypeEntry *t, MEMBERID memid)
{
    for (size_t i = 0; i < t->member_count; ++i)
        if (t->members[i].memid == memid) return &t->members[i];
    return NULL;
}

static Member *member_new(TypeEntry *t, MEMBERID memid, size_t *cap)
{
    if (t->member_count == *cap) {
        *cap = *cap ? *cap * 2 : 32;
        t->members = xrealloc(t->members, *cap * sizeof(Member));
    }
    Member *m = &t->members[t->member_count++];
    memset(m, 0, sizeof(*m));
    m->memid = memid;
    BSTR name = NULL;
    ITypeInfo_GetDocumentation(t->info, memid, &name, NULL, NULL, NULL);
    m->name = xwcsdup(name ? name : L"");
    SysFreeString(name);
    return m;
}

static void type_load_members(TypeEntry *t)
{
    if (t->members_loaded) return;
    t->members_loaded = 1;
    TYPEATTR *attr = NULL;
    if (FAILED(ITypeInfo_GetTypeAttr(t->info, &attr)) || !attr) return;
    size_t cap = 0;
    for (UINT i = 0; i < attr->cFuncs; ++i) {
        FUNCDESC *fd = NULL;
        if (FAILED(ITypeInfo_GetFuncDesc(t->info, i, &fd)) || !fd) continue;
        if (fd->wFuncFlags & FUNCFLAG_FRESTRICTED) {
            ITypeInfo_ReleaseFuncDesc(t->info, fd);
            continue;
        }
        int k = fd->invkind == INVOKE_PROPERTYGET ? K_GET :
                fd->invkind == INVOKE_PROPERTYPUT ? K_PUT :
                fd->invkind == INVOKE_PROPERTYPUTREF ? K_PUTREF : K_FUNC;
        Member *m = member_by_memid(t, fd->memid);
        if (!m) m = member_new(t, fd->memid, &cap);
        if (m->fd[k]) ITypeInfo_ReleaseFuncDesc(t->info, fd);
        else m->fd[k] = fd;
    }
    if (t->kind != TKIND_ENUM && t->kind != TKIND_MODULE) {
        for (UINT i = 0; i < attr->cVars; ++i) {
            VARDESC *vd = NULL;
            if (FAILED(ITypeInfo_GetVarDesc(t->info, i, &vd)) || !vd) continue;
            Member *m = member_by_memid(t, vd->memid);
            if (!m) m = member_new(t, vd->memid, &cap);
            if (m->vd) ITypeInfo_ReleaseVarDesc(t->info, vd);
            else m->vd = vd;
        }
    }
    ITypeInfo_ReleaseTypeAttr(t->info, attr);
}

static Member *member_lookup(TypeEntry *t, const WCHAR *name)
{
    type_load_members(t);
    for (size_t i = 0; i < t->member_count; ++i)
        if (!_wcsicmp(t->members[i].name, name)) return &t->members[i];
    return NULL;
}

/* Search the interfaces of the loaded type libraries for a member name.
 * SOLIDWORKS objects often expose members of several interfaces through one
 * IDispatch (ModelDoc2 and PartDoc, Feature and its specific feature data).
 * A member whose DISPID matches the object's answer is preferred. */
#define FIND_MAX 96

static int find_member_types(const WCHAR *name, TypeEntry **out, int cap)
{
    int count = 0;
    size_t length = wcslen(name);
    if (!length || length >= 256) return 0;
    for (int l = 0; l < g_typelib_count && count < cap; ++l) {
        WCHAR buffer[256];
        ITypeInfo *infos[FIND_MAX] = {0};
        MEMBERID ids[FIND_MAX];
        USHORT found = FIND_MAX;
        wcscpy(buffer, name);
        if (FAILED(ITypeLib_FindName(g_typelibs[l], buffer, 0, infos, ids, &found))) continue;
        for (USHORT i = 0; i < found; ++i) {
            if (!infos[i]) continue;
            TypeEntry *t = count < cap ? type_for_info(infos[i], 1) : NULL;
            ITypeInfo_Release(infos[i]);
            if (!t || (t->kind != TKIND_DISPATCH && t->kind != TKIND_INTERFACE)) continue;
            int seen = 0;
            for (int k = 0; k < count; ++k) seen |= out[k] == t;
            if (!seen) out[count++] = t;
        }
    }
    return count;
}

static Member *global_member_lookup(const WCHAR *name, DISPID dispid, TypeEntry **owner)
{
    TypeEntry *types[FIND_MAX];
    int count = find_member_types(name, types, FIND_MAX);
    Member *by_name = NULL;
    TypeEntry *by_name_owner = NULL;
    for (int i = 0; i < count; ++i) {
        Member *m = member_lookup(types[i], name);
        if (!m) continue;
        if (m->memid == dispid) {
            *owner = types[i];
            return m;
        }
        if (!by_name) {
            by_name = m;
            by_name_owner = types[i];
        }
    }
    *owner = by_name_owner;
    return by_name;
}

static const WCHAR *type_label(const TypeEntry *t)
{
    return t && t->name && *t->name ? t->name : L"object";
}

static Member *handle_member_lookup(Handle *h, const WCHAR *name, TypeEntry **owner)
{
    TypeEntry *type = handle_type(h);
    if (type) {
        Member *m = member_lookup(type, name);
        if (m) {
            *owner = type;
            return m;
        }
    }
    for (int i = 0; i < h->iface_count; ++i) {
        Member *m = member_lookup(h->ifaces[i], name);
        if (m) {
            *owner = h->ifaces[i];
            return m;
        }
    }
    *owner = NULL;
    return NULL;
}

static TypeEntry *find_type_by_name(const WCHAR *name)
{
    for (int l = 0; l < g_typelib_count; ++l) {
        UINT count = ITypeLib_GetTypeInfoCount(g_typelibs[l]);
        for (UINT i = 0; i < count; ++i) {
            BSTR type_name = NULL;
            if (FAILED(ITypeLib_GetDocumentation(g_typelibs[l], (INT)i, &type_name, NULL, NULL, NULL))) continue;
            BOOL match = type_name && !_wcsicmp(type_name, name);
            SysFreeString(type_name);
            if (!match) continue;
            ITypeInfo *ti = NULL;
            if (SUCCEEDED(ITypeLib_GetTypeInfo(g_typelibs[l], i, &ti)) && ti) {
                TypeEntry *t = type_for_info(ti, 1);
                ITypeInfo_Release(ti);
                return t;
            }
        }
    }
    return NULL;
}

static int load_typelib(const WCHAR *path)
{
    for (int i = 0; i < g_typelib_count; ++i)
        if (!_wcsicmp(g_typelib_paths[i], path)) return 1;
    if (g_typelib_count >= MAX_TYPELIBS) return 0;
    ITypeLib *tl = NULL;
    if (FAILED(LoadTypeLibEx(path, REGKIND_NONE, &tl)) || !tl) return 0;
    g_typelibs[g_typelib_count] = tl;
    g_typelib_paths[g_typelib_count] = xwcsdup(path);
    ++g_typelib_count;
    g_probe_ready = 0;
    return 1;
}

static void load_solidworks_typelibs(const WCHAR *dir)
{
    static const WCHAR *const names[] = {L"sldworks.tlb", L"swconst.tlb", L"swpublished.tlb",
                                         L"swcommands.tlb", L"swmotionstudy.tlb", L"swdimxpert.tlb"};
    for (size_t i = 0; i < ARRAYSIZE(names); ++i) {
        WCHAR path[MAX_PATH * 2];
        if (wcslen(dir) + wcslen(names[i]) + 2 >= ARRAYSIZE(path)) continue;
        wcscpy(path, dir);
        wcscat(path, L"\\");
        wcscat(path, names[i]);
        if (GetFileAttributesW(path) != INVALID_FILE_ATTRIBUTES) load_typelib(path);
    }
}

/* ------------------------------------------------------------------------ */
/* Parameter types                                                          */
/* ------------------------------------------------------------------------ */

typedef struct {
    VARTYPE vt;       /* scalar VARTYPE, VT_DISPATCH for interfaces, VT_ARRAY|elem for SAFEARRAY */
    int byref;
    int is_interface;
    TypeEntry *iface; /* declared interface (local type libraries only) */
    int unsupported;
} PType;

static void resolve_ptype(ITypeInfo *owner, const TYPEDESC *td, PType *out, int depth)
{
    memset(out, 0, sizeof(*out));
    if (depth > 8) {
        out->vt = VT_VARIANT;
        return;
    }
    switch (td->vt) {
    case VT_PTR: {
        PType inner;
        resolve_ptype(owner, td->lptdesc, &inner, depth + 1);
        *out = inner;
        if (inner.is_interface && !inner.byref && td->lptdesc->vt == VT_USERDEFINED) return; /* IFoo* */
        out->byref = 1;
        return;
    }
    case VT_USERDEFINED: {
        ITypeInfo *ref = NULL;
        TYPEATTR *attr = NULL;
        out->vt = VT_VARIANT;
        if (SUCCEEDED(ITypeInfo_GetRefTypeInfo(owner, td->hreftype, &ref)) && ref &&
            SUCCEEDED(ITypeInfo_GetTypeAttr(ref, &attr)) && attr) {
            switch (attr->typekind) {
            case TKIND_ENUM:
                out->vt = VT_I4;
                break;
            case TKIND_ALIAS:
                resolve_ptype(ref, &attr->tdescAlias, out, depth + 1);
                break;
            case TKIND_INTERFACE:
            case TKIND_DISPATCH:
            case TKIND_COCLASS: {
                out->vt = VT_DISPATCH;
                out->is_interface = 1;
                TypeEntry *known = type_find(&attr->guid);
                if (!known && attr->typekind != TKIND_COCLASS) {
                    ITypeInfo *local = local_typeinfo(&attr->guid);
                    if (local) {
                        known = type_create(local, &attr->guid, 1);
                        ITypeInfo_Release(local);
                    }
                }
                out->iface = known;
                break;
            }
            case TKIND_RECORD:
            case TKIND_UNION:
                out->vt = VT_RECORD;
                out->unsupported = 1;
                break;
            default:
                break;
            }
        }
        if (attr) ITypeInfo_ReleaseTypeAttr(ref, attr);
        if (ref) ITypeInfo_Release(ref);
        return;
    }
    case VT_SAFEARRAY: {
        PType element;
        resolve_ptype(owner, td->lptdesc, &element, depth + 1);
        out->vt = (VARTYPE)(VT_ARRAY | (element.is_interface ? VT_DISPATCH : (element.vt & VT_TYPEMASK)));
        return;
    }
    case VT_DISPATCH:
    case VT_UNKNOWN:
        out->vt = td->vt;
        out->is_interface = 1;
        return;
    case VT_INT: out->vt = VT_I4; return;
    case VT_UINT: out->vt = VT_UI4; return;
    case VT_HRESULT: out->vt = VT_ERROR; return;
    case VT_LPSTR:
    case VT_LPWSTR: out->vt = VT_BSTR; return;
    case VT_CARRAY: out->vt = VT_VARIANT; out->unsupported = 1; return;
    default: out->vt = td->vt; return;
    }
}

static const char *vt_text(VARTYPE vt)
{
    switch (vt) {
    case VT_EMPTY: return "EMPTY";
    case VT_NULL: return "NULL";
    case VT_I2: return "short";
    case VT_I4: return "long";
    case VT_R4: return "float";
    case VT_R8: return "double";
    case VT_CY: return "CURRENCY";
    case VT_DATE: return "DATE";
    case VT_BSTR: return "BSTR";
    case VT_DISPATCH: return "IDispatch*";
    case VT_ERROR: return "SCODE";
    case VT_BOOL: return "VARIANT_BOOL";
    case VT_VARIANT: return "VARIANT";
    case VT_UNKNOWN: return "IUnknown*";
    case VT_DECIMAL: return "DECIMAL";
    case VT_I1: return "char";
    case VT_UI1: return "byte";
    case VT_UI2: return "unsigned short";
    case VT_UI4: return "unsigned long";
    case VT_I8: return "int64";
    case VT_UI8: return "uint64";
    case VT_INT: return "int";
    case VT_UINT: return "unsigned int";
    case VT_VOID: return "void";
    case VT_HRESULT: return "HRESULT";
    case VT_LPSTR: return "LPSTR";
    case VT_LPWSTR: return "LPWSTR";
    default: return "?";
    }
}

static void typedesc_text(StrBuf *b, ITypeInfo *ti, const TYPEDESC *td, int depth)
{
    if (depth > 8) {
        sb_cstr(b, "?");
        return;
    }
    switch (td->vt) {
    case VT_PTR:
        typedesc_text(b, ti, td->lptdesc, depth + 1);
        sb_char(b, '*');
        return;
    case VT_SAFEARRAY:
        sb_cstr(b, "SAFEARRAY(");
        typedesc_text(b, ti, td->lptdesc, depth + 1);
        sb_char(b, ')');
        return;
    case VT_USERDEFINED: {
        ITypeInfo *ref = NULL;
        BSTR name = NULL;
        if (SUCCEEDED(ITypeInfo_GetRefTypeInfo(ti, td->hreftype, &ref)) && ref) {
            ITypeInfo_GetDocumentation(ref, MEMBERID_NIL, &name, NULL, NULL, NULL);
            ITypeInfo_Release(ref);
        }
        if (name) {
            int size = WideCharToMultiByte(CP_UTF8, 0, name, -1, NULL, 0, NULL, NULL);
            if (size > 1) {
                char *utf8 = xmalloc((size_t)size);
                WideCharToMultiByte(CP_UTF8, 0, name, -1, utf8, size, NULL, NULL);
                sb_cstr(b, utf8);
                free(utf8);
            }
            SysFreeString(name);
        } else {
            sb_cstr(b, "?");
        }
        return;
    }
    default:
        sb_cstr(b, vt_text(td->vt));
    }
}

static void put_typedesc(StrBuf *b, ITypeInfo *ti, const TYPEDESC *td)
{
    StrBuf text = {0};
    typedesc_text(&text, ti, td, 0);
    sb_json_utf8(b, text.data ? text.data : "", text.len);
    sb_free(&text);
}

/* ------------------------------------------------------------------------ */
/* VARIANT -> JSON                                                          */
/* ------------------------------------------------------------------------ */

typedef struct {
    int eager_types;     /* resolve the interface name of returned objects */
    size_t budget;       /* array elements still allowed in this response */
    int truncated;
} OutCtx;

static void variant_json(StrBuf *b, const VARIANT *v, const PType *declared, OutCtx *ctx, int depth);

static void put_dispatch(StrBuf *b, IDispatch *disp, TypeEntry *known, OutCtx *ctx, int eager)
{
    if (!disp) {
        sb_cstr(b, "null");
        return;
    }
    IDispatch_AddRef(disp);
    long long id = handle_add(disp, known);
    if (!id) {
        sb_cstr(b, "null");
        ctx->truncated = 1;
        return;
    }
    TypeEntry *type = known;
    if (!type && eager) type = handle_type(handle_get(id));
    sb_fmt(b, "{\"$h\":%lld", id);
    if (type && type->name && *type->name) {
        sb_cstr(b, ",\"type\":");
        sb_json_wide(b, type->name, -1);
    }
    sb_char(b, '}');
}

static void put_unknown(StrBuf *b, IUnknown *unk, OutCtx *ctx, int eager)
{
    IDispatch *disp = NULL;
    if (!unk) {
        sb_cstr(b, "null");
        return;
    }
    if (SUCCEEDED(IUnknown_QueryInterface(unk, &IID_IDispatch, (void **)&disp)) && disp) {
        put_dispatch(b, disp, NULL, ctx, eager);
        IDispatch_Release(disp);
    } else {
        sb_cstr(b, "{\"$unknown\":true}");
    }
}

static void put_scalar(StrBuf *b, VARTYPE vt, const void *p, OutCtx *ctx, int depth)
{
    switch (vt) {
    case VT_I1: sb_fmt(b, "%d", *(const signed char *)p); break;
    case VT_UI1: sb_fmt(b, "%u", *(const unsigned char *)p); break;
    case VT_I2: sb_fmt(b, "%d", *(const SHORT *)p); break;
    case VT_UI2: sb_fmt(b, "%u", *(const USHORT *)p); break;
    case VT_I4:
    case VT_INT: sb_fmt(b, "%ld", (long)*(const LONG *)p); break;
    case VT_UI4:
    case VT_UINT: sb_fmt(b, "%lu", (unsigned long)*(const ULONG *)p); break;
    case VT_I8: sb_fmt(b, "%lld", (long long)*(const LONGLONG *)p); break;
    case VT_UI8: sb_fmt(b, "%llu", (unsigned long long)*(const ULONGLONG *)p); break;
    case VT_R4: sb_double(b, *(const float *)p); break;
    case VT_R8: sb_double(b, *(const double *)p); break;
    case VT_BOOL: sb_cstr(b, *(const VARIANT_BOOL *)p ? "true" : "false"); break;
    case VT_ERROR: sb_fmt(b, "{\"$error\":\"0x%08lX\"}", (unsigned long)*(const SCODE *)p); break;
    case VT_BSTR: sb_json_bstr(b, *(BSTR const *)p); break;
    case VT_DISPATCH: put_dispatch(b, *(IDispatch *const *)p, NULL, ctx, 0); break;
    case VT_UNKNOWN: put_unknown(b, *(IUnknown *const *)p, ctx, 0); break;
    case VT_VARIANT: variant_json(b, (const VARIANT *)p, NULL, ctx, depth + 1); break;
    case VT_CY:
    case VT_DATE:
    case VT_DECIMAL: {
        VARIANT in, out;
        VariantInit(&in);
        VariantInit(&out);
        V_VT(&in) = vt;
        if (vt == VT_DECIMAL) V_DECIMAL(&in) = *(const DECIMAL *)p;
        else if (vt == VT_CY) V_CY(&in) = *(const CY *)p;
        else V_DATE(&in) = *(const DATE *)p;
        if (vt == VT_DATE && SUCCEEDED(VariantChangeTypeEx(&out, &in, LOCALE_INVARIANT, 0, VT_BSTR)))
            sb_json_bstr(b, V_BSTR(&out));
        else if (SUCCEEDED(VariantChangeTypeEx(&out, &in, LOCALE_INVARIANT, 0, VT_R8)))
            sb_double(b, V_R8(&out));
        else
            sb_cstr(b, "null");
        VariantClear(&out);
        break;
    }
    default:
        sb_fmt(b, "{\"$vt\":%u}", vt);
    }
}

static size_t element_size(VARTYPE vt)
{
    switch (vt) {
    case VT_I1: case VT_UI1: return 1;
    case VT_I2: case VT_UI2: case VT_BOOL: return 2;
    case VT_I4: case VT_UI4: case VT_INT: case VT_UINT: case VT_R4: case VT_ERROR: return 4;
    case VT_I8: case VT_UI8: case VT_R8: case VT_CY: case VT_DATE: return 8;
    case VT_BSTR: case VT_DISPATCH: case VT_UNKNOWN: return sizeof(void *);
    case VT_VARIANT: return sizeof(VARIANT);
    case VT_DECIMAL: return sizeof(DECIMAL);
    default: return 0;
    }
}

static void put_array_dim(StrBuf *b, SAFEARRAY *sa, VARTYPE vt, UINT dims, UINT dim, LONG *indices,
                          OutCtx *ctx, int depth)
{
    LONG lower = 0, upper = -1;
    SafeArrayGetLBound(sa, dim, &lower);
    SafeArrayGetUBound(sa, dim, &upper);
    sb_char(b, '[');
    for (LONG i = lower; i <= upper; ++i) {
        if (i > lower) sb_char(b, ',');
        indices[dims - dim] = i; /* rgIndices[0] is the right-most dimension */
        if (dim < dims) {
            put_array_dim(b, sa, vt, dims, dim + 1, indices, ctx, depth);
            continue;
        }
        if (!ctx->budget) {
            ctx->truncated = 1;
            sb_cstr(b, "null");
            break;
        }
        --ctx->budget;
        unsigned char storage[32];
        VARIANT element;
        void *p = vt == VT_VARIANT ? (void *)&element : (void *)storage;
        if (vt == VT_VARIANT) VariantInit(&element);
        memset(storage, 0, sizeof(storage));
        if (FAILED(SafeArrayGetElement(sa, indices, p))) {
            sb_cstr(b, "null");
            continue;
        }
        put_scalar(b, vt, p, ctx, depth);
        if (vt == VT_VARIANT) VariantClear(&element);
        else if (vt == VT_BSTR) SysFreeString(*(BSTR *)storage);
        else if (vt == VT_DISPATCH || vt == VT_UNKNOWN) {
            IUnknown *unk = *(IUnknown **)storage;
            if (unk) IUnknown_Release(unk);
        }
    }
    sb_char(b, ']');
}

static void put_safearray(StrBuf *b, SAFEARRAY *sa, VARTYPE vt, OutCtx *ctx, int depth)
{
    if (!sa) {
        sb_cstr(b, "null");
        return;
    }
    UINT dims = SafeArrayGetDim(sa);
    if (!dims || !element_size(vt)) {
        sb_cstr(b, "null");
        return;
    }
    if (dims > 1) {
        LONG *indices = xcalloc(dims, sizeof(LONG));
        put_array_dim(b, sa, vt, dims, 1, indices, ctx, depth);
        free(indices);
        return;
    }
    LONG lower = 0, upper = -1;
    SafeArrayGetLBound(sa, 1, &lower);
    SafeArrayGetUBound(sa, 1, &upper);
    size_t count = upper >= lower ? (size_t)(upper - lower + 1) : 0;
    void *data = NULL;
    if (FAILED(SafeArrayAccessData(sa, &data))) {
        sb_cstr(b, "null");
        return;
    }
    if (vt == VT_UI1) {
        sb_cstr(b, "{\"$bytes\":");
        base64(b, data, count);
        sb_char(b, '}');
    } else {
        size_t size = element_size(vt);
        sb_char(b, '[');
        for (size_t i = 0; i < count; ++i) {
            if (!ctx->budget) {
                ctx->truncated = 1;
                break;
            }
            --ctx->budget;
            if (i) sb_char(b, ',');
            put_scalar(b, vt, (const unsigned char *)data + i * size, ctx, depth);
        }
        sb_char(b, ']');
    }
    SafeArrayUnaccessData(sa);
}

static void variant_json(StrBuf *b, const VARIANT *v, const PType *declared, OutCtx *ctx, int depth)
{
    if (depth > 16) {
        sb_cstr(b, "null");
        return;
    }
    VARTYPE vt = V_VT(v);
    if (vt & VT_BYREF) {
        VARIANT copy;
        VariantInit(&copy);
        if (SUCCEEDED(VariantCopyInd(&copy, (VARIANT *)v))) variant_json(b, &copy, declared, ctx, depth + 1);
        else sb_cstr(b, "null");
        VariantClear(&copy);
        return;
    }
    if (vt & VT_ARRAY) {
        put_safearray(b, V_ARRAY(v), vt & VT_TYPEMASK, ctx, depth);
        return;
    }
    switch (vt) {
    case VT_EMPTY:
    case VT_NULL:
        sb_cstr(b, "null");
        return;
    case VT_DISPATCH:
        put_dispatch(b, V_DISPATCH(v), declared ? declared->iface : NULL, ctx, ctx->eager_types && depth == 0);
        return;
    case VT_UNKNOWN:
        put_unknown(b, V_UNKNOWN(v), ctx, ctx->eager_types && depth == 0);
        return;
    case VT_VARIANT:
        sb_cstr(b, "null");
        return;
    default:
        put_scalar(b, vt, &V_I8(v), ctx, depth);
    }
}

/* ------------------------------------------------------------------------ */
/* JSON -> VARIANT                                                          */
/* ------------------------------------------------------------------------ */

static int vt_from_name(const char *name, VARTYPE *out)
{
    static const struct { const char *name; VARTYPE vt; } table[] = {
        {"i1", VT_I1}, {"ui1", VT_UI1}, {"byte", VT_UI1}, {"i2", VT_I2}, {"short", VT_I2},
        {"ui2", VT_UI2}, {"i4", VT_I4}, {"long", VT_I4}, {"int", VT_I4}, {"ui4", VT_UI4},
        {"i8", VT_I8}, {"ui8", VT_UI8}, {"r4", VT_R4}, {"float", VT_R4}, {"r8", VT_R8},
        {"double", VT_R8}, {"bool", VT_BOOL}, {"bstr", VT_BSTR}, {"string", VT_BSTR},
        {"str", VT_BSTR}, {"dispatch", VT_DISPATCH}, {"object", VT_DISPATCH},
        {"unknown", VT_UNKNOWN}, {"variant", VT_VARIANT}, {"empty", VT_EMPTY}, {"null", VT_NULL},
        {"error", VT_ERROR}, {"date", VT_DATE}, {"cy", VT_CY}, {"currency", VT_CY},
    };
    char base[32];
    size_t n = strlen(name);
    VARTYPE array = 0;
    if (n >= 2 && !strcmp(name + n - 2, "[]")) {
        array = VT_ARRAY;
        n -= 2;
    }
    if (!n || n >= sizeof(base)) return 0;
    for (size_t i = 0; i < n; ++i) base[i] = (char)tolower((unsigned char)name[i]);
    base[n] = 0;
    for (size_t i = 0; i < ARRAYSIZE(table); ++i) {
        if (!strcmp(base, table[i].name)) {
            if (array && (table[i].vt == VT_EMPTY || table[i].vt == VT_NULL)) return 0;
            *out = (VARTYPE)(array | table[i].vt);
            return 1;
        }
    }
    return 0;
}

typedef struct {
    StrBuf *why;
} Conv;

static HRESULT json_variant(const JValue *j, const PType *target, VARIANT *out, Conv *cv, int depth);

static HRESULT conv_fail(Conv *cv, HRESULT hr, const char *fmt, ...)
{
    if (cv->why && !cv->why->len) {
        va_list ap;
        va_start(ap, fmt);
        sb_vfmt(cv->why, fmt, ap);
        va_end(ap);
    }
    return hr;
}

static int is_special(const JValue *j)
{
    if (!j || j->kind != J_OBJECT) return 0;
    for (size_t i = 0; i < j->count; ++i)
        if (j->keys[i][0] == '$') return 1;
    return 0;
}

static HRESULT handle_variant(long long id, VARIANT *out, Conv *cv)
{
    Handle *h = handle_get(id);
    if (!h) return conv_fail(cv, E_HANDLE, "unknown object handle %lld", id);
    V_VT(out) = VT_DISPATCH;
    V_DISPATCH(out) = h->disp;
    IDispatch_AddRef(h->disp);
    return S_OK;
}

static VARTYPE infer_array_type(const JValue *j)
{
    int numbers = 0, strings = 0, bools = 0, objects = 0, nulls = 0, other = 0;
    for (size_t i = 0; i < j->count; ++i) {
        const JValue *e = j->items[i];
        switch (e->kind) {
        case J_NUMBER: ++numbers; break;
        case J_STRING: ++strings; break;
        case J_BOOL: ++bools; break;
        case J_NULL: ++nulls; break;
        case J_OBJECT:
            if (jget(e, "$h") || jget(e, "$nothing")) ++objects;
            else ++other;
            break;
        default: ++other;
        }
    }
    size_t n = j->count;
    if (!n || other) return VT_VARIANT;
    if ((size_t)numbers == n) return VT_R8;
    if ((size_t)strings == n) return VT_BSTR;
    if ((size_t)bools == n) return VT_BOOL;
    if ((size_t)(objects + nulls) == n && objects) return VT_DISPATCH;
    return VT_VARIANT;
}

static HRESULT array_variant(const JValue *j, VARTYPE element_vt, VARIANT *out, Conv *cv, int depth)
{
    if (j->kind != J_ARRAY) return conv_fail(cv, DISP_E_TYPEMISMATCH, "expected a JSON array");
    if (element_vt == VT_EMPTY || element_vt == VT_NULL || element_vt == VT_ARRAY || !element_size(element_vt))
        element_vt = VT_VARIANT;
    SAFEARRAY *sa = SafeArrayCreateVector(element_vt, 0, (ULONG)j->count);
    if (!sa) return E_OUTOFMEMORY;
    PType element = {0};
    element.vt = element_vt;
    element.is_interface = element_vt == VT_DISPATCH || element_vt == VT_UNKNOWN;
    for (size_t i = 0; i < j->count; ++i) {
        VARIANT value;
        VariantInit(&value);
        HRESULT hr = json_variant(j->items[i], element_vt == VT_VARIANT ? NULL : &element, &value, cv, depth + 1);
        if (SUCCEEDED(hr)) {
            LONG index = (LONG)i;
            void *p;
            if (element_vt == VT_VARIANT) p = &value;
            else if (element_vt == VT_BSTR) p = V_BSTR(&value);
            else if (element_vt == VT_DISPATCH || element_vt == VT_UNKNOWN) p = V_DISPATCH(&value);
            else p = &V_I8(&value);
            hr = SafeArrayPutElement(sa, &index, p);
        }
        VariantClear(&value);
        if (FAILED(hr)) {
            SafeArrayDestroy(sa);
            return conv_fail(cv, hr, "array element %zu cannot be converted", i);
        }
    }
    V_VT(out) = (VARTYPE)(VT_ARRAY | element_vt);
    V_ARRAY(out) = sa;
    return S_OK;
}

static HRESULT heuristic_variant(const JValue *j, VARIANT *out, Conv *cv, int depth, int null_is_empty)
{
    VariantInit(out);
    switch (j->kind) {
    case J_NULL:
        if (null_is_empty) return S_OK;
        V_VT(out) = VT_DISPATCH; /* VBA "Nothing" */
        V_DISPATCH(out) = NULL;
        return S_OK;
    case J_BOOL:
        V_VT(out) = VT_BOOL;
        V_BOOL(out) = j->boolean ? VARIANT_TRUE : VARIANT_FALSE;
        return S_OK;
    case J_NUMBER:
        if (j->integral && j->integer >= INT32_MIN && j->integer <= INT32_MAX) {
            V_VT(out) = VT_I4;
            V_I4(out) = (LONG)j->integer;
        } else {
            V_VT(out) = VT_R8;
            V_R8(out) = j->number;
        }
        return S_OK;
    case J_STRING:
        V_VT(out) = VT_BSTR;
        V_BSTR(out) = utf8_to_bstr(j->str, j->len);
        return S_OK;
    case J_ARRAY:
        return array_variant(j, infer_array_type(j), out, cv, depth);
    case J_OBJECT:
        return json_variant(j, NULL, out, cv, depth);
    }
    return E_INVALIDARG;
}

static HRESULT typed_variant(const JValue *j, VARTYPE vt, VARIANT *out, Conv *cv, int depth)
{
    VariantInit(out);
    if (vt & VT_ARRAY) {
        if (!j) return conv_fail(cv, DISP_E_TYPEMISMATCH, "an array is required");
        return array_variant(j, vt & VT_TYPEMASK, out, cv, depth);
    }
    if (vt == VT_EMPTY) return S_OK;
    if (vt == VT_NULL) {
        V_VT(out) = VT_NULL;
        return S_OK;
    }
    if (!j) {
        if (vt == VT_DISPATCH || vt == VT_UNKNOWN) {
            V_VT(out) = vt;
            V_DISPATCH(out) = NULL;
            return S_OK;
        }
        V_VT(out) = vt;
        return S_OK;
    }
    if (vt == VT_VARIANT) return heuristic_variant(j, out, cv, depth, 0);
    if (vt == VT_DISPATCH || vt == VT_UNKNOWN) {
        if (j->kind == J_NULL) {
            V_VT(out) = vt;
            V_DISPATCH(out) = NULL;
            return S_OK;
        }
        long long id;
        if (j->kind == J_OBJECT && jget_int(j, "$h", &id)) {
            HRESULT hr = handle_variant(id, out, cv);
            if (SUCCEEDED(hr) && vt == VT_UNKNOWN) V_VT(out) = VT_UNKNOWN;
            return hr;
        }
        if (j->kind == J_OBJECT && jget(j, "$nothing")) {
            V_VT(out) = vt;
            V_DISPATCH(out) = NULL;
            return S_OK;
        }
        return conv_fail(cv, DISP_E_TYPEMISMATCH, "an object handle {\"$h\": n} or null is required");
    }
    if (vt == VT_ERROR && j->kind == J_NUMBER) {
        V_VT(out) = VT_ERROR;
        V_ERROR(out) = (SCODE)(j->integral ? j->integer : (long long)j->number);
        return S_OK;
    }
    VARIANT source;
    HRESULT hr = heuristic_variant(j, &source, cv, depth, 1);
    if (FAILED(hr)) return hr;
    if (V_VT(&source) == vt) {
        *out = source;
        return S_OK;
    }
    hr = VariantChangeTypeEx(out, &source, LOCALE_INVARIANT, 0, vt);
    VariantClear(&source);
    if (FAILED(hr)) return conv_fail(cv, hr, "value cannot be converted to %s", vt_text(vt));
    return S_OK;
}

static HRESULT special_variant(const JValue *j, VARIANT *out, Conv *cv, int depth)
{
    long long id;
    VariantInit(out);
    if (jget_int(j, "$h", &id)) return handle_variant(id, out, cv);
    const char *type = jget_str(j, "$t");
    if (type) {
        VARTYPE vt;
        if (!vt_from_name(type, &vt)) return conv_fail(cv, DISP_E_BADVARTYPE, "unknown $t type '%s'", type);
        return typed_variant(jget(j, "v"), vt, out, cv, depth);
    }
    if (jget(j, "$missing")) {
        V_VT(out) = VT_ERROR;
        V_ERROR(out) = DISP_E_PARAMNOTFOUND;
        return S_OK;
    }
    if (jget(j, "$nothing")) {
        V_VT(out) = VT_DISPATCH;
        V_DISPATCH(out) = NULL;
        return S_OK;
    }
    if (jget(j, "$null")) {
        V_VT(out) = VT_NULL;
        return S_OK;
    }
    if (jget(j, "$empty")) return S_OK;
    return conv_fail(cv, DISP_E_TYPEMISMATCH,
                     "unsupported object argument; use {\"$h\":n}, {\"$t\":type,\"v\":value}, "
                     "{\"$out\":type}, {\"$missing\":true}, {\"$nothing\":true}");
}

static HRESULT json_variant(const JValue *j, const PType *target, VARIANT *out, Conv *cv, int depth)
{
    VariantInit(out);
    if (depth > 32) return conv_fail(cv, E_INVALIDARG, "argument nesting too deep");
    if (j->kind == J_OBJECT) return special_variant(j, out, cv, depth);
    if (!target || target->unsupported || target->vt == VT_VARIANT) return heuristic_variant(j, out, cv, depth, 0);
    if (target->is_interface) return typed_variant(j, VT_DISPATCH, out, cv, depth);
    return typed_variant(j, target->vt, out, cv, depth);
}

/* ------------------------------------------------------------------------ */
/* Invocation                                                               */
/* ------------------------------------------------------------------------ */

typedef struct {
    VARIANT arg;
    VARIANT store;
    int byref;
    PType type;
} Arg;

static HRESULT make_byref(Arg *a, const JValue *initial, const PType *declared, Conv *cv)
{
    PType base = *declared;
    base.byref = 0;
    VARTYPE vt = base.is_interface ? VT_DISPATCH : base.vt;
    if (vt == VT_EMPTY || vt == VT_NULL || base.unsupported) vt = VT_VARIANT;
    a->byref = 1;
    a->type = base;
    VariantInit(&a->store);
    VariantInit(&a->arg);
    if (vt == VT_VARIANT) {
        if (initial && initial->kind != J_NULL) {
            HRESULT hr = heuristic_variant(initial, &a->store, cv, 0, 0);
            if (FAILED(hr)) return hr;
        }
        V_VT(&a->arg) = VT_BYREF | VT_VARIANT;
        V_VARIANTREF(&a->arg) = &a->store;
        return S_OK;
    }
    if (initial && initial->kind != J_NULL) {
        HRESULT hr = typed_variant(initial, vt, &a->store, cv, 0);
        if (FAILED(hr)) return hr;
    } else {
        V_VT(&a->store) = vt;
        V_I8(&a->store) = 0;
    }
    if (V_VT(&a->store) != vt) {
        HRESULT hr = VariantChangeTypeEx(&a->store, &a->store, LOCALE_INVARIANT, 0, vt);
        if (FAILED(hr)) return conv_fail(cv, hr, "initial value cannot be converted to %s", vt_text(vt));
    }
    V_VT(&a->arg) = (VARTYPE)(VT_BYREF | vt);
    V_BYREF(&a->arg) = &V_I8(&a->store);
    return S_OK;
}

static void args_free(Arg *args, UINT count)
{
    for (UINT i = 0; i < count; ++i) {
        if (args[i].byref) VariantClear(&args[i].store);
        else VariantClear(&args[i].arg);
    }
    free(args);
}

static int kind_from_name(const char *name)
{
    if (!name || !strcmp(name, "auto")) return -1;
    for (int k = 0; k < K_COUNT; ++k)
        if (!strcmp(name, k_kind_names[k])) return k;
    if (!strcmp(name, "call")) return K_FUNC;
    if (!strcmp(name, "set")) return K_PUT;
    return -2;
}

static UINT getter_params(const Member *m)
{
    return m->fd[K_GET] ? (UINT)m->fd[K_GET]->cParams : 0;
}

static HRESULT invoke_with_retry(IDispatch *disp, DISPID dispid, WORD flags, DISPPARAMS *dp, VARIANT *result,
                                 EXCEPINFO *ei, UINT *argerr, DWORD retry_ms)
{
    ULONGLONG deadline = GetTickCount64() + retry_ms;
    DWORD pause = 50;
    for (;;) {
        memset(ei, 0, sizeof(*ei));
        *argerr = 0;
        if (result) VariantInit(result);
        HRESULT hr = IDispatch_Invoke(disp, dispid, &IID_NULL, LOCALE_USER_DEFAULT, flags, dp, result, ei, argerr);
        if ((hr != RPC_E_CALL_REJECTED && hr != RPC_E_SERVERCALL_RETRYLATER) || GetTickCount64() >= deadline)
            return hr;
        Sleep(pause);
        if (pause < 500) pause *= 2;
    }
}

static void put_param_names(StrBuf *b, ITypeInfo *info, MEMBERID memid, UINT count, BSTR *names, UINT *got)
{
    (void)b;
    *got = 0;
    if (info) ITypeInfo_GetNames(info, memid, names, count + 1, got);
}

static void op_invoke(const JValue *req, const JValue *id)
{
    long long hid = 0;
    const char *name_utf8 = jget_str(req, "name");
    if (!jget_int(req, "h", &hid) || !name_utf8 || !*name_utf8) {
        send_error(id, "bad_request", 0, "invoke needs integer 'h' and string 'name'");
        return;
    }
    Handle *h = handle_get(hid);
    if (!h) {
        send_error(id, "invalid_handle", 0, "object handle %lld is not valid (released or from an earlier session)", hid);
        return;
    }
    int kind = kind_from_name(jget_str(req, "kind"));
    if (kind == -2) {
        send_error(id, "bad_request", 0, "kind must be auto, method, get, put or putref");
        return;
    }
    const JValue *args = jget(req, "args");
    if (args && args->kind != J_ARRAY) {
        send_error(id, "bad_request", 0, "'args' must be an array");
        return;
    }
    UINT nargs = args ? (UINT)args->count : 0;
    long long max_elements = 200000, retry_ms = 30000;
    jget_int(req, "max_elements", &max_elements);
    jget_int(req, "retry_ms", &retry_ms);

    WCHAR *name = utf8_to_wide(name_utf8, strlen(name_utf8));
    TypeEntry *owner = NULL;
    Member *m = handle_member_lookup(h, name, &owner);
    TypeEntry *type = handle_type(h);

    DISPID dispid = DISPID_UNKNOWN;
    LPOLESTR names[1] = {name};
    HRESULT hr = IDispatch_GetIDsOfNames(h->disp, &IID_NULL, names, 1, LOCALE_USER_DEFAULT, &dispid);
    if (FAILED(hr)) {
        if (!m || hr == RPC_E_DISCONNECTED || hr == (HRESULT)0x800706BA) {
            send_error(id, hr == RPC_E_DISCONNECTED || hr == (HRESULT)0x800706BA ? "disconnected" : "member_not_found",
                       hr, "%ls has no member '%s'", type_label(type), name_utf8);
            free(name);
            return;
        }
        dispid = m->memid; /* trust the type library */
    }
    if (!m) m = global_member_lookup(name, dispid, &owner);

    /* Choose the invocation kind and the matching description. */
    FUNCDESC *fd = NULL;
    VARDESC *vd = NULL;
    WORD flags;
    if (kind == -1) {
        if (m && m->fd[K_FUNC]) kind = K_FUNC;
        else if (m && m->fd[K_GET] && (nargs <= getter_params(m) || !(m->fd[K_PUT] || m->fd[K_PUTREF]))) kind = K_GET;
        else if (m && m->fd[K_PUT]) kind = K_PUT;
        else if (m && m->fd[K_PUTREF]) kind = K_PUTREF;
        else if (m && m->vd) kind = nargs ? K_PUT : K_GET;
    }
    if (kind >= 0) {
        flags = kind == K_FUNC ? DISPATCH_METHOD : kind == K_GET ? DISPATCH_PROPERTYGET :
                kind == K_PUT ? DISPATCH_PROPERTYPUT : DISPATCH_PROPERTYPUTREF;
        if (m) {
            fd = m->fd[kind];
            if (!fd && m->vd) vd = m->vd;
            if (!fd && kind == K_FUNC && m->fd[K_GET]) fd = m->fd[K_GET], flags |= DISPATCH_PROPERTYGET;
        }
    } else {
        flags = DISPATCH_METHOD | DISPATCH_PROPERTYGET;
    }
    const char *kind_name = kind >= 0 ? k_kind_names[kind] : "auto";
    ITypeInfo *info = owner ? owner->info : NULL;

    /* Build the argument list. */
    UINT declared = fd ? (UINT)fd->cParams : 0;
    UINT total = nargs;
    StrBuf why = {0};
    Conv cv = {&why};
    if (fd) {
        UINT needed = nargs;
        for (UINT i = nargs; i < declared; ++i) {
            PType pt;
            USHORT pf = fd->lprgelemdescParam[i].paramdesc.wParamFlags;
            resolve_ptype(info, &fd->lprgelemdescParam[i].tdesc, &pt, 0);
            if ((pf & PARAMFLAG_FOUT) || pt.byref) needed = i + 1;
            else if (!(pf & (PARAMFLAG_FOPT | PARAMFLAG_FHASDEFAULT)) && fd->cParamsOpt != -1) {
                BSTR pn[64] = {0};
                UINT got = 0;
                put_param_names(NULL, info, fd->memid, declared < 63 ? declared : 63, pn, &got);
                send_error(id, "missing_argument", 0, "%s expects %u arguments; argument %u (%ls) is required",
                           name_utf8, declared, i + 1, i + 1 < got && pn[i + 1] ? pn[i + 1] : L"?");
                for (UINT n = 0; n < got; ++n) SysFreeString(pn[n]);
                free(name);
                return;
            }
        }
        if (nargs > declared && fd->cParamsOpt != -1) {
            send_error(id, "bad_argument_count", 0, "%s expects at most %u arguments, got %u", name_utf8, declared, nargs);
            free(name);
            return;
        }
        total = needed > nargs ? needed : nargs;
    }
    Arg *a = xcalloc(total ? total : 1, sizeof(Arg));
    for (UINT i = 0; i < total; ++i) {
        VariantInit(&a[i].arg);
        VariantInit(&a[i].store);
        PType pt = {0};
        int have = fd && i < declared;
        USHORT pf = 0;
        if (have) {
            resolve_ptype(info, &fd->lprgelemdescParam[i].tdesc, &pt, 0);
            pf = fd->lprgelemdescParam[i].paramdesc.wParamFlags;
        }
        const JValue *j = i < nargs ? args->items[i] : NULL;
        const char *explicit_out = j && j->kind == J_OBJECT ? jget_str(j, "$out") : NULL;
        HRESULT ch = S_OK;
        if (explicit_out) {
            PType ot = {0};
            if (!vt_from_name(explicit_out, &ot.vt)) {
                ch = conv_fail(&cv, DISP_E_BADVARTYPE, "unknown $out type '%s'", explicit_out);
            } else {
                ot.is_interface = ot.vt == VT_DISPATCH || ot.vt == VT_UNKNOWN;
                ch = make_byref(&a[i], jget(j, "v"), &ot, &cv);
            }
        } else if (have && (pt.byref || (pf & PARAMFLAG_FOUT)) && !(j && is_special(j))) {
            ch = make_byref(&a[i], j, &pt, &cv);
        } else if (!j) {
            V_VT(&a[i].arg) = VT_ERROR;
            V_ERROR(&a[i].arg) = DISP_E_PARAMNOTFOUND;
        } else {
            ch = json_variant(j, have ? &pt : NULL, &a[i].arg, &cv, 0);
        }
        if (FAILED(ch)) {
            BSTR pn[64] = {0};
            UINT got = 0;
            put_param_names(NULL, info, fd ? fd->memid : 0, declared < 63 ? declared : 63, pn, &got);
            send_error(id, "bad_argument", ch, "argument %u%s%ls%s of %s: %s", i + 1,
                       i + 1 < got && pn[i + 1] ? " (" : "", i + 1 < got && pn[i + 1] ? pn[i + 1] : L"",
                       i + 1 < got && pn[i + 1] ? ")" : "", name_utf8, why.data ? why.data : "conversion failed");
            for (UINT n = 0; n < got; ++n) SysFreeString(pn[n]);
            args_free(a, total);
            sb_free(&why);
            free(name);
            return;
        }
    }
    sb_free(&why);

    VARIANT *rg = xcalloc(total ? total : 1, sizeof(VARIANT));
    for (UINT i = 0; i < total; ++i) rg[total - 1 - i] = a[i].arg;
    DISPID named = DISPID_PROPERTYPUT;
    DISPPARAMS dp = {rg, NULL, total, 0};
    int put = (flags & (DISPATCH_PROPERTYPUT | DISPATCH_PROPERTYPUTREF)) != 0;
    if (put) {
        dp.rgdispidNamedArgs = &named;
        dp.cNamedArgs = 1;
    }
    VARIANT result;
    VariantInit(&result);
    EXCEPINFO ei;
    UINT argerr = 0;
    ULONGLONG started = GetTickCount64();
    hr = invoke_with_retry(h->disp, dispid, flags, &dp, put ? NULL : &result, &ei, &argerr,
                           retry_ms < 0 ? 0 : (DWORD)retry_ms);
    ULONGLONG elapsed = GetTickCount64() - started;
    free(rg);

    if (FAILED(hr)) {
        if (ei.pfnDeferredFillIn) ei.pfnDeferredFillIn(&ei);
        StrBuf b = {0};
        const char *code = hr == DISP_E_EXCEPTION ? "com_exception" :
                           hr == DISP_E_TYPEMISMATCH || hr == DISP_E_PARAMNOTFOUND ? "bad_argument" :
                           hr == DISP_E_BADPARAMCOUNT ? "bad_argument_count" :
                           hr == DISP_E_MEMBERNOTFOUND ? "member_not_found" :
                           hr == RPC_E_DISCONNECTED || hr == (HRESULT)0x800706BA ? "disconnected" :
                           hr == RPC_E_CALL_REJECTED || hr == RPC_E_SERVERCALL_RETRYLATER ? "busy" : "com_error";
        StrBuf message = {0};
        sb_fmt(&message, "%ls.%s failed", type_label(owner ? owner : type), name_utf8);
        error_begin(&b, id, code, hr, message.data);
        sb_free(&message);
        if (hr == DISP_E_EXCEPTION) {
            if (ei.bstrDescription) {
                sb_cstr(&b, ",\"detail\":");
                sb_json_bstr(&b, ei.bstrDescription);
            }
            if (ei.bstrSource) {
                sb_cstr(&b, ",\"source\":");
                sb_json_bstr(&b, ei.bstrSource);
            }
            if (ei.scode) sb_fmt(&b, ",\"scode\":\"0x%08lX\"", (unsigned long)ei.scode);
            if (ei.wCode) sb_fmt(&b, ",\"wcode\":%u", ei.wCode);
        }
        if ((hr == DISP_E_TYPEMISMATCH || hr == DISP_E_PARAMNOTFOUND) && argerr < total)
            sb_fmt(&b, ",\"argument\":%u", total - argerr);
        sb_fmt(&b, ",\"kind\":\"%s\",\"elapsed_ms\":%llu", kind_name, (unsigned long long)elapsed);
        error_end(&b);
        SysFreeString(ei.bstrDescription);
        SysFreeString(ei.bstrSource);
        SysFreeString(ei.bstrHelpFile);
        args_free(a, total);
        free(name);
        return;
    }
    SysFreeString(ei.bstrDescription);
    SysFreeString(ei.bstrSource);
    SysFreeString(ei.bstrHelpFile);

    OutCtx ctx = {1, max_elements > 0 ? (size_t)max_elements : (size_t)200000, 0};
    PType result_type = {0};
    int have_result_type = 0;
    if (fd && !put) {
        resolve_ptype(info, &fd->elemdescFunc.tdesc, &result_type, 0);
        have_result_type = 1;
    } else if (vd && !put) {
        resolve_ptype(info, &vd->elemdescVar.tdesc, &result_type, 0);
        have_result_type = 1;
    }
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_cstr(&b, "{\"value\":");
    if (put) sb_cstr(&b, "null");
    else variant_json(&b, &result, have_result_type ? &result_type : NULL, &ctx, 0);
    VariantClear(&result);

    int outs = 0;
    for (UINT i = 0; i < total; ++i) outs += a[i].byref;
    if (outs) {
        BSTR pn[64] = {0};
        UINT got = 0;
        if (fd) put_param_names(NULL, info, fd->memid, declared < 63 ? declared : 63, pn, &got);
        sb_cstr(&b, ",\"out\":[");
        int first = 1;
        for (UINT i = 0; i < total; ++i) {
            if (!a[i].byref) continue;
            if (!first) sb_char(&b, ',');
            first = 0;
            sb_fmt(&b, "{\"index\":%u,\"name\":", i);
            if (i + 1 < got && pn[i + 1]) sb_json_bstr(&b, pn[i + 1]);
            else sb_cstr(&b, "null");
            sb_cstr(&b, ",\"value\":");
            ctx.eager_types = 1;
            variant_json(&b, &a[i].store, &a[i].type, &ctx, 0);
            sb_char(&b, '}');
        }
        sb_char(&b, ']');
        for (UINT n = 0; n < got; ++n) SysFreeString(pn[n]);
    }
    sb_cstr(&b, ",\"member\":");
    sb_json_wide(&b, m && m->name && *m->name ? m->name : name, -1);
    sb_fmt(&b, ",\"kind\":\"%s\"", kind_name);
    if (owner && owner->name) {
        sb_cstr(&b, ",\"interface\":");
        sb_json_wide(&b, owner->name, -1);
    }
    if (ctx.truncated) sb_cstr(&b, ",\"truncated\":true");
    sb_fmt(&b, ",\"elapsed_ms\":%llu}", (unsigned long long)elapsed);
    ok_end(&b);
    args_free(a, total);
    free(name);
}

/* ------------------------------------------------------------------------ */
/* Type descriptions                                                        */
/* ------------------------------------------------------------------------ */

static void put_param_flags(StrBuf *b, USHORT pf)
{
    int first = 1;
    sb_char(b, '[');
#define FLAG(bit, text) if (pf & (bit)) { if (!first) sb_char(b, ','); sb_cstr(b, "\"" text "\""); first = 0; }
    FLAG(PARAMFLAG_FIN, "in")
    FLAG(PARAMFLAG_FOUT, "out")
    FLAG(PARAMFLAG_FRETVAL, "retval")
    FLAG(PARAMFLAG_FOPT, "optional")
    FLAG(PARAMFLAG_FLCID, "lcid")
#undef FLAG
    sb_char(b, ']');
}

static void put_member(StrBuf *b, TypeEntry *t, Member *m, int with_doc)
{
    sb_cstr(b, "{\"name\":");
    sb_json_wide(b, m->name, -1);
    sb_fmt(b, ",\"dispid\":%ld,\"kinds\":[", (long)m->memid);
    int first = 1;
    for (int k = 0; k < K_COUNT; ++k) {
        if (!m->fd[k]) continue;
        if (!first) sb_char(b, ',');
        sb_fmt(b, "\"%s\"", k_kind_names[k]);
        first = 0;
    }
    if (m->vd) {
        if (!first) sb_char(b, ',');
        sb_cstr(b, "\"get\",\"put\"");
    }
    sb_char(b, ']');
    FUNCDESC *sig = m->fd[K_FUNC] ? m->fd[K_FUNC] : m->fd[K_GET] ? m->fd[K_GET] :
                    m->fd[K_PUT] ? m->fd[K_PUT] : m->fd[K_PUTREF];
    if (sig) {
        sb_cstr(b, ",\"returns\":");
        if (sig->invkind & (INVOKE_PROPERTYPUT | INVOKE_PROPERTYPUTREF)) sb_cstr(b, "\"void\"");
        else put_typedesc(b, t->info, &sig->elemdescFunc.tdesc);
        BSTR names[65] = {0};
        UINT got = 0;
        UINT count = (UINT)sig->cParams < 64 ? (UINT)sig->cParams : 64;
        ITypeInfo_GetNames(t->info, sig->memid, names, count + 1, &got);
        sb_cstr(b, ",\"params\":[");
        for (UINT i = 0; i < count; ++i) {
            ELEMDESC *e = &sig->lprgelemdescParam[i];
            if (i) sb_char(b, ',');
            sb_cstr(b, "{\"name\":");
            if (i + 1 < got && names[i + 1]) sb_json_bstr(b, names[i + 1]);
            else sb_cstr(b, (sig->invkind & (INVOKE_PROPERTYPUT | INVOKE_PROPERTYPUTREF)) ? "\"value\"" : "null");
            sb_cstr(b, ",\"type\":");
            put_typedesc(b, t->info, &e->tdesc);
            USHORT pf = e->paramdesc.wParamFlags;
            if (pf) {
                sb_cstr(b, ",\"flags\":");
                put_param_flags(b, pf);
            }
            if ((pf & PARAMFLAG_FHASDEFAULT) && e->paramdesc.pparamdescex) {
                OutCtx ctx = {0, 64, 0};
                sb_cstr(b, ",\"default\":");
                variant_json(b, &e->paramdesc.pparamdescex->varDefaultValue, NULL, &ctx, 0);
            }
            sb_char(b, '}');
        }
        sb_char(b, ']');
        for (UINT i = 0; i < got; ++i) SysFreeString(names[i]);
        if (sig->wFuncFlags & FUNCFLAG_FHIDDEN) sb_cstr(b, ",\"hidden\":true");
    } else if (m->vd) {
        sb_cstr(b, ",\"returns\":");
        put_typedesc(b, t->info, &m->vd->elemdescVar.tdesc);
        sb_cstr(b, ",\"params\":[]");
    }
    if (with_doc) {
        BSTR doc = NULL;
        ITypeInfo_GetDocumentation(t->info, m->memid, NULL, &doc, NULL, NULL);
        if (doc && *doc) {
            sb_cstr(b, ",\"doc\":");
            sb_json_bstr(b, doc);
        }
        SysFreeString(doc);
    }
    sb_char(b, '}');
}

static const char *typekind_text(TYPEKIND kind)
{
    switch (kind) {
    case TKIND_ENUM: return "enum";
    case TKIND_RECORD: return "record";
    case TKIND_MODULE: return "module";
    case TKIND_INTERFACE: return "interface";
    case TKIND_DISPATCH: return "dispatch";
    case TKIND_COCLASS: return "coclass";
    case TKIND_ALIAS: return "alias";
    case TKIND_UNION: return "union";
    default: return "unknown";
    }
}

static int name_matches(const WCHAR *name, const WCHAR *filter)
{
    if (!filter || !*filter) return 1;
    size_t n = wcslen(name), f = wcslen(filter);
    for (size_t i = 0; i + f <= n; ++i)
        if (!_wcsnicmp(name + i, filter, f)) return 1;
    return 0;
}

static void put_type(StrBuf *b, TypeEntry *t, const WCHAR *filter, int with_doc)
{
    TYPEATTR *attr = NULL;
    ITypeInfo_GetTypeAttr(t->info, &attr);
    sb_cstr(b, "{\"name\":");
    sb_json_wide(b, t->name, -1);
    sb_fmt(b, ",\"kind\":\"%s\",\"guid\":", typekind_text(t->kind));
    sb_guid(b, &t->guid);
    if (attr && (attr->wTypeFlags & TYPEFLAG_FDUAL)) sb_cstr(b, ",\"dual\":true");
    if (attr && (attr->wTypeFlags & TYPEFLAG_FHIDDEN)) sb_cstr(b, ",\"hidden\":true");
    if (!t->local) sb_cstr(b, ",\"remote_typeinfo\":true");
    if (with_doc) {
        BSTR doc = NULL;
        ITypeInfo_GetDocumentation(t->info, MEMBERID_NIL, NULL, &doc, NULL, NULL);
        if (doc && *doc) {
            sb_cstr(b, ",\"doc\":");
            sb_json_bstr(b, doc);
        }
        SysFreeString(doc);
    }
    if (attr && (t->kind == TKIND_ENUM || t->kind == TKIND_MODULE)) {
        sb_cstr(b, ",\"values\":[");
        int first = 1;
        for (UINT i = 0; i < attr->cVars; ++i) {
            VARDESC *vd = NULL;
            if (FAILED(ITypeInfo_GetVarDesc(t->info, i, &vd)) || !vd) continue;
            BSTR name = NULL;
            ITypeInfo_GetDocumentation(t->info, vd->memid, &name, NULL, NULL, NULL);
            if (name && name_matches(name, filter) && vd->varkind == VAR_CONST && vd->lpvarValue) {
                OutCtx ctx = {0, 16, 0};
                if (!first) sb_char(b, ',');
                first = 0;
                sb_cstr(b, "{\"name\":");
                sb_json_bstr(b, name);
                sb_cstr(b, ",\"value\":");
                variant_json(b, vd->lpvarValue, NULL, &ctx, 0);
                sb_char(b, '}');
            }
            SysFreeString(name);
            ITypeInfo_ReleaseVarDesc(t->info, vd);
        }
        sb_char(b, ']');
    }
    if (t->kind == TKIND_DISPATCH || t->kind == TKIND_INTERFACE) {
        type_load_members(t);
        sb_cstr(b, ",\"members\":[");
        int first = 1;
        for (size_t i = 0; i < t->member_count; ++i) {
            if (!name_matches(t->members[i].name, filter)) continue;
            if (!first) sb_char(b, ',');
            first = 0;
            put_member(b, t, &t->members[i], with_doc);
        }
        sb_char(b, ']');
    }
    if (attr && t->kind == TKIND_COCLASS) {
        sb_cstr(b, ",\"implements\":[");
        for (UINT i = 0; i < attr->cImplTypes; ++i) {
            HREFTYPE ref;
            ITypeInfo *ti = NULL;
            BSTR name = NULL;
            if (SUCCEEDED(ITypeInfo_GetRefTypeOfImplType(t->info, i, &ref)) &&
                SUCCEEDED(ITypeInfo_GetRefTypeInfo(t->info, ref, &ti)) && ti) {
                ITypeInfo_GetDocumentation(ti, MEMBERID_NIL, &name, NULL, NULL, NULL);
                ITypeInfo_Release(ti);
            }
            if (i) sb_char(b, ',');
            sb_json_bstr(b, name);
            SysFreeString(name);
        }
        sb_char(b, ']');
    }
    if (attr && t->kind == TKIND_ALIAS) {
        sb_cstr(b, ",\"alias_of\":");
        put_typedesc(b, t->info, &attr->tdescAlias);
    }
    if (attr && (t->kind == TKIND_RECORD || t->kind == TKIND_UNION)) {
        sb_cstr(b, ",\"fields\":[");
        for (UINT i = 0; i < attr->cVars; ++i) {
            VARDESC *vd = NULL;
            if (FAILED(ITypeInfo_GetVarDesc(t->info, i, &vd)) || !vd) continue;
            BSTR name = NULL;
            ITypeInfo_GetDocumentation(t->info, vd->memid, &name, NULL, NULL, NULL);
            if (i) sb_char(b, ',');
            sb_cstr(b, "{\"name\":");
            sb_json_bstr(b, name);
            sb_cstr(b, ",\"type\":");
            put_typedesc(b, t->info, &vd->elemdescVar.tdesc);
            sb_char(b, '}');
            SysFreeString(name);
            ITypeInfo_ReleaseVarDesc(t->info, vd);
        }
        sb_char(b, ']');
    }
    if (attr) ITypeInfo_ReleaseTypeAttr(t->info, attr);
    sb_char(b, '}');
}

static void op_describe(const JValue *req, const JValue *id)
{
    long long hid = 0;
    const char *type_name = jget_str(req, "type");
    const char *filter_utf8 = jget_str(req, "filter");
    int with_doc = jget_bool(req, "docs", 1);
    WCHAR *filter = filter_utf8 ? utf8_to_wide(filter_utf8, strlen(filter_utf8)) : NULL;
    TypeEntry *t = NULL;
    TypeEntry *list[MAX_HANDLE_IFACES + 1];
    int list_count = 0;
    if (jget_int(req, "h", &hid)) {
        Handle *h = handle_get(hid);
        if (!h) {
            send_error(id, "invalid_handle", 0, "object handle %lld is not valid", hid);
            free(filter);
            return;
        }
        t = handle_type(h);
        if (!t) {
            send_error(id, "no_type_info", 0, "the object does not provide type information");
            free(filter);
            return;
        }
        list[list_count++] = t;
        for (int i = 0; i < h->iface_count; ++i)
            if (h->ifaces[i] != t) list[list_count++] = h->ifaces[i];
    } else if (type_name) {
        WCHAR *wide = utf8_to_wide(type_name, strlen(type_name));
        t = find_type_by_name(wide);
        free(wide);
        if (!t) {
            send_error(id, "type_not_found", 0, "type '%s' is not in the loaded SOLIDWORKS type libraries", type_name);
            free(filter);
            return;
        }
    } else {
        send_error(id, "bad_request", 0, "describe needs 'h' or 'type'");
        free(filter);
        return;
    }
    StrBuf b = {0};
    ok_begin(&b, id);
    if (list_count) {
        /* An object answers for every interface it implements. */
        sb_cstr(&b, "{\"type\":");
        sb_json_wide(&b, t->name, -1);
        sb_cstr(&b, ",\"interfaces\":[");
        for (int i = 0; i < list_count; ++i) {
            if (i) sb_char(&b, ',');
            put_type(&b, list[i], filter, with_doc);
        }
        sb_cstr(&b, "]}");
    } else {
        put_type(&b, t, filter, with_doc);
    }
    ok_end(&b);
    free(filter);
}

static void op_dump_typelib(const JValue *req, const JValue *id)
{
    const char *path_utf8 = jget_str(req, "path");
    const char *out_utf8 = jget_str(req, "out");
    if (!path_utf8 || !out_utf8) {
        send_error(id, "bad_request", 0, "dump_typelib needs 'path' and 'out'");
        return;
    }
    WCHAR *path = utf8_to_wide(path_utf8, strlen(path_utf8));
    WCHAR *out = utf8_to_wide(out_utf8, strlen(out_utf8));
    ITypeLib *tl = NULL;
    HRESULT hr = LoadTypeLibEx(path, REGKIND_NONE, &tl);
    if (FAILED(hr) || !tl) {
        send_error(id, "typelib_error", hr, "cannot load type library %s", path_utf8);
        free(path);
        free(out);
        return;
    }
    StrBuf b = {0};
    BSTR name = NULL, doc = NULL;
    ITypeLib_GetDocumentation(tl, -1, &name, &doc, NULL, NULL);
    TLIBATTR *la = NULL;
    sb_cstr(&b, "{\"name\":");
    sb_json_bstr(&b, name);
    sb_cstr(&b, ",\"doc\":");
    sb_json_bstr(&b, doc);
    if (SUCCEEDED(ITypeLib_GetLibAttr(tl, &la)) && la) {
        sb_cstr(&b, ",\"guid\":");
        sb_guid(&b, &la->guid);
        sb_fmt(&b, ",\"version\":\"%u.%u\"", la->wMajorVerNum, la->wMinorVerNum);
        ITypeLib_ReleaseTLibAttr(tl, la);
    }
    SysFreeString(name);
    SysFreeString(doc);
    sb_cstr(&b, ",\"types\":[");
    UINT count = ITypeLib_GetTypeInfoCount(tl);
    UINT written = 0;
    for (UINT i = 0; i < count; ++i) {
        ITypeInfo *ti = NULL;
        if (FAILED(ITypeLib_GetTypeInfo(tl, i, &ti)) || !ti) continue;
        ITypeInfo *view = dispatch_view(ti);
        TYPEATTR *attr = NULL;
        if (SUCCEEDED(ITypeInfo_GetTypeAttr(view, &attr)) && attr) {
            GUID guid = attr->guid;
            ITypeInfo_ReleaseTypeAttr(view, attr);
            TypeEntry t = {0};
            t.guid = guid;
            t.info = view;
            t.local = 1;
            TYPEATTR *a2 = NULL;
            if (SUCCEEDED(ITypeInfo_GetTypeAttr(view, &a2)) && a2) {
                t.kind = a2->typekind;
                ITypeInfo_ReleaseTypeAttr(view, a2);
            }
            BSTR tn = NULL;
            ITypeInfo_GetDocumentation(view, MEMBERID_NIL, &tn, NULL, NULL, NULL);
            t.name = xwcsdup(tn ? tn : L"");
            SysFreeString(tn);
            if (written++) sb_char(&b, ',');
            put_type(&b, &t, NULL, 1);
            for (size_t k = 0; k < t.member_count; ++k) {
                for (int f = 0; f < K_COUNT; ++f)
                    if (t.members[k].fd[f]) ITypeInfo_ReleaseFuncDesc(view, t.members[k].fd[f]);
                if (t.members[k].vd) ITypeInfo_ReleaseVarDesc(view, t.members[k].vd);
                free(t.members[k].name);
            }
            free(t.members);
            free(t.name);
        }
        ITypeInfo_Release(view);
        ITypeInfo_Release(ti);
    }
    sb_cstr(&b, "]}");
    ITypeLib_Release(tl);

    HANDLE file = CreateFileW(out, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    BOOL ok = file != INVALID_HANDLE_VALUE;
    size_t left = b.len;
    const char *p = b.data;
    while (ok && left) {
        DWORD chunk = left > (1u << 20) ? (1u << 20) : (DWORD)left, w = 0;
        ok = WriteFile(file, p, chunk, &w, NULL) && w;
        p += w;
        left -= w;
    }
    if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    if (!ok) {
        send_error(id, "io_error", HRESULT_FROM_WIN32(GetLastError()), "cannot write %s", out_utf8);
    } else {
        StrBuf r = {0};
        ok_begin(&r, id);
        sb_fmt(&r, "{\"types\":%u,\"bytes\":%zu}", written, b.len);
        ok_end(&r);
    }
    sb_free(&b);
    free(path);
    free(out);
}

/* ------------------------------------------------------------------------ */
/* Processes and windows (reader thread; no COM)                            */
/* ------------------------------------------------------------------------ */

static DWORD find_process(const WCHAR *exe)
{
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) return 0;
    PROCESSENTRY32W entry = {.dwSize = sizeof(entry)};
    DWORD pid = 0;
    if (Process32FirstW(snapshot, &entry)) {
        do {
            if (!_wcsicmp(entry.szExeFile, exe)) {
                pid = entry.th32ProcessID;
                break;
            }
        } while (Process32NextW(snapshot, &entry));
    }
    CloseHandle(snapshot);
    return pid;
}

static DWORD solidworks_pid(void)
{
    DWORD pid = g_sw_pid;
    if (pid) {
        HANDLE process = OpenProcess(SYNCHRONIZE, FALSE, pid);
        if (process) {
            DWORD state = WaitForSingleObject(process, 0);
            CloseHandle(process);
            if (state == WAIT_TIMEOUT) return pid;
        }
    }
    return find_process(L"SLDWORKS.exe");
}

static void op_processes(const JValue *id)
{
    HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) {
        send_error(id, "win32_error", HRESULT_FROM_WIN32(GetLastError()), "cannot list processes");
        return;
    }
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_char(&b, '[');
    PROCESSENTRY32W entry = {.dwSize = sizeof(entry)};
    int first = 1;
    if (Process32FirstW(snapshot, &entry)) {
        do {
            if (!first) sb_char(&b, ',');
            first = 0;
            sb_fmt(&b, "{\"pid\":%lu,\"parent\":%lu,\"threads\":%lu,\"exe\":", (unsigned long)entry.th32ProcessID,
                   (unsigned long)entry.th32ParentProcessID, (unsigned long)entry.cntThreads);
            sb_json_wide(&b, entry.szExeFile, -1);
            sb_char(&b, '}');
        } while (Process32NextW(snapshot, &entry));
    }
    CloseHandle(snapshot);
    sb_char(&b, ']');
    ok_end(&b);
}

static void put_text(StrBuf *b, HWND window)
{
    WCHAR text[1024];
    int n = GetWindowTextW(window, text, ARRAYSIZE(text));
    sb_json_wide(b, text, n > 0 ? n : 0);
}

typedef struct {
    StrBuf *b;
    int count;
    int hidden;
} ChildCtx;

static BOOL CALLBACK child_proc(HWND window, LPARAM param)
{
    ChildCtx *c = (ChildCtx *)param;
    if (c->count >= 400) return FALSE;
    BOOL visible = IsWindowVisible(window);
    if (!visible && !c->hidden) return TRUE;
    WCHAR kind[128] = L"";
    GetClassNameW(window, kind, ARRAYSIZE(kind));
    if (c->count++) sb_char(c->b, ',');
    sb_fmt(c->b, "{\"hwnd\":%lu,\"id\":%d,\"class\":", (unsigned long)(ULONG_PTR)window, GetDlgCtrlID(window));
    sb_json_wide(c->b, kind, -1);
    sb_cstr(c->b, ",\"text\":");
    put_text(c->b, window);
    sb_fmt(c->b, ",\"visible\":%s,\"enabled\":%s}", visible ? "true" : "false",
           IsWindowEnabled(window) ? "true" : "false");
    return TRUE;
}

typedef struct {
    StrBuf *b;
    DWORD pid;
    int all, hidden, children, count;
} TopCtx;

static BOOL CALLBACK top_proc(HWND window, LPARAM param)
{
    TopCtx *c = (TopCtx *)param;
    DWORD pid = 0;
    GetWindowThreadProcessId(window, &pid);
    if (!c->all && pid != c->pid) return TRUE;
    BOOL visible = IsWindowVisible(window);
    if (!visible && !c->hidden) return TRUE;
    if (c->count >= 500) return FALSE;
    WCHAR kind[128] = L"";
    GetClassNameW(window, kind, ARRAYSIZE(kind));
    BOOL dialog = !wcscmp(kind, L"#32770");
    RECT rect = {0};
    GetWindowRect(window, &rect);
    LONG_PTR exstyle = GetWindowLongPtrW(window, GWL_EXSTYLE);
    if (c->count++) sb_char(c->b, ',');
    sb_fmt(c->b, "{\"hwnd\":%lu,\"pid\":%lu,\"class\":", (unsigned long)(ULONG_PTR)window, (unsigned long)pid);
    sb_json_wide(c->b, kind, -1);
    sb_cstr(c->b, ",\"title\":");
    put_text(c->b, window);
    sb_fmt(c->b, ",\"visible\":%s,\"enabled\":%s,\"minimized\":%s,\"topmost\":%s,\"dialog\":%s",
           visible ? "true" : "false", IsWindowEnabled(window) ? "true" : "false",
           IsIconic(window) ? "true" : "false", (exstyle & WS_EX_TOPMOST) ? "true" : "false",
           dialog ? "true" : "false");
    sb_fmt(c->b, ",\"rect\":[%ld,%ld,%ld,%ld],\"owner\":%lu", rect.left, rect.top, rect.right, rect.bottom,
           (unsigned long)(ULONG_PTR)GetWindow(window, GW_OWNER));
    if (dialog || c->children) {
        ChildCtx cc = {c->b, 0, c->hidden};
        sb_cstr(c->b, ",\"controls\":[");
        EnumChildWindows(window, child_proc, (LPARAM)&cc);
        sb_char(c->b, ']');
    }
    sb_char(c->b, '}');
    return TRUE;
}

static void op_windows(const JValue *req, const JValue *id)
{
    TopCtx c = {0};
    StrBuf b = {0};
    c.b = &b;
    c.all = jget_bool(req, "all", 0);
    c.hidden = jget_bool(req, "hidden", 0);
    c.children = jget_bool(req, "children", 0);
    c.pid = solidworks_pid();
    HWND frame = (HWND)g_sw_frame;
    ok_begin(&b, id);
    sb_fmt(&b, "{\"pid\":%lu,\"frame\":%lu", (unsigned long)c.pid, (unsigned long)(ULONG_PTR)frame);
    if (frame && IsWindow(frame)) sb_fmt(&b, ",\"frame_enabled\":%s", IsWindowEnabled(frame) ? "true" : "false");
    sb_fmt(&b, ",\"foreground\":%lu,\"windows\":[", (unsigned long)(ULONG_PTR)GetForegroundWindow());
    if (c.pid || c.all) EnumWindows(top_proc, (LPARAM)&c);
    sb_cstr(&b, "]}");
    ok_end(&b);
}

static void normalize_label(const WCHAR *in, WCHAR *out, size_t cap)
{
    size_t n = 0;
    while (*in == L' ') ++in;
    for (; *in && n + 1 < cap; ++in)
        if (*in != L'&') out[n++] = *in;
    while (n && (out[n - 1] == L' ' || out[n - 1] == L'.' || out[n - 1] == 0x2026)) --n;
    out[n] = 0;
}

typedef struct {
    const WCHAR *label;
    int control_id;
    HWND found;
} FindCtx;

static BOOL CALLBACK find_control(HWND window, LPARAM param)
{
    FindCtx *f = (FindCtx *)param;
    if (f->control_id) {
        if (GetDlgCtrlID(window) == f->control_id && IsWindowVisible(window)) {
            f->found = window;
            return FALSE;
        }
        return TRUE;
    }
    WCHAR kind[64] = L"", text[512] = L"", plain[512];
    GetClassNameW(window, kind, ARRAYSIZE(kind));
    if (_wcsicmp(kind, L"Button") || !IsWindowVisible(window)) return TRUE;
    GetWindowTextW(window, text, ARRAYSIZE(text));
    normalize_label(text, plain, ARRAYSIZE(plain));
    if (CompareStringOrdinal(plain, -1, f->label, -1, TRUE) == CSTR_EQUAL) {
        f->found = window;
        return FALSE;
    }
    return TRUE;
}

static UINT key_code(const char *name)
{
    static const struct { const char *name; UINT vk; } keys[] = {
        {"enter", VK_RETURN}, {"return", VK_RETURN}, {"escape", VK_ESCAPE}, {"esc", VK_ESCAPE},
        {"tab", VK_TAB}, {"space", VK_SPACE}, {"left", VK_LEFT}, {"right", VK_RIGHT}, {"up", VK_UP},
        {"down", VK_DOWN}, {"delete", VK_DELETE}, {"f1", VK_F1},
    };
    for (size_t i = 0; i < ARRAYSIZE(keys); ++i)
        if (!_stricmp(name, keys[i].name)) return keys[i].vk;
    if (strlen(name) == 1 && isalnum((unsigned char)name[0])) return (UINT)toupper((unsigned char)name[0]);
    return 0;
}

static void op_window_command(const JValue *req, const JValue *id)
{
    long long raw = 0;
    const char *action = jget_str(req, "action");
    if (!jget_int(req, "hwnd", &raw) || !action) {
        send_error(id, "bad_request", 0, "window_command needs 'hwnd' and 'action'");
        return;
    }
    HWND window = (HWND)(ULONG_PTR)raw;
    if (!IsWindow(window)) {
        send_error(id, "window_not_found", 0, "window %lld no longer exists", raw);
        return;
    }
    DWORD pid = 0, sw = solidworks_pid();
    GetWindowThreadProcessId(window, &pid);
    if (!jget_bool(req, "any_process", 0) && (!sw || pid != sw)) {
        send_error(id, "forbidden", 0, "window %lld does not belong to SLDWORKS.exe", raw);
        return;
    }
    StrBuf b = {0};
    if (!strcmp(action, "close")) {
        if (!PostMessageW(window, WM_CLOSE, 0, 0)) goto win32_fail;
    } else if (!strcmp(action, "click")) {
        const char *label = jget_str(req, "button");
        long long control = 0;
        jget_int(req, "control_id", &control);
        FindCtx f = {0};
        WCHAR plain[512] = L"";
        if (label) {
            WCHAR *wide = utf8_to_wide(label, strlen(label));
            normalize_label(wide, plain, ARRAYSIZE(plain));
            free(wide);
            f.label = plain;
        }
        f.control_id = (int)control;
        if (!f.label && !f.control_id) {
            send_error(id, "bad_request", 0, "click needs 'button' (label) or 'control_id'");
            return;
        }
        EnumChildWindows(window, find_control, (LPARAM)&f);
        if (!f.found) {
            send_error(id, "control_not_found", 0, "no visible button '%s' / id %lld in window %lld",
                       label ? label : "", control, raw);
            return;
        }
        if (!IsWindowEnabled(f.found)) {
            send_error(id, "control_disabled", 0, "the button is disabled");
            return;
        }
        HWND parent = GetParent(f.found);
        if (!PostMessageW(parent ? parent : window, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(f.found), BN_CLICKED),
                          (LPARAM)f.found))
            goto win32_fail;
        ok_begin(&b, id);
        sb_fmt(&b, "{\"done\":true,\"control\":%lu,\"control_id\":%d,\"text\":", (unsigned long)(ULONG_PTR)f.found,
               GetDlgCtrlID(f.found));
        put_text(&b, f.found);
        sb_char(&b, '}');
        ok_end(&b);
        return;
    } else if (!strcmp(action, "key")) {
        const char *key = jget_str(req, "key");
        UINT vk = key ? key_code(key) : 0;
        if (!vk) {
            send_error(id, "bad_request", 0, "unknown key; use enter, escape, tab, space, arrows, delete, a-z, 0-9");
            return;
        }
        UINT scan = MapVirtualKeyW(vk, MAPVK_VK_TO_VSC);
        if (!PostMessageW(window, WM_KEYDOWN, vk, 1 | (scan << 16)) ||
            !PostMessageW(window, WM_KEYUP, vk, 1 | (scan << 16) | 0xC0000000u))
            goto win32_fail;
    } else if (!strcmp(action, "activate")) {
        if (IsIconic(window)) ShowWindowAsync(window, SW_RESTORE);
        SetForegroundWindow(window);
    } else if (!strcmp(action, "minimize")) {
        ShowWindowAsync(window, SW_MINIMIZE);
    } else if (!strcmp(action, "maximize")) {
        ShowWindowAsync(window, SW_MAXIMIZE);
    } else if (!strcmp(action, "restore")) {
        ShowWindowAsync(window, SW_RESTORE);
    } else {
        send_error(id, "bad_request", 0, "action must be close, click, key, activate, minimize, maximize or restore");
        return;
    }
    ok_begin(&b, id);
    sb_cstr(&b, "{\"done\":true}");
    ok_end(&b);
    return;
win32_fail:
    send_error(id, "win32_error", HRESULT_FROM_WIN32(GetLastError()), "window command '%s' failed", action);
}

/* ------------------------------------------------------------------------ */
/* Connection                                                               */
/* ------------------------------------------------------------------------ */

static HRESULT disp_call(IDispatch *obj, const WCHAR *name, WORD flags, VARIANT *args, UINT count, VARIANT *result)
{
    DISPID id;
    LPOLESTR n = (LPOLESTR)name;
    VariantInit(result);
    HRESULT hr = IDispatch_GetIDsOfNames(obj, &IID_NULL, &n, 1, LOCALE_USER_DEFAULT, &id);
    if (FAILED(hr)) return hr;
    DISPID named = DISPID_PROPERTYPUT;
    DISPPARAMS dp = {args, NULL, count, 0};
    if (flags & (DISPATCH_PROPERTYPUT | DISPATCH_PROPERTYPUTREF)) {
        dp.rgdispidNamedArgs = &named;
        dp.cNamedArgs = 1;
    }
    EXCEPINFO ei;
    UINT argerr;
    hr = invoke_with_retry(obj, id, flags, &dp, result, &ei, &argerr, 10000);
    SysFreeString(ei.bstrDescription);
    SysFreeString(ei.bstrSource);
    SysFreeString(ei.bstrHelpFile);
    return hr;
}

static void disconnect(void)
{
    EnterCriticalSection(&g_leave_lock); /* the threads that watch the host and SOLIDWORKS do this too */
    handles_reset();
    if (g_app) IDispatch_Release(g_app);
    g_app = NULL;
    InterlockedExchange(&g_connected, 0);
    LeaveCriticalSection(&g_leave_lock);
}

/* The one window without an owner that can be maximized.  WS_THICKFRAME is no sign: a maximized window has
 * none with CADNativeUI. */
static BOOL CALLBACK find_frame(HWND window, LPARAM param)
{
    DWORD pid = 0;
    WCHAR name[8] = {0};
    (void)param;
    GetWindowThreadProcessId(window, &pid);
    if (pid != g_sw_pid || GetWindow(window, GW_OWNER) || !IsWindowVisible(window)) return TRUE;
    GetClassNameW(window, name, ARRAYSIZE(name));
    if (wcsncmp(name, L"Afx:", 4) || !(GetWindowLongW(window, GWL_STYLE) & WS_MAXIMIZEBOX)) return TRUE;
    g_sw_frame = (ULONG_PTR)window;
    return FALSE;
}

/* SOLIDWORKS closes its window first and lives on, unseen, while another program holds one of its
 * objects. So the references go as soon as the window is gone, not when the process is. */
static DWORD WINAPI watch_main(void *param)
{
    HANDLE process = param;
    int missing = 0;
    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    while (missing < 3 && WaitForSingleObject(process, 500) == WAIT_TIMEOUT) {
        if (!g_sw_frame) EnumWindows(find_frame, 0); /* connected before there was one */
        missing = g_sw_frame && !IsWindow((HWND)g_sw_frame) ? missing + 1 : 0;
    }
    StrBuf b = {0};
    sb_cstr(&b, "{\"event\":\"solidworks_exited\"}");
    emit(&b);
    sb_free(&b);
    if (missing) disconnect();
    ExitProcess(0);
    return 0;
}

/* May SOLIDWORKS be asked something now?  Not while it shows a question, works or closes: it answers in the
 * middle of that, perhaps with a document it is just destroying.  While its window is hidden nothing of it
 * is held at all; "connected" says whether to connect again. */
static void op_ready(const JValue *id)
{
    DWORD_PTR answer;
    g_sw_pid = solidworks_pid();
    if (!g_sw_frame && g_sw_pid) EnumWindows(find_frame, 0);
    HWND frame = (HWND)g_sw_frame;
    BOOL shown = frame && IsWindowVisible(frame);
    if (!shown && g_app) disconnect();
    BOOL ready = shown && IsWindowEnabled(frame) &&
                 SendMessageTimeoutW(frame, WM_NULL, 0, 0, SMTO_ABORTIFHUNG, 200, &answer);
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_fmt(&b, "{\"ready\":%s,\"connected\":%s}", ready ? "true" : "false", g_app ? "true" : "false");
    ok_end(&b);
}

static void op_connect(const JValue *req, const JValue *id)
{
    long long timeout_ms = 3000;
    jget_int(req, "timeout_ms", &timeout_ms);
    if (g_app) {
        VARIANT probe;
        HRESULT hr = disp_call(g_app, L"RevisionNumber", DISPATCH_METHOD, NULL, 0, &probe);
        VariantClear(&probe);
        if (FAILED(hr)) disconnect();
    }
    CLSID clsid;
    HRESULT hr = S_OK;
    if (!g_app) {
        hr = CLSIDFromProgID(L"SldWorks.Application", &clsid);
        if (FAILED(hr)) {
            send_error(id, "not_installed", hr, "SldWorks.Application is not registered in this prefix");
            return;
        }
        IUnknown *unknown = NULL;
        ULONGLONG deadline = GetTickCount64() + (ULONGLONG)(timeout_ms > 0 ? timeout_ms : 0);
        for (;;) {
            hr = GetActiveObject(&clsid, NULL, &unknown);
            if (SUCCEEDED(hr) || GetTickCount64() >= deadline) break;
            Sleep(250);
        }
        if (FAILED(hr) || !unknown) {
            send_error(id, "not_running", hr, "SOLIDWORKS is not running in this prefix (no active SldWorks.Application)");
            return;
        }
        hr = IUnknown_QueryInterface(unknown, &IID_IDispatch, (void **)&g_app);
        IUnknown_Release(unknown);
        if (FAILED(hr) || !g_app) {
            g_app = NULL;
            send_error(id, "com_error", hr, "SldWorks.Application does not expose IDispatch");
            return;
        }
        handles_reset();
        IDispatch_AddRef(g_app);
        if (handle_add(g_app, NULL) != APP_HANDLE) {
            send_error(id, "internal", 0, "application handle allocation failed");
            return;
        }
        InterlockedExchange(&g_connected, 1);
    }

    VARIANT value;
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_fmt(&b, "{\"app\":%d", APP_HANDLE);

    if (SUCCEEDED(disp_call(g_app, L"RevisionNumber", DISPATCH_METHOD, NULL, 0, &value)) && V_VT(&value) == VT_BSTR) {
        sb_cstr(&b, ",\"revision\":");
        sb_json_bstr(&b, V_BSTR(&value));
    }
    VariantClear(&value);
    if (SUCCEEDED(disp_call(g_app, L"StartupProcessCompleted", DISPATCH_PROPERTYGET, NULL, 0, &value)) &&
        V_VT(&value) == VT_BOOL)
        sb_fmt(&b, ",\"startup_completed\":%s", V_BOOL(&value) ? "true" : "false");
    VariantClear(&value);
    if (SUCCEEDED(disp_call(g_app, L"Visible", DISPATCH_PROPERTYGET, NULL, 0, &value)) && V_VT(&value) == VT_BOOL)
        sb_fmt(&b, ",\"visible\":%s", V_BOOL(&value) ? "true" : "false");
    VariantClear(&value);

    HWND frame = NULL;
    if (SUCCEEDED(disp_call(g_app, L"Frame", DISPATCH_METHOD | DISPATCH_PROPERTYGET, NULL, 0, &value)) &&
        V_VT(&value) == VT_DISPATCH && V_DISPATCH(&value)) {
        VARIANT hwnd;
        IDispatch *frame_object = V_DISPATCH(&value);
        if (SUCCEEDED(disp_call(frame_object, L"GetHWndx64", DISPATCH_METHOD, NULL, 0, &hwnd)) &&
            (V_VT(&hwnd) == VT_I8 || V_VT(&hwnd) == VT_I4)) {
            frame = (HWND)(ULONG_PTR)(V_VT(&hwnd) == VT_I8 ? (ULONGLONG)V_I8(&hwnd) : (ULONG)V_I4(&hwnd));
        } else {
            VariantClear(&hwnd);
            if (SUCCEEDED(disp_call(frame_object, L"GetHWnd", DISPATCH_METHOD, NULL, 0, &hwnd)) && V_VT(&hwnd) == VT_I4)
                frame = (HWND)(ULONG_PTR)(ULONG)V_I4(&hwnd);
        }
        VariantClear(&hwnd);
    }
    VariantClear(&value);
    DWORD pid = 0;
    if (frame && IsWindow(frame)) GetWindowThreadProcessId(frame, &pid);
    if (!pid) pid = find_process(L"SLDWORKS.exe");
    g_sw_frame = (ULONG_PTR)frame;
    g_sw_pid = pid;
    sb_fmt(&b, ",\"pid\":%lu,\"frame\":%lu", (unsigned long)pid, (unsigned long)(ULONG_PTR)frame);

    if (!g_sw_dir[0] && pid) {
        HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (process) {
            DWORD size = ARRAYSIZE(g_sw_dir);
            if (QueryFullProcessImageNameW(process, 0, g_sw_dir, &size)) {
                WCHAR *slash = wcsrchr(g_sw_dir, L'\\');
                if (slash) *slash = 0;
                else g_sw_dir[0] = 0;
            } else {
                g_sw_dir[0] = 0;
            }
            CloseHandle(process);
        }
    }
    const char *install_dir = jget_str(req, "install_dir");
    if (!g_sw_dir[0] && install_dir) {
        WCHAR *wide = utf8_to_wide(install_dir, strlen(install_dir));
        wcsncpy(g_sw_dir, wide, ARRAYSIZE(g_sw_dir) - 1);
        free(wide);
    }
    if (!g_sw_dir[0]) wcscpy(g_sw_dir, L"C:\\Program Files\\SOLIDWORKS");
    load_solidworks_typelibs(g_sw_dir);
    sb_cstr(&b, ",\"install_dir\":");
    sb_json_wide(&b, g_sw_dir, -1);
    sb_cstr(&b, ",\"typelibs\":[");
    for (int i = 0; i < g_typelib_count; ++i) {
        if (i) sb_char(&b, ',');
        sb_json_wide(&b, g_typelib_paths[i], -1);
    }
    sb_char(&b, ']');

    if (!g_watch_thread && pid) {
        HANDLE process = OpenProcess(SYNCHRONIZE, FALSE, pid);
        if (process) g_watch_thread = CreateThread(NULL, 0, watch_main, process, 0, NULL);
    }
    Handle *app = handle_get(APP_HANDLE);
    TypeEntry *app_type = app ? handle_type(app) : NULL;
    if (app_type) {
        sb_cstr(&b, ",\"app_type\":");
        sb_json_wide(&b, app_type->name, -1);
    }
    sb_fmt(&b, ",\"bridge\":{\"version\":\"%s\",\"arch\":\"%s\",\"pid\":%lu}}", BRIDGE_VERSION, BRIDGE_ARCH,
           (unsigned long)GetCurrentProcessId());
    ok_end(&b);
}

static void op_release(const JValue *req, const JValue *id)
{
    size_t released = 0;
    if (jis_true(req, "all")) {
        for (size_t i = APP_HANDLE + 1; i < g_handle_next; ++i) released += (size_t)handle_release((long long)i);
    } else {
        const JValue *list = jget(req, "handles");
        if (!list || list->kind != J_ARRAY) {
            send_error(id, "bad_request", 0, "release needs 'handles' (array) or 'all': true");
            return;
        }
        for (size_t i = 0; i < list->count; ++i) {
            const JValue *v = list->items[i];
            if (v->kind == J_NUMBER && v->integral && v->integer != APP_HANDLE)
                released += (size_t)handle_release(v->integer);
        }
    }
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_fmt(&b, "{\"released\":%zu,\"live\":%zu}", released, g_handle_live);
    ok_end(&b);
}

static void op_identity(const JValue *req, const JValue *id)
{
    const JValue *list = jget(req, "handles");
    if (!list || list->kind != J_ARRAY) {
        send_error(id, "bad_request", 0, "identity needs 'handles' (array)");
        return;
    }
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_char(&b, '[');
    for (size_t i = 0; i < list->count; ++i) {
        if (i) sb_char(&b, ',');
        const JValue *v = list->items[i];
        Handle *h = v->kind == J_NUMBER && v->integral ? handle_get(v->integer) : NULL;
        IUnknown *unk = NULL;
        if (h && SUCCEEDED(IDispatch_QueryInterface(h->disp, &IID_IUnknown, (void **)&unk)) && unk) {
            sb_fmt(&b, "\"%p\"", (void *)unk);
            IUnknown_Release(unk);
        } else {
            sb_cstr(&b, "null");
        }
    }
    sb_char(&b, ']');
    ok_end(&b);
}

static void op_type_of(const JValue *req, const JValue *id)
{
    long long hid = 0;
    if (!jget_int(req, "h", &hid) || !handle_get(hid)) {
        send_error(id, "invalid_handle", 0, "object handle is not valid");
        return;
    }
    Handle *h = handle_get(hid);
    TypeEntry *t = handle_type(h);
    StrBuf b = {0};
    ok_begin(&b, id);
    if (!t) {
        sb_fmt(&b, "{\"type\":null,\"hresult\":\"0x%08lX\"}", (unsigned long)h->type_hr);
    } else {
        sb_cstr(&b, "{\"type\":");
        sb_json_wide(&b, t->name, -1);
        sb_cstr(&b, ",\"guid\":");
        sb_guid(&b, &t->guid);
        sb_fmt(&b, ",\"local\":%s}", t->local ? "true" : "false");
    }
    ok_end(&b);
}

/* Members the Python proxy needs to decide between attribute access and calls. */
static void op_member(const JValue *req, const JValue *id)
{
    long long hid = 0;
    const char *name_utf8 = jget_str(req, "name");
    Handle *h = jget_int(req, "h", &hid) ? handle_get(hid) : NULL;
    if (!h || !name_utf8) {
        send_error(id, "bad_request", 0, "member needs a valid 'h' and 'name'");
        return;
    }
    WCHAR *name = utf8_to_wide(name_utf8, strlen(name_utf8));
    TypeEntry *owner = NULL;
    Member *m = handle_member_lookup(h, name, &owner);
    TypeEntry *type = handle_type(h);
    int in_type = m != NULL;
    DISPID dispid = DISPID_UNKNOWN;
    LPOLESTR names[1] = {name};
    HRESULT hr = IDispatch_GetIDsOfNames(h->disp, &IID_NULL, names, 1, LOCALE_USER_DEFAULT, &dispid);
    if (!m && SUCCEEDED(hr)) m = global_member_lookup(name, dispid, &owner);
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_fmt(&b, "{\"exists\":%s,\"in_type\":%s", SUCCEEDED(hr) || m ? "true" : "false", in_type ? "true" : "false");
    if (type) {
        sb_cstr(&b, ",\"type\":");
        sb_json_wide(&b, type->name, -1);
    }
    if (m) {
        sb_cstr(&b, ",\"member\":");
        put_member(&b, owner, m, 0);
        if (owner) {
            sb_cstr(&b, ",\"interface\":");
            sb_json_wide(&b, owner->name, -1);
        }
    }
    sb_char(&b, '}');
    ok_end(&b);
    free(name);
}

/* ------------------------------------------------------------------------ */
/* Request routing                                                          */
/* ------------------------------------------------------------------------ */

typedef struct Request {
    JValue *json;
    struct Request *next;
} Request;

static CRITICAL_SECTION g_queue_lock;
static HANDLE g_queue_event;
static Request *g_queue_head, *g_queue_tail;

static void queue_push(JValue *json)
{
    Request *r = xcalloc(1, sizeof(*r));
    r->json = json;
    EnterCriticalSection(&g_queue_lock);
    if (g_queue_tail) g_queue_tail->next = r;
    else g_queue_head = r;
    g_queue_tail = r;
    LeaveCriticalSection(&g_queue_lock);
    SetEvent(g_queue_event);
}

static Request *queue_pop(void)
{
    for (;;) {
        EnterCriticalSection(&g_queue_lock);
        Request *r = g_queue_head;
        if (r) {
            g_queue_head = r->next;
            if (!g_queue_head) g_queue_tail = NULL;
        }
        LeaveCriticalSection(&g_queue_lock);
        if (r) return r;
        WaitForSingleObject(g_queue_event, INFINITE);
    }
}

static void op_hello(const JValue *id)
{
    StrBuf b = {0};
    ok_begin(&b, id);
    sb_fmt(&b, "{\"version\":\"%s\",\"arch\":\"%s\",\"pid\":%lu,\"connected\":%s,\"solidworks_pid\":%lu}",
           BRIDGE_VERSION, BRIDGE_ARCH, (unsigned long)GetCurrentProcessId(), g_connected ? "true" : "false",
           (unsigned long)g_sw_pid);
    ok_end(&b);
}

static void handle_line(const char *line, size_t len)
{
    while (len && (line[len - 1] == '\r' || line[len - 1] == ' ' || line[len - 1] == '\t')) --len;
    if (!len) return;
    JParser ps = {line, line + len, 0, NULL};
    JValue *req = jparse_value(&ps);
    if (req) {
        jskip(&ps);
        if (ps.p != ps.end) {
            ps.error = "trailing characters after JSON value";
            jfree(req);
            req = NULL;
        }
    }
    if (!req || req->kind != J_OBJECT) {
        send_error(NULL, "bad_request", 0, "invalid JSON request: %s", ps.error ? ps.error : "expected an object");
        jfree(req);
        return;
    }
    const char *op = jget_str(req, "op");
    const JValue *id = jget(req, "id");
    if (!op) {
        send_error(id, "bad_request", 0, "missing 'op'");
        jfree(req);
        return;
    }
    if (!strcmp(op, "ping") || !strcmp(op, "hello")) op_hello(id);
    else if (!strcmp(op, "windows")) op_windows(req, id);
    else if (!strcmp(op, "window_command")) op_window_command(req, id);
    else if (!strcmp(op, "processes")) op_processes(id);
    else {
        queue_push(req);
        return;
    }
    jfree(req);
}

/* The host has closed its end. SOLIDWORKS stays open while something outside holds a reference to it, and
 * Wine does not take back the references of a process that is killed. A call that does not come back must
 * therefore not keep the main thread from releasing them: after a while this thread does it instead. */
static void leave(void)
{
    queue_push(NULL);
    if (WaitForSingleObject(g_main_done, LEAVE_MS) != WAIT_TIMEOUT) return; /* the process ends by itself */
    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    disconnect();
    ExitProcess(0);
}

static DWORD WINAPI reader_main(void *unused)
{
    (void)unused;
    HANDLE in = GetStdHandle(STD_INPUT_HANDLE);
    StrBuf pending = {0};
    size_t scanned = 0;
    static char chunk[1 << 16];
    for (;;) {
        DWORD got = 0;
        if (!ReadFile(in, chunk, sizeof(chunk), &got, NULL) || !got) break;
        sb_add(&pending, chunk, got);
        size_t start = 0;
        for (size_t i = scanned; i < pending.len; ++i) {
            if (pending.data[i] != '\n') continue;
            handle_line(pending.data + start, i - start);
            start = i + 1;
        }
        if (start) {
            memmove(pending.data, pending.data + start, pending.len - start);
            pending.len -= start;
            pending.data[pending.len] = 0;
        }
        scanned = pending.len;
    }
    if (pending.len) handle_line(pending.data, pending.len);
    sb_free(&pending);
    leave();
    return 0;
}

static int dispatch_com(JValue *req)
{
    const char *op = jget_str(req, "op");
    const JValue *id = jget(req, "id");
    if (!strcmp(op, "quit")) {
        StrBuf b = {0};
        ok_begin(&b, id);
        sb_cstr(&b, "{\"bye\":true}");
        ok_end(&b);
        return 0;
    }
    if (!strcmp(op, "connect")) op_connect(req, id);
    else if (!strcmp(op, "ready")) op_ready(id);
    else if (!strcmp(op, "dump_typelib")) op_dump_typelib(req, id);
    else if (!strcmp(op, "describe") && !jget(req, "h")) op_describe(req, id);
    else if (!g_app) send_error(id, "not_connected", 0, "not connected to SOLIDWORKS; call connect first");
    else if (!strcmp(op, "invoke")) op_invoke(req, id);
    else if (!strcmp(op, "describe")) op_describe(req, id);
    else if (!strcmp(op, "member")) op_member(req, id);
    else if (!strcmp(op, "type_of")) op_type_of(req, id);
    else if (!strcmp(op, "release")) op_release(req, id);
    else if (!strcmp(op, "identity")) op_identity(req, id);
    else if (!strcmp(op, "disconnect")) {
        disconnect();
        StrBuf b = {0};
        ok_begin(&b, id);
        sb_cstr(&b, "{\"disconnected\":true}");
        ok_end(&b);
    } else {
        send_error(id, "bad_request", 0, "unknown op '%s'", op);
    }
    return 1;
}

int wmain(int argc, WCHAR **argv)
{
    (void)argc;
    (void)argv;
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    SetProcessDPIAware();
    g_out = GetStdHandle(STD_OUTPUT_HANDLE);
    InitializeCriticalSection(&g_out_lock);
    InitializeCriticalSection(&g_queue_lock);
    InitializeCriticalSection(&g_leave_lock);
    g_queue_event = CreateEventW(NULL, FALSE, FALSE, NULL);
    g_main_done = CreateEventW(NULL, TRUE, FALSE, NULL);
    HRESULT hr = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    StrBuf b = {0};
    sb_fmt(&b, "{\"event\":\"ready\",\"version\":\"%s\",\"arch\":\"%s\",\"pid\":%lu,\"com\":\"0x%08lX\"}",
           BRIDGE_VERSION, BRIDGE_ARCH, (unsigned long)GetCurrentProcessId(), (unsigned long)hr);
    emit(&b);
    sb_free(&b);
    if (FAILED(hr)) return 2;
    HANDLE reader = CreateThread(NULL, 0, reader_main, NULL, 0, NULL);
    if (!reader) return 3;
    for (;;) {
        Request *r = queue_pop();
        JValue *req = r->json;
        free(r);
        if (!req) break;
        int keep = dispatch_com(req);
        jfree(req);
        if (!keep) break;
    }
    SetEvent(g_main_done);
    disconnect();
    CoUninitialize();
    return 0;
}
