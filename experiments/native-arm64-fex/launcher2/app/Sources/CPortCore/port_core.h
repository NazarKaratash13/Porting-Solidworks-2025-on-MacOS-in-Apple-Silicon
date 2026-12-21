// C interface of port-core (core/port-core/src/ffi.rs). One entry point keeps the ABI stable:
// every feature is a method name with JSON arguments, see core/port-core/src/api.rs.
#ifndef PORT_CORE_H
#define PORT_CORE_H

#ifdef __cplusplus
extern "C" {
#endif

/// Calls `method` with JSON `args` (may be NULL). Returns {"ok": …} or {"error": {"code", "message"}}.
/// The result is owned by the caller: free it with port_core_free. Thread-safe.
char *port_core_call(const char *method, const char *args);

void port_core_free(char *result);

/// The library version, a static string.
const char *port_core_version(void);

#ifdef __cplusplus
}
#endif

#endif
