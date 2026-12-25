/* zlib's encoder as one unit with its public functions private and the rest renamed (z_...), so it can never be
 * mixed up with the zlib of macOS or of another library in the same program. */
#define NO_GZIP
#define Z_PREFIX
#define ZEXTERN static
#define ZEXPORT
#define ZLIB_INTERNAL static
#include "zutil.c"
#undef GZIP /* gzguts.h gives the name another meaning */
#include "adler32.c"
#include "trees.c"
#include "deflate.c"

/* Raw deflate of `in` in one go. Returns the length, or 0 when `out` is too small or memory ran out. */
size_t frozen_deflate(int level, int memory, const unsigned char *in, size_t length, unsigned char *out, size_t room)
{
    z_stream s = {0};
    const size_t most = 1u << 30;
    if (deflateInit2(&s, level, Z_DEFLATED, -MAX_WBITS, memory, Z_DEFAULT_STRATEGY) != Z_OK) return 0;
    size_t read = 0, written = 0;
    int status = Z_OK;
    s.next_in = (Bytef *)in;
    s.next_out = out;
    while (status == Z_OK)
    {
        if (!s.avail_in)
        {
            size_t part = length - read < most ? length - read : most;
            s.avail_in = (uInt)part;
            read += part;
        }
        size_t part = room - written < most ? room - written : most;
        s.avail_out = (uInt)part;
        if (!part) break;
        status = deflate(&s, read == length ? Z_FINISH : Z_NO_FLUSH);
        written += part - s.avail_out;
    }
    deflateEnd(&s);
    return status == Z_STREAM_END ? written : 0;
}
