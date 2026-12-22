/* SOLIDWORKS drawings (.slddrw) as vector PDF, without SOLIDWORKS. Implemented in Rust (src/ffi.rs). */
#ifndef SW_DRAWING_H
#define SW_DRAWING_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* One PDF page per sheet, at the paper size. max_sheets: 0 = all, 1 = enough for a thumbnail.
 * Returns 0: *data and *length hold the PDF, free it with sw_drawing_free;
 *         1: the file has no display data this code can draw in full (show the stored picture instead);
 *         2: the file cannot be read.
 * skipped (may be NULL) counts things of the drawing that are missing from the PDF.
 * Writes nothing to disk; may be called from any thread. */
int32_t sw_drawing_pdf(const char *path, uint32_t max_sheets, uint8_t **data, size_t *length, uint32_t *skipped);
void sw_drawing_free(uint8_t *data, size_t length);

/* A folder with fonts to use besides those of the system, e.g. drive_c/windows/Fonts of the prefix. Optional:
 * without the font of a drawing its text keeps its place and width in a similar font. */
void sw_drawing_add_fonts(const char *path);

#ifdef __cplusplus
}
#endif
#endif
