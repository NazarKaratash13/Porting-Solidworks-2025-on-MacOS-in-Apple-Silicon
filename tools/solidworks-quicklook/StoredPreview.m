#import "StoredPreview.h"
#import <ImageIO/ImageIO.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

/* Modern stream marker and framing documented by Cameron Tacklind's cad-preview.
 * https://github.com/cinderblock/cad-preview/blob/main/src/formats/solidworks-modern.ts
 */
static const uint8_t streamMarker[] = {0x27, 0x56, 0x67, 0x96, 0x56, 0x77};
static const uint8_t pngMarker[] = {0x89, 'P', 'N', 'G', '\r', '\n', 0x1a, '\n'};
static const uint8_t compoundMarker[] = {0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1};
static const NSUInteger maxPreviewBytes = 4 * 1024 * 1024;
static const NSUInteger maxScanBytes = 128 * 1024 * 1024;

static uint32_t bigEndian32(const uint8_t *bytes)
{
    uint32_t value;
    memcpy(&value, bytes, sizeof(value));
    return CFSwapInt32BigToHost(value);
}

static uint32_t little32(const uint8_t *bytes)
{
    uint32_t value;
    memcpy(&value, bytes, sizeof(value));
    return CFSwapInt32LittleToHost(value);
}

static uint16_t little16(const uint8_t *bytes)
{
    uint16_t value;
    memcpy(&value, bytes, sizeof(value));
    return CFSwapInt16LittleToHost(value);
}

static BOOL hasImageContent(CGImageRef image)
{
    enum { side = 64, channels = 4 };
    uint8_t pixels[side * side * channels] = {0};
    CGColorSpaceRef colors = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    if (!colors) return NO;
    CGContextRef context = CGBitmapContextCreate(pixels, side, side, 8, side * channels, colors,
                                                 (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
    CGColorSpaceRelease(colors);
    if (!context) return NO;
    CGContextDrawImage(context, CGRectMake(0, 0, side, side), image);
    CGContextRelease(context);
    for (NSUInteger i = channels; i < sizeof(pixels); i += channels)
        if (memcmp(pixels, pixels + i, channels)) return YES;
    return NO;
}

static CGImageRef copyPNG(const uint8_t *bytes, NSUInteger length)
{
    if (length < 33 || memcmp(bytes, pngMarker, sizeof(pngMarker)) ||
        bigEndian32(bytes + 8) != 13 || memcmp(bytes + 12, "IHDR", 4)) return NULL;

    uint32_t width = bigEndian32(bytes + 16), height = bigEndian32(bytes + 20);
    if (!width || !height || width > 4096 || height > 4096) return NULL;

    for (NSUInteger offset = sizeof(pngMarker); length - offset >= 12;)
    {
        uint32_t chunkSize = bigEndian32(bytes + offset);
        if (chunkSize > length - offset - 12) return NULL;
        BOOL end = chunkSize == 0 && !memcmp(bytes + offset + 4, "IEND", 4);
        offset += chunkSize + 12;
        if (!end) continue;

        CFDataRef data = CFDataCreate(NULL, bytes, offset);
        if (!data) return NULL;
        CGImageSourceRef source = CGImageSourceCreateWithData(data, NULL);
        CFRelease(data);
        if (!source) return NULL;
        CGImageRef image = NULL;
        if (CGImageSourceGetStatusAtIndex(source, 0) == kCGImageStatusComplete)
            image = CGImageSourceCreateImageAtIndex(source, 0,
                (__bridge CFDictionaryRef)@{(__bridge NSString *)kCGImageSourceShouldCacheImmediately: @YES});
        CFRelease(source);
        if (image && !hasImageContent(image))
        {
            CGImageRelease(image);
            image = NULL;
        }
        return image;
    }
    return NULL;
}

/* ImageIO does not decode run-length DIBs, which older releases wrote for 8-bit previews. */
static CGImageRef copyRLE8(const uint8_t *dib, NSUInteger length, uint32_t headerSize, uint32_t colors)
{
    int32_t width = (int32_t)little32(dib + 4), height = (int32_t)little32(dib + 8);
    BOOL bottomUp = height > 0;
    if (width <= 0 || width > 4096 || height == 0 || height < -4096 || height > 4096 || !colors) return NULL;
    NSUInteger rows = (NSUInteger)(bottomUp ? height : -height), columns = (NSUInteger)width;
    NSUInteger start = headerSize + (NSUInteger)colors * 4;
    if (start > length) return NULL;

    /* RGBX in memory; pixels a run skips over stay white. */
    uint32_t palette[256] = {0};
    for (uint32_t i = 0; i < colors; ++i)
    {
        const uint8_t *bgr = dib + headerSize + 4 * i;
        palette[i] = CFSwapInt32HostToLittle(bgr[2] | (uint32_t)bgr[1] << 8 | (uint32_t)bgr[0] << 16 | 0xFFu << 24);
    }
    NSMutableData *pixels = [NSMutableData dataWithLength:columns * rows * 4];
    uint32_t *out = pixels.mutableBytes;
    memset(out, 0xff, pixels.length);
    NSUInteger x = 0, y = 0;
    const uint8_t *in = dib + start, *end = dib + length;
    while (end - in >= 2 && y < rows)
    {
        uint8_t count = in[0], value = in[1];
        in += 2;
        if (count || value >= 3)
        {
            /* An encoded run of one index, or an absolute run of `value` indices padded to 16 bits. */
            NSUInteger run = count ? count : value;
            if (!count && (NSUInteger)(end - in) < run) break;
            uint32_t *row = out + (bottomUp ? rows - 1 - y : y) * columns;
            for (NSUInteger i = 0; i < run; ++i, ++x)
                if (x < columns) row[x] = palette[count ? value : in[i]];
            if (!count) in += (run + 1) & ~(NSUInteger)1;
        }
        else if (value == 0)
        {
            x = 0;
            ++y;
        }
        else if (value == 1)
            break;
        else
        {
            if (end - in < 2) break;
            x += in[0];
            y += in[1];
            in += 2;
        }
    }

    CGDataProviderRef provider = CGDataProviderCreateWithCFData((__bridge CFDataRef)pixels);
    CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGImageRef image = provider && space
        ? CGImageCreate(columns, rows, 8, 32, columns * 4, space, (CGBitmapInfo)kCGImageAlphaNoneSkipLast, provider,
                        NULL, false, kCGRenderingIntentDefault)
        : NULL;
    CGColorSpaceRelease(space);
    CGDataProviderRelease(provider);
    return image;
}

/* The "Preview" stream is a 4-byte length and a packed DIB: give it a BMP file header for ImageIO. */
static CGImageRef copyDIB(NSData *stream)
{
    if (stream.length < 4 + 40) return NULL;
    const uint8_t *dib = (const uint8_t *)stream.bytes + 4;
    NSUInteger length = MIN((NSUInteger)little32(stream.bytes), stream.length - 4);
    uint32_t headerSize = little32(dib), compression = little32(dib + 16), colors = little32(dib + 32);
    uint16_t bits = little16(dib + 14);
    if (headerSize < 40 || headerSize > 124 || length < headerSize || colors > 256) return NULL;
    if (!colors && bits <= 8) colors = 1u << bits;
    CGImageRef image = NULL;
    if (compression == 1 && bits == 8)
        image = copyRLE8(dib, length, headerSize, colors);
    else
    {
        uint32_t pixels = 14 + headerSize + (compression == 3 && headerSize == 40 ? 12 : 0) + colors * 4;
        uint8_t file[14] = {'B', 'M'};
        uint32_t fileSize = CFSwapInt32HostToLittle((uint32_t)length + 14), offset = CFSwapInt32HostToLittle(pixels);
        memcpy(file + 2, &fileSize, 4);
        memcpy(file + 10, &offset, 4);
        NSMutableData *bitmap = [NSMutableData dataWithBytes:file length:sizeof(file)];
        [bitmap appendBytes:dib length:length];
        CGImageSourceRef source = CGImageSourceCreateWithData((__bridge CFDataRef)bitmap, NULL);
        if (!source) return NULL;
        image = CGImageSourceCreateImageAtIndex(source, 0, NULL);
        CFRelease(source);
    }
    if (image && !hasImageContent(image))
    {
        CGImageRelease(image);
        image = NULL;
    }
    return image;
}

/* A record's stream is the preview when it inflates to a PNG or, in files saved by older releases, to a
 * DIB with a 4-byte length in front (as the "Preview" stream of compound files). */
static CGImageRef copyDeflatedImage(int fd, off_t offset, BOOL *bitmap)
{
    uint8_t head[sizeof(pngMarker)];
    uint8_t input[16384], output[16384];
    ssize_t n = pread(fd, input, sizeof(input), offset);
    if (n <= 0) return NULL;
    z_stream stream = {0};
    if (inflateInit2(&stream, -MAX_WBITS) != Z_OK) return NULL;
    NSUInteger readBytes = (NSUInteger)n;
    stream.next_in = input;
    stream.avail_in = (uInt)n;
    stream.next_out = head;
    stream.avail_out = sizeof(head);
    CGImageRef image = NULL;
    BOOL png = NO, dib = NO;
    if (inflate(&stream, Z_NO_FLUSH) == Z_OK && !stream.avail_out)
    {
        uint32_t length = little32(head), header = little32(head + 4);
        png = !memcmp(head, pngMarker, sizeof(head));
        dib = (header == 40 || header == 108 || header == 124) && length > header && length <= maxPreviewBytes - 4;
    }
    if (png || dib)
    {
        NSMutableData *data = [NSMutableData dataWithBytes:head length:sizeof(head)];
        int status;
        do {
            if (!stream.avail_in)
            {
                if (readBytes == maxPreviewBytes) break;
                n = pread(fd, input, MIN(sizeof(input), maxPreviewBytes - readBytes), offset + readBytes);
                if (n <= 0) break;
                stream.next_in = input;
                stream.avail_in = (uInt)n;
                readBytes += (NSUInteger)n;
            }
            stream.next_out = output;
            stream.avail_out = sizeof(output);
            status = inflate(&stream, Z_NO_FLUSH);
            NSUInteger count = sizeof(output) - stream.avail_out;
            if (count > maxPreviewBytes - data.length) break;
            [data appendBytes:output length:count];
            if (status == Z_STREAM_END)
            {
                if (png) image = copyPNG(data.bytes, data.length);
                else if (data.length == (NSUInteger)little32(head) + 4) image = copyDIB(data);
            }
        } while (status == Z_OK);
    }
    inflateEnd(&stream);
    *bitmap = dib;
    return image;
}

static CGImageRef copyFileImage(int fd, off_t offset, off_t fileSize)
{
    NSMutableData *data = [NSMutableData dataWithLength:MIN((off_t)maxPreviewBytes, fileSize - offset)];
    ssize_t count = pread(fd, data.mutableBytes, data.length, offset);
    return count > 0 ? copyPNG(data.bytes, (NSUInteger)count) : NULL;
}

static CGImageRef scanFile(int fd, off_t size, BOOL compound, off_t start, off_t end, CGImageRef *bitmap)
{
    enum { chunkSize = 1024 * 1024 };
    const uint8_t *marker = compound ? pngMarker : streamMarker;
    NSUInteger markerLength = compound ? sizeof(pngMarker) : sizeof(streamMarker);
    NSMutableData *chunk = [NSMutableData dataWithLength:MIN((off_t)chunkSize, end - start)];
    NSUInteger records = 0;
    for (off_t offset = start; offset < end;)
    {
        ssize_t count = pread(fd, chunk.mutableBytes, MIN((off_t)chunk.length, end - offset), offset);
        if (count < (ssize_t)markerLength) break;
        const uint8_t *cursor = chunk.bytes, *limit = cursor + count;
        while (limit - cursor >= (ptrdiff_t)markerLength)
        {
            const uint8_t *match = memmem(cursor, limit - cursor, marker, markerLength);
            if (!match) break;
            if (++records > 4096) return NULL;
            off_t fileOffset = offset + (match - (const uint8_t *)chunk.bytes);
            @autoreleasepool
            {
                if (compound)
                {
                    CGImageRef image = copyFileImage(fd, fileOffset, size);
                    if (image) return image;
                }
                else
                {
                    /* +3 is the common frame observed in Parts, Assemblies and Drawings. A DIB header can
                     * match other inflated data, so a DIB is kept only until a PNG turns up. */
                    static const unsigned offsets[] = {3, 0, 1, 2, 4, 5, 6, 7};
                    for (NSUInteger i = 0; i < sizeof(offsets) / sizeof(offsets[0]); ++i)
                    {
                        BOOL dib;
                        CGImageRef image = copyDeflatedImage(fd, fileOffset + markerLength + offsets[i], &dib);
                        if (image && dib && !*bitmap) *bitmap = image;
                        else if (image && dib) CGImageRelease(image);
                        else if (image) return image;
                        if (image) break;
                    }
                }
            }
            cursor = match + markerLength;
        }
        if (offset + count == end) break;
        offset += count - (markerLength - 1);
    }
    return NULL;
}

/* SOLIDWORKS 2014 and earlier store documents as Compound File Binary (MS-CFB) files: the preview is the
 * "PreviewPNG" stream (with a "Preview" DIB in older files), and a stream's sectors need not be adjacent,
 * so it is read by following its sector chains. */
typedef struct
{
    int fd;
    off_t size;
    uint32_t sectorSize;
    NSData *fat;
} CompoundFile;

static const uint32_t lastRegularSector = 0xFFFFFFFA;

static BOOL readSector(const CompoundFile *file, uint32_t sector, uint8_t *buffer)
{
    off_t offset = ((off_t)sector + 1) * file->sectorSize;
    if (offset >= file->size) return NO;
    size_t length = (size_t)MIN((off_t)file->sectorSize, file->size - offset);
    memset(buffer + length, 0, file->sectorSize - length);
    return pread(file->fd, buffer, length, offset) == (ssize_t)length;
}

/* The bytes of a FAT chain: exactly `length` of them, or with `whole` the full chain up to `length`. */
static NSData *readChain(const CompoundFile *file, uint32_t sector, NSUInteger length, BOOL whole)
{
    const uint8_t *fat = file->fat.bytes;
    NSUInteger entries = file->fat.length / 4;
    NSMutableData *data = [NSMutableData dataWithCapacity:MIN(length, maxPreviewBytes)];
    NSMutableData *buffer = [NSMutableData dataWithLength:file->sectorSize];
    while (sector < lastRegularSector && (whole || data.length < length))
    {
        /* A whole chain longer than `length` is corrupt (or a loop); an exact read stops at `length`. */
        if (sector >= entries || (whole && data.length + file->sectorSize > length))
            return nil;
        if (!readSector(file, sector, buffer.mutableBytes)) return nil;
        [data appendData:buffer];
        sector = little32(fat + 4 * (NSUInteger)sector);
    }
    if (whole) return data;
    if (data.length < length) return nil;
    data.length = length;
    return data;
}

static NSData *readCompoundStream(int fd, off_t size, NSString *name)
{
    uint8_t header[512];
    if (size < (off_t)sizeof(header) || pread(fd, header, sizeof(header), 0) != sizeof(header)) return nil;
    uint16_t sectorShift = little16(header + 0x1e), miniShift = little16(header + 0x20);
    if ((sectorShift != 9 && sectorShift != 12) || miniShift != 6) return nil;
    CompoundFile file = {.fd = fd, .size = size, .sectorSize = 1u << sectorShift};
    uint32_t fatSectors = little32(header + 0x2c), directory = little32(header + 0x30);
    uint32_t cutoff = little32(header + 0x38), miniFatStart = little32(header + 0x3c);
    uint32_t miniFatSectors = little32(header + 0x40), difat = little32(header + 0x44);
    uint32_t difatSectors = little32(header + 0x48);
    NSUInteger perSector = file.sectorSize / 4;
    /* Writers may allocate more table sectors than they fill, but each one is a sector of the file. */
    off_t sectors = size / file.sectorSize;
    if (fatSectors > sectors || difatSectors > sectors || miniFatSectors > sectors) return nil;

    /* The FAT sectors are listed in the header and then in a chain of DIFAT sectors. */
    NSMutableData *fat = [NSMutableData dataWithLength:(NSUInteger)fatSectors * file.sectorSize];
    NSMutableData *table = [NSMutableData dataWithLength:file.sectorSize];
    uint8_t *fatBytes = fat.mutableBytes, *tableBytes = table.mutableBytes;
    uint32_t loaded = 0;
    for (NSUInteger i = 0; i < 109 && loaded < fatSectors; ++i)
        if (!readSector(&file, little32(header + 0x4c + 4 * i), fatBytes + (NSUInteger)loaded++ * file.sectorSize))
            return nil;
    for (uint32_t n = 0; n < difatSectors && loaded < fatSectors; ++n)
    {
        if (!readSector(&file, difat, tableBytes)) return nil;
        for (NSUInteger i = 0; i + 1 < perSector && loaded < fatSectors; ++i)
            if (!readSector(&file, little32(tableBytes + 4 * i), fatBytes + (NSUInteger)loaded++ * file.sectorSize))
                return nil;
        difat = little32(tableBytes + 4 * (perSector - 1));
    }
    if (loaded < fatSectors) return nil;
    file.fat = fat;

    NSData *entries = readChain(&file, directory, 16 * 1024 * 1024, YES);
    if (entries.length < 128) return nil;
    const uint8_t *root = entries.bytes, *found = NULL;
    NSData *wanted = [name dataUsingEncoding:NSUTF16LittleEndianStringEncoding];
    for (NSUInteger offset = 128; offset + 128 <= entries.length && !found; offset += 128)
    {
        const uint8_t *entry = root + offset;
        if (entry[66] == 2 && little16(entry + 64) == wanted.length + 2 && !memcmp(entry, wanted.bytes, wanted.length))
            found = entry;
    }
    if (!found || root[66] != 5) return nil;
    uint32_t start = little32(found + 116), length = little32(found + 120);
    if (!length || length > maxPreviewBytes) return nil;
    if (length >= cutoff) return readChain(&file, start, length, NO);

    /* Small streams live in 64-byte sectors of the root entry's stream, chained by the mini FAT. */
    uint32_t miniStreamLength = little32(root + 120);
    if (miniStreamLength > maxScanBytes) return nil;
    NSData *miniStream = readChain(&file, little32(root + 116), miniStreamLength, NO);
    NSData *miniFat = readChain(&file, miniFatStart, (NSUInteger)miniFatSectors * file.sectorSize, NO);
    if (!miniStream || !miniFat) return nil;
    NSMutableData *data = [NSMutableData dataWithCapacity:length];
    for (uint32_t sector = start; sector < lastRegularSector && data.length < length;)
    {
        if (sector >= miniFat.length / 4 || ((NSUInteger)sector + 1) * 64 > miniStream.length) return nil;
        [data appendBytes:(const uint8_t *)miniStream.bytes + (NSUInteger)sector * 64 length:64];
        sector = little32((const uint8_t *)miniFat.bytes + 4 * (NSUInteger)sector);
    }
    if (data.length < length) return nil;
    data.length = length;
    return data;
}

static CGImageRef copyCompoundPreview(int fd, off_t size)
{
    NSData *png = readCompoundStream(fd, size, @"PreviewPNG");
    CGImageRef image = png ? copyPNG(png.bytes, png.length) : NULL;
    if (!image)
    {
        NSData *dib = readCompoundStream(fd, size, @"Preview");
        if (dib) image = copyDIB(dib);
    }
    return image;
}

CGImageRef SWCopyStoredPreview(NSURL *url)
{
    NSString *suffix = url.pathExtension.lowercaseString;
    /* Parts, assemblies, drawings, their templates, library features, forming tools, blocks and
     * sheet formats share one container; files from SOLIDWORKS 2014 and earlier are CFB. */
    static NSArray<NSString *> *documents;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        documents = @[@"sldprt", @"sldasm", @"slddrw", @"prtdot", @"asmdot", @"drwdot",
                      @"sldlfp", @"sldftp", @"sldblk", @"slddrt"];
    });
    if (!url.isFileURL || ![documents containsObject:suffix]) return NULL;
    int fd = open(url.fileSystemRepresentation, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return NULL;
    struct stat file;
    uint8_t signature[sizeof(compoundMarker)];
    CGImageRef image = NULL;
    if (!fstat(fd, &file) && S_ISREG(file.st_mode) && pread(fd, signature, sizeof(signature), 0) == sizeof(signature))
    {
        BOOL compound = !memcmp(signature, compoundMarker, sizeof(signature));
        CGImageRef bitmap = NULL;
        if (compound) image = copyCompoundPreview(fd, file.st_size);
        if (!image) image = scanFile(fd, file.st_size, compound, 0, MIN(file.st_size, (off_t)maxScanBytes), &bitmap);
        /* Large models can keep their preview alongside trailing metadata. */
        if (!image && file.st_size > (off_t)maxScanBytes)
        {
            off_t tail = MAX((off_t)maxScanBytes - (off_t)sizeof(pngMarker),
                             file.st_size - (off_t)maxScanBytes / 4);
            image = scanFile(fd, file.st_size, compound, tail, file.st_size, &bitmap);
        }
        if (image) CGImageRelease(bitmap);
        else image = bitmap;
    }
    close(fd);
    return image;
}

CGImageRef SWCopyTrimmedImage(CGImageRef image)
{
    /* Find the content on a small copy: pixels that differ from the top-left corner's colour. */
    size_t width = CGImageGetWidth(image), height = CGImageGetHeight(image);
    size_t scale = MAX((size_t)1, MAX(width, height) / 320);
    size_t w = MAX((size_t)1, width / scale), h = MAX((size_t)1, height / scale);
    NSMutableData *buffer = [NSMutableData dataWithLength:w * h * 4];
    CGColorSpaceRef colors = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef context = colors ? CGBitmapContextCreate(buffer.mutableBytes, w, h, 8, w * 4, colors,
                                                          (CGBitmapInfo)kCGImageAlphaPremultipliedLast) : NULL;
    CGColorSpaceRelease(colors);
    if (!context) return CGImageRetain(image);
    CGContextDrawImage(context, CGRectMake(0, 0, w, h), image);
    CGContextRelease(context);

    /* The bitmap's first row is the image's top row. */
    const uint8_t *pixels = buffer.bytes, *corner = pixels;
    size_t left = w, right = 0, top = h, bottom = 0;
    for (size_t y = 0; y < h; ++y)
        for (size_t x = 0; x < w; ++x)
        {
            const uint8_t *p = pixels + (y * w + x) * 4;
            if (abs(p[0] - corner[0]) + abs(p[1] - corner[1]) + abs(p[2] - corner[2]) + abs(p[3] - corner[3]) <= 24)
                continue;
            left = MIN(left, x);
            right = MAX(right, x);
            top = MIN(top, y);
            bottom = MAX(bottom, y);
        }
    if (left > right) return CGImageRetain(image);

    /* A margin around the content, then back to full-size coordinates. */
    double margin = 0.06 * MAX(right - left + 1, bottom - top + 1);
    double x0 = MAX(0.0, (left - margin) * scale), y0 = MAX(0.0, (top - margin) * scale);
    double x1 = MIN((double)width, (right + 1 + margin) * scale), y1 = MIN((double)height, (bottom + 1 + margin) * scale);
    CGRect crop = CGRectIntegral(CGRectMake(x0, y0, x1 - x0, y1 - y0));
    if (crop.size.width >= width * 0.9 && crop.size.height >= height * 0.9) return CGImageRetain(image);
    CGImageRef trimmed = CGImageCreateWithImageInRect(image, crop);
    return trimmed ? trimmed : CGImageRetain(image);
}
