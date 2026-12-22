#import "StoredModel.h"
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <malloc/malloc.h>
#include <sys/mman.h>
#include <zlib.h>

/* A document is a sequence of records: 4 bytes, this marker, 4 bytes, then CRC, packed size, size and the
 * length of the name (32 bits each), the name with the halves of every byte swapped, and raw deflate data.
 * Some names have records in front of the real one whose data does not inflate. */
static const uint8_t recordMarker[] = {0x14, 0x00, 0x06, 0x00, 0x08, 0x00};
enum { recordHeader = 26 };
static const NSUInteger maxDocument = 1024u * 1024 * 1024, maxStream = 512u * 1024 * 1024;
static const NSUInteger maxPagedStream = 2048u * 1024 * 1024; /* of which only a part is in memory at a time */
enum { maxUses = 5 }; /* triangles to draw for each one of the limit */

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

static double littleDouble(const uint8_t *bytes)
{
    uint64_t value;
    double number;
    memcpy(&value, bytes, sizeof(value));
    value = CFSwapInt64LittleToHost(value);
    memcpy(&number, &value, sizeof(number));
    return number;
}

/* In front of the bytes; keeps them aligned as those of malloc are. */
typedef struct { size_t mapped, unused; } SWBlock;

static void *pagedAllocate(CFIndex size, CFOptionFlags hint, void *info)
{
    enum { least = 65536 };
    if (size <= 0 || (size_t)size > SIZE_MAX / 2) return NULL;
    size_t whole = (size_t)size + sizeof(SWBlock);
    SWBlock *block;
    if (whole < least)
    {
        if (!(block = malloc(whole))) return NULL;
        block->mapped = 0;
    }
    else
    {
        block = mmap(NULL, whole, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
        if (block == MAP_FAILED) return NULL;
        block->mapped = whole;
    }
    return block + 1;
}

static void pagedFree(void *bytes, void *info)
{
    SWBlock *block = (SWBlock *)bytes - 1;
    if (block->mapped) munmap(block, block->mapped);
    else free(block);
}

static void *pagedReallocate(void *bytes, CFIndex size, CFOptionFlags hint, void *info)
{
    SWBlock *block = (SWBlock *)bytes - 1;
    SWBlock *larger = pagedAllocate(size, hint, info);
    if (!larger) return NULL;
    size_t had = block->mapped ? block->mapped : malloc_size(block), whole = (--larger)->mapped;
    if (block->mapped && whole >= had)
    {
        /* Move the pages, there is no need for two copies. */
        mach_vm_address_t place = (mach_vm_address_t)larger;
        vm_prot_t now, most;
        if (mach_vm_remap(mach_task_self(), &place, had, 0, VM_FLAGS_FIXED | VM_FLAGS_OVERWRITE, mach_task_self(),
                          (mach_vm_address_t)block, FALSE, &now, &most, VM_INHERIT_DEFAULT) == KERN_SUCCESS)
        {
            larger->mapped = whole;
            munmap(block, had);
            return larger + 1;
        }
    }
    memcpy(larger + 1, bytes, MIN(had - sizeof(SWBlock), (size_t)size));
    pagedFree(bytes, info);
    return larger + 1;
}

NSMutableData *SWPagedData(void)
{
    static CFAllocatorRef pages;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        CFAllocatorContext context = {.allocate = pagedAllocate, .reallocate = pagedReallocate, .deallocate = pagedFree};
        pages = CFAllocatorCreate(NULL, &context);
    });
    return CFBridgingRelease(CFDataCreateMutable(pages, 0));
}

@interface SWMesh ()
{
@public
    NSUInteger _emptyFaces;
    NSMutableData *_points, *_directions, *_triangleIndices, *_faceList, *_outline;
}
@property (readwrite) SWColour colour;
@property (readwrite) float opacity;
@property (readwrite) simd_float3 lower, upper;
@end

@implementation SWMesh
{
    NSUInteger _dropped; /* triangles */
}
- (instancetype)init
{
    if ((self = [super init]))
    {
        _points = SWPagedData();
        _directions = SWPagedData();
        _triangleIndices = SWPagedData();
        _faceList = SWPagedData();
        _outline = SWPagedData();
        _colour = SWNoColour;
        _opacity = 1;
        _lower = simd_make_float3(INFINITY, INFINITY, INFINITY);
        _upper = -_lower;
    }
    return self;
}
- (NSData *)positions { return _points; }
- (NSData *)normals { return _directions; }
- (NSData *)indices { return _triangleIndices; }
- (NSData *)faces { return _faceList; }
- (NSData *)edges { return _outline; }
- (NSUInteger)triangles { return _dropped + _triangleIndices.length / 12; }
- (void)dropData
{
    _dropped = self.triangles;
    _points = _directions = _triangleIndices = _faceList = _outline = [NSMutableData data];
}
@end

@interface SWPlacedMesh ()
@property (readwrite) SWMesh *mesh;
@property (readwrite) simd_float4x4 transform;
@property (readwrite) SWColour colour;
@property (readwrite) float opacity;
@end

@implementation SWPlacedMesh
@end

#pragma mark - Records

/* A stream that is inflated as far as it is read. The pages in front of the reader go back to the system, so that
 * one of many hundred megabytes takes few. */
typedef struct
{
    uint8_t *bytes;
    NSUInteger size, ready, released;
    z_stream stream;
    BOOL ended, failed;
} SWPagedStream;

/* Have at least this many bytes. */
static BOOL inflateTo(SWPagedStream *in, NSUInteger place)
{
    enum { step = 1024 * 1024 };
    if (place > in->size) return NO;
    while (in->ready < place && !in->failed && !in->ended)
    {
        NSUInteger room = MIN(MAX(place - in->ready, step), in->size - in->ready);
        in->stream.next_out = in->bytes + in->ready;
        in->stream.avail_out = (uInt)room;
        int status = inflate(&in->stream, Z_NO_FLUSH);
        in->ready += room - in->stream.avail_out;
        in->ended = status == Z_STREAM_END;
        in->failed = !in->ended && (status != Z_OK || in->stream.avail_out);
    }
    return in->ready >= place;
}

/* YES if the stream was as long as its record says. */
static BOOL atEnd(SWPagedStream *in)
{
    uint8_t none;
    if (in->ready < in->size || in->failed) return NO;
    in->stream.next_out = &none;
    in->stream.avail_out = 0;
    if (!in->ended) in->ended = inflate(&in->stream, Z_NO_FLUSH) == Z_STREAM_END;
    return in->ended;
}

/* Nobody reads the bytes before this place any more; they become zero. */
static void releaseTo(SWPagedStream *in, NSUInteger place)
{
    enum { step = 4 * 1024 * 1024 };
    place -= place % step;
    if (place <= in->released) return;
    if (mmap(in->bytes + in->released, place - in->released, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON | MAP_FIXED, -1, 0) != MAP_FAILED)
        in->released = place;
}

@interface SWRecords : NSObject
{
    NSData *_file;
    NSMutableDictionary<NSString *, NSMutableArray<NSValue *> *> *_places;
}
- (instancetype)initWithFile:(NSData *)file;
- (BOOL)has:(NSString *)name;
- (NSData *)stream:(NSString *)name;
- (void)readStream:(NSString *)name with:(BOOL (^)(SWPagedStream *in))reader; /* until it returns YES */
@end

@implementation SWRecords
- (instancetype)initWithFile:(NSData *)file
{
    if (!(self = [super init])) return nil;
    _file = file;
    _places = [NSMutableDictionary dictionary];
    const uint8_t *bytes = file.bytes, *end = bytes + file.length, *cursor = bytes;
    NSUInteger count = 0;
    while (end - cursor > recordHeader && count < 200000)
    {
        const uint8_t *found = memmem(cursor, end - cursor, recordMarker, sizeof(recordMarker));
        if (!found || end - found <= recordHeader) break;
        cursor = found + 1;
        uint32_t packed = little32(found + 14), size = little32(found + 18), length = little32(found + 22);
        if (!length || length > 300 || (NSUInteger)(end - found) < recordHeader + (NSUInteger)length + packed) continue;
        char name[301];
        BOOL plain = YES;
        for (uint32_t i = 0; i < length && plain; ++i)
        {
            uint8_t c = found[recordHeader + i];
            name[i] = (char)(c << 4 | c >> 4);
            plain = (uint8_t)name[i] >= 0x20;
        }
        NSString *key = plain ? [[NSString alloc] initWithBytes:name length:length encoding:NSUTF8StringEncoding] : nil;
        if (!key) continue;
        ++count;
        struct { NSUInteger offset, packed, size; } place = {found - bytes + recordHeader + length, packed, size};
        NSValue *value = [NSValue valueWithBytes:&place objCType:@encode(typeof(place))];
        [(_places[key] ?: (_places[key] = [NSMutableArray array])) addObject:value];
    }
    return self;
}

- (BOOL)has:(NSString *)name
{
    return _places[name] != nil;
}

- (NSData *)stream:(NSString *)name
{
    for (NSValue *value in _places[name].reverseObjectEnumerator)
    {
        struct { NSUInteger offset, packed, size; } place;
        [value getValue:&place size:sizeof(place)];
        if (!place.size || place.size > maxStream) continue;
        NSMutableData *data = SWPagedData();
        data.length = place.size;
        z_stream stream = {.next_in = (uint8_t *)_file.bytes + place.offset, .avail_in = (uInt)place.packed,
                           .next_out = data.mutableBytes, .avail_out = (uInt)place.size};
        if (!data || inflateInit2(&stream, -MAX_WBITS) != Z_OK) continue;
        int status = inflate(&stream, Z_FINISH);
        inflateEnd(&stream);
        if (status == Z_STREAM_END && !stream.avail_out) return data;
    }
    return nil;
}

- (void)readStream:(NSString *)name with:(BOOL (^)(SWPagedStream *))reader
{
    for (NSValue *value in _places[name].reverseObjectEnumerator)
    {
        struct { NSUInteger offset, packed, size; } place;
        [value getValue:&place size:sizeof(place)];
        if (!place.size || place.size > maxPagedStream) continue;
        SWPagedStream in = {.size = place.size, .stream = {.next_in = (uint8_t *)_file.bytes + place.offset, .avail_in = (uInt)place.packed}};
        in.bytes = mmap(NULL, in.size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
        if (in.bytes == MAP_FAILED) continue;
        BOOL done = NO;
        if (inflateInit2(&in.stream, -MAX_WBITS) == Z_OK)
        {
            done = reader(&in);
            inflateEnd(&in.stream);
        }
        munmap(in.bytes, in.size);
        if (done) return;
    }
}
@end

#pragma mark - Colours

/* The objects in these streams are written by an MFC archive: a 16-bit tag is 0 for none, a known class
 * with the high bit for a new object, 0xffff and a name for a new object of a new class, or the number of
 * an object written before. Numbers count classes and objects alike, most of which are not looked at here:
 * an unknown number therefore is the latest colour it can be, in the order the colours were written. */
typedef struct
{
    NSUInteger place; /* of the tag, or of the colour itself in the first one */
    SWColour colour;
    float opacity;
    uint32_t number; /* 0 until something referred to it */
} SWKnownColour;

typedef struct
{
    const uint8_t *bytes;
    NSUInteger length, searched; /* for colours */
    uint16_t colourTag;          /* of a new colour; 0 until there was a second one */
    NSMutableData *known;
    NSMutableDictionary<NSNumber *, NSNumber *> *numbers; /* of those in `known` that have one: its index */
} SWColours;

static const char visualClass[] = "moVisualProperties_c";
static const uint8_t stringMark[] = {0xff, 0xfe, 0xff};
static const SWKnownColour ownersColour = {0, SWNoColour, 1, 0};

/* Past a string of the archive: ff fe ff, a length in characters, UTF-16. */
static NSUInteger endOfString(const SWColours *in, NSUInteger at, NSString **text)
{
    if (at + 4 > in->length || memcmp(in->bytes + at, stringMark, sizeof(stringMark))) return NSNotFound;
    NSUInteger characters = in->bytes[at + 3], start = at + 4;
    if (characters == 0xff)
    {
        if (start + 2 > in->length) return NSNotFound;
        characters = little16(in->bytes + start);
        start += 2;
    }
    if (start + 2 * characters > in->length) return NSNotFound;
    if (text)
        *text = [[NSString alloc] initWithBytes:in->bytes + start length:2 * characters encoding:NSUTF16LittleEndianStringEncoding];
    return start + 2 * characters;
}

static NSArray<NSString *> *stringsBetween(const SWColours *in, NSUInteger from, NSUInteger to)
{
    NSMutableArray<NSString *> *strings = [NSMutableArray array];
    while (from < to)
    {
        const uint8_t *found = memmem(in->bytes + from, to - from, stringMark, sizeof(stringMark));
        if (!found) break;
        NSString *text;
        NSUInteger next = endOfString(in, found - in->bytes, &text);
        if (next == NSNotFound) { from = found - in->bytes + 1; continue; }
        [strings addObject:text ?: @""];
        from = next;
    }
    return strings;
}

/* A new colour: 0x00BBGGRR, 0, another one, two names, then ambient, diffuse, specular, shininess,
 * transparency and emission as doubles, six numbers, a name, two numbers. Returns its end, or NSNotFound. */
static NSUInteger readColour(const SWColours *in, NSUInteger at, SWKnownColour *colour)
{
    if (at + 12 > in->length || in->bytes[at + 3] || little32(in->bytes + at + 4) || in->bytes[at + 11]) return NSNotFound;
    NSUInteger names = endOfString(in, at + 12, NULL);
    if (names != NSNotFound) names = endOfString(in, names, NULL);
    if (names == NSNotFound || names + 72 > in->length) return NSNotFound;
    for (int i = 0; i < 6; ++i)
    {
        double value = littleDouble(in->bytes + names + 8 * i);
        if (!(value >= 0 && value <= 1)) return NSNotFound;
    }
    double transparency = littleDouble(in->bytes + names + 4 * 8);
    *colour = (SWKnownColour){at, little32(in->bytes + at), (float)(1 - transparency), 0};
    NSUInteger end = endOfString(in, names + 72, NULL);
    return end == NSNotFound ? names + 72 : end + 8;
}

/* Remember the colours written before this place. */
static void findColours(SWColours *in, NSUInteger upTo)
{
    const uint8_t *bytes = in->bytes;
    while (in->searched < upTo)
    {
        const uint8_t *found = memmem(bytes + in->searched, MIN(upTo + 16, in->length) - in->searched, stringMark, sizeof(stringMark));
        if (!found) { in->searched = upTo; break; }
        NSUInteger name = found - bytes, at = name - 12;
        in->searched = name + 1;
        if (name < 14 || at >= upTo) continue;
        uint16_t tag = little16(bytes + at - 2);
        BOOL first = at >= sizeof(visualClass) - 1 && !memcmp(bytes + at - sizeof(visualClass) + 1, visualClass, sizeof(visualClass) - 1);
        if (!first && (!(tag & 0x8000) || tag == 0xffff || (in->colourTag && tag != in->colourTag))) continue;
        SWKnownColour colour;
        if (readColour(in, at, &colour) == NSNotFound) continue;
        if (!first && !in->colourTag)
        {
            /* The first colour comes right behind its class. */
            in->colourTag = tag;
            SWKnownColour *known = in->known.mutableBytes;
            if (in->known.length)
            {
                known[0].number = (tag & 0x7fff) + 1u;
                in->numbers[@(known[0].number)] = @0;
            }
        }
        [in->known appendBytes:&colour length:sizeof(colour)];
    }
}

static SWKnownColour colourWithNumber(SWColours *in, NSUInteger at, uint32_t number)
{
    findColours(in, at);
    SWKnownColour *known = in->known.mutableBytes;
    NSNumber *index = in->numbers[@(number)];
    if (index) return known[index.integerValue].place < at ? known[index.integerValue] : ownersColour;
    NSInteger low = 0, high = in->known.length / sizeof(*known);
    while (low < high)
    {
        NSInteger middle = (low + high) / 2;
        if (known[middle].place < at) low = middle + 1; else high = middle;
    }
    /* Back over those with greater numbers to the last one without, if no smaller number comes first. */
    NSInteger best = -1;
    for (NSInteger i = low - 1; i >= 0; --i)
    {
        if (known[i].number > number) best = -1;
        else if (known[i].number) break;
        else if (best < 0) best = i;
    }
    if (best < 0) return ownersColour;
    known[best].number = number;
    in->numbers[@(number)] = @(best);
    return known[best];
}

/* The colour of a face or a part in each display state: the number of states, then for each its number and
 * a colour. There is one for state -1 if nobody made another. Takes the first; NO if this is something else. */
static BOOL readStates(SWColours *in, NSUInteger at, SWKnownColour *colour)
{
    enum { maxStates = 256 };
    uint32_t numbers[maxStates]; /* of the colours written before */
    NSUInteger places[maxStates];
    uint32_t count = at + 10 <= in->length ? little32(in->bytes + at) : 0, last = 0, read = 0;
    if (!count || count > maxStates) return NO;
    *colour = ownersColour;
    BOOL complete = NO;
    for (NSUInteger next = at + 4; read < count; ++read)
    {
        uint32_t state = next + 6 <= in->length ? little32(in->bytes + next) : 0;
        BOOL valid = count == 1 && state == 0xffffffff;
        if (!valid) valid = state && state != last && state <= 0xffff;
        if (!valid)
        {
            /* Behind a whole colour some versions write more. */
            if (complete) break;
            return NO;
        }
        last = state;
        places[read] = next + 4;
        uint16_t tag = little16(in->bytes + next + 4);
        next += 6;
        complete = (tag & 0x8000) != 0;
        numbers[read] = complete ? 0 : tag;
        if (tag == 0x7fff)
        {
            /* A number too great for 16 bits. */
            numbers[read] = next + 4 <= in->length ? little32(in->bytes + next) : 0;
            if (numbers[read] < 0x7fff || numbers[read] >> 31) return NO;
            next += 4;
        }
        if (!complete) continue;
        SWKnownColour own;
        if (tag == 0xffff)
        {
            if (next + 4 + sizeof(visualClass) > in->length || memcmp(in->bytes + next + 4, visualClass, sizeof(visualClass) - 1)) return NO;
            next += 4 + sizeof(visualClass) - 1;
        }
        next = readColour(in, next, &own);
        if (next == NSNotFound) return NO;
        if (!read) *colour = own;
    }
    /* Numbers seen for the first time are those of the latest colours, so the last ones go first. */
    while (read--)
        if (numbers[read])
        {
            SWKnownColour own = colourWithNumber(in, places[read], numbers[read]);
            if (!read) *colour = own;
        }
    return YES;
}

static SWColours coloursIn(NSData *stream)
{
    return (SWColours){stream.bytes, stream.length, 0, 0, [NSMutableData data], [NSMutableDictionary dictionary]};
}

#pragma mark - Meshes

/* The outline of a face: edges that only one of its triangles has. */
static void addOutline(SWMesh *mesh, const uint32_t *indices, NSUInteger count)
{
    if (count > 60000) return;
    const float *points = mesh->_points.bytes;
    NSUInteger slots = 16;
    while (slots < count * 2) slots *= 2;
    typedef struct { uint32_t from, to, uses; } Edge;
    NSMutableData *table = SWPagedData();
    table.length = slots * sizeof(Edge);
    Edge *edges = table.mutableBytes;
    for (NSUInteger i = 0; i < count; ++i)
    {
        uint32_t from = indices[i], to = indices[i % 3 == 2 ? i - 2 : i + 1];
        /* A point where strips meet is stored more than once, so compare places. */
        const float *a = points + 3 * (NSUInteger)from, *b = points + 3 * (NSUInteger)to;
        if (memcmp(a, b, 12) > 0) { const float *c = a; a = b; b = c; }
        uint32_t words[6], hash = 2166136261u;
        memcpy(words, a, 12);
        memcpy(words + 3, b, 12);
        for (int w = 0; w < 6; ++w) hash = (hash ^ words[w]) * 16777619u, hash ^= hash >> 15;
        for (NSUInteger slot = hash & (slots - 1);; slot = (slot + 1) & (slots - 1))
        {
            Edge *edge = edges + slot;
            if (!edge->uses) { *edge = (Edge){from, to, 1}; break; }
            const float *c = points + 3 * (NSUInteger)edge->from, *d = points + 3 * (NSUInteger)edge->to;
            if ((!memcmp(a, c, 12) && !memcmp(b, d, 12)) || (!memcmp(a, d, 12) && !memcmp(b, c, 12)))
            {
                ++edge->uses;
                break;
            }
        }
    }
    for (NSUInteger i = 0; i < slots; ++i)
        if (edges[i].uses == 1) [mesh->_outline appendBytes:&edges[i].from length:8];
}

static const uint8_t stripsHeader[12] = {4, 0, 0, 0, 8, 0, 0, 0, 2}, pointsHeader[12] = {12, 0, 0, 0, 100, 0, 0, 0, 2};
enum { maxStrips = 4000000 };

/* The points in all of these strips; 0 if one is too short for a triangle. */
static uint64_t pointsInStrips(const uint8_t *strips, uint32_t count)
{
    uint64_t sum = 0;
    for (uint32_t i = 0; i < count; ++i)
    {
        uint32_t strip = little32(strips + 4 * (NSUInteger)i);
        if (strip < 3) return 0;
        sum += strip;
    }
    return sum;
}

/* A face: {4, 8, 2, strips} and the points of each strip, {12, 100, 2, points} and the points, then the
 * same for their normals; one without triangles has no strips and no points. Returns the place behind the
 * face whose first header is here, or NSNotFound if this is none. */
static NSUInteger readFaceAt(const uint8_t *bytes, NSUInteger length, NSUInteger place, SWMesh *mesh)
{
    if (place + 16 > length) return NSNotFound;
    const uint8_t *lengths = bytes + place + 16;
    uint32_t strips = little32(bytes + place + 12);
    NSUInteger points = place + 16 + 4 * (NSUInteger)strips;
    if (strips > maxStrips || points + 16 > length || memcmp(bytes + points, pointsHeader, 12)) return NSNotFound;
    uint32_t count = little32(bytes + points + 12);
    SWFace face = {(uint32_t)(mesh->_triangleIndices.length / 4), 0, SWNoColour};
    if (!strips && !count && points + 32 <= length && !memcmp(bytes + points + 16, bytes + points, 16))
    {
        [mesh->_faceList appendBytes:&face length:sizeof(face)];
        ++mesh->_emptyFaces;
        return points + 32;
    }
    NSUInteger normals = points + 16 + 12 * (NSUInteger)count;
    if (!strips || count < 3 || normals > length || pointsInStrips(lengths, strips) != count) return NSNotFound;
    simd_float3 lower = mesh.lower, upper = mesh.upper;
    for (uint32_t i = 0; i < count; ++i)
    {
        float point[3];
        memcpy(point, bytes + points + 16 + 12 * (NSUInteger)i, 12);
        simd_float3 p = simd_make_float3(point[0], point[1], point[2]);
        if (!simd_all(simd_abs(p) < 1e5f)) return NSNotFound; /* also for NaN */
        lower = simd_min(lower, p);
        upper = simd_max(upper, p);
    }

    BOOL hasNormals = normals + 16 + 12 * (NSUInteger)count <= length && !memcmp(bytes + normals, pointsHeader, 12) &&
                      little32(bytes + normals + 12) == count;
    uint32_t start = (uint32_t)(mesh->_points.length / 12);
    [mesh->_points appendBytes:bytes + points + 16 length:12 * (NSUInteger)count];
    if (hasNormals)
        [mesh->_directions appendBytes:bytes + normals + 16 length:12 * (NSUInteger)count];
    else
        [mesh->_directions increaseLengthBy:12 * (NSUInteger)count];
    face.indexCount = 3 * (count - 2 * strips);
    NSUInteger before = mesh->_triangleIndices.length;
    [mesh->_triangleIndices increaseLengthBy:4 * (NSUInteger)face.indexCount];
    uint32_t *next = (uint32_t *)((uint8_t *)mesh->_triangleIndices.mutableBytes + before);
    for (uint32_t i = 0; i < strips; ++i)
    {
        uint32_t strip = little32(lengths + 4 * (NSUInteger)i);
        for (uint32_t j = 0; j + 2 < strip; ++j)
        {
            *next++ = start + j;
            *next++ = start + j + 1 + (j & 1);
            *next++ = start + j + 2 - (j & 1);
        }
        start += strip;
    }
    [mesh->_faceList appendBytes:&face length:sizeof(face)];
    mesh.lower = lower;
    mesh.upper = upper;
    return hasNormals ? normals + 16 + 12 * (NSUInteger)count : normals;
}

/* The next face at or after `*at`; leaves `*at` behind it. */
static BOOL readFace(const uint8_t *bytes, NSUInteger length, NSUInteger *at, NSUInteger *start, SWMesh *mesh)
{
    for (NSUInteger cursor = *at; cursor + 16 < length; ++cursor)
    {
        const uint8_t *found = memmem(bytes + cursor, length - cursor, stripsHeader, sizeof(stripsHeader));
        if (!found) break;
        cursor = found - bytes;
        NSUInteger end = readFaceAt(bytes, length, cursor, mesh);
        if (end == NSNotFound) continue;
        if (start) *start = cursor;
        *at = end;
        return YES;
    }
    *at = length;
    return NO;
}

/* The outlines of all faces, once the meshes are whole. */
static void addOutlines(NSArray<SWMesh *> *meshes)
{
    dispatch_apply(meshes.count, DISPATCH_APPLY_AUTO, ^(size_t i) {
        @autoreleasepool
        {
            SWMesh *mesh = meshes[i];
            const SWFace *faces = mesh->_faceList.bytes;
            for (NSUInteger face = 0; face < mesh->_faceList.length / sizeof(*faces); ++face)
                addOutline(mesh, (const uint32_t *)mesh->_triangleIndices.bytes + faces[face].firstIndex, faces[face].indexCount);
        }
    });
}

static void colourFace(SWMesh *mesh, NSUInteger index, SWColour colour)
{
    SWFace *faces = mesh->_faceList.mutableBytes;
    if (index < mesh->_faceList.length / sizeof(*faces)) faces[index].colour = colour;
}

/* A part has its faces in Contents/DisplayLists. Behind each is what it was made by, and its colour: a
 * number that is the same for all faces, then the display states. */
static void colourFaces(SWMesh *mesh, SWColours *in, const NSRange *behind, NSUInteger count)
{
    const uint8_t *bytes = in->bytes;
    uint8_t mark[12];
    NSUInteger most = 0, tried = MIN(count, 8);
    for (NSUInteger at = behind[0].location; at + 16 < NSMaxRange(behind[0]); ++at)
    {
        uint32_t states = little32(bytes + at + 4);
        SWKnownColour colour;
        if (!states || states > 256 || (states == 1 && little32(bytes + at + 8) != 0xffffffff)) continue;
        if (!readStates(&(SWColours){bytes, in->length, 0, 0, nil, nil}, at + 4, &colour)) continue;
        NSUInteger found = 0;
        for (NSUInteger i = 0; i < tried; ++i)
            found += memmem(bytes + behind[i].location, behind[i].length, bytes + at, sizeof(mark)) != NULL;
        if (found > most)
        {
            most = found;
            memcpy(mark, bytes + at, sizeof(mark));
        }
        if (most == tried) break;
    }
    if (!most || most < tried / 2) return;
    for (NSUInteger i = 0; i < count; ++i)
    {
        const uint8_t *cursor = bytes + behind[i].location, *end = cursor + behind[i].length, *found;
        SWKnownColour colour;
        for (; cursor < end && (found = memmem(cursor, end - cursor, mark, sizeof(mark))); cursor = found + 1)
            if (readStates(in, found - bytes + 4, &colour))
            {
                colourFace(mesh, i, colour.colour);
                break;
            }
    }
}

static SWMesh *meshOfPart(NSData *stream, NSUInteger limit)
{
    SWMesh *mesh = [SWMesh new];
    SWColours colours = coloursIn(stream);
    const uint8_t *bytes = stream.bytes;
    NSUInteger length = stream.length, start;
    NSMutableData *gaps = [NSMutableData data];

    const uint8_t *own = memmem(bytes, length, visualClass, sizeof(visualClass) - 1);
    SWKnownColour colour;
    if (own && readColour(&colours, own - bytes + sizeof(visualClass) - 1, &colour) != NSNotFound)
    {
        mesh.colour = colour.colour;
        mesh.opacity = colour.opacity;
    }
    for (NSUInteger at = 0; readFace(bytes, length, &at, &start, mesh);)
    {
        if (mesh.triangles > limit) return nil;
        NSRange gap = {at, length - at}, *last = gaps.mutableBytes;
        if (gaps.length) last[gaps.length / sizeof(gap) - 1].length = start - last[gaps.length / sizeof(gap) - 1].location;
        [gaps appendBytes:&gap length:sizeof(gap)];
    }
    if (!mesh.triangles) return nil;
    colourFaces(mesh, &colours, gaps.bytes, gaps.length / sizeof(NSRange));
    return mesh;
}

#pragma mark - Assemblies

/* What FaceTessellations/Directory says about a component. */
@interface SWTessellation : NSObject
@property NSString *path, *stream;
@property uint64_t own, same;
@end

@implementation SWTessellation
@end

/* "sub-1@Assem1/part-2@sub" names the parents twice: "sub-1/part-2". */
static NSString *shortPath(NSString *path)
{
    NSMutableArray *names = [NSMutableArray array];
    for (NSString *name in [path componentsSeparatedByString:@"/"])
    {
        NSRange at = [name rangeOfString:@"@" options:NSBackwardsSearch];
        [names addObject:(at.location == NSNotFound ? name : [name substringToIndex:at.location]).lowercaseString];
    }
    return [names componentsJoinedByString:@"/"];
}

/* 32-bit 2, number of the last stream, number of entries, then for each: its number, path, 12 bytes, the
 * stamp of an entry with the same mesh, its own stamp, its stream (or ""), its place there, the number of
 * its bodies and 12 bytes for each. */
static NSArray<SWTessellation *> *tessellationsIn(NSData *directory)
{
    SWColours in = coloursIn(directory);
    if (in.length < 12) return nil;
    NSMutableArray *found = [NSMutableArray array];
    NSUInteger at = 12, count = MIN(little32(in.bytes + 8), 1000000);
    for (NSUInteger i = 0; i < count; ++i)
    {
        SWTessellation *entry = [SWTessellation new];
        NSString *path, *stream;
        NSUInteger next = at + 4 <= in.length ? endOfString(&in, at + 4, &path) : NSNotFound;
        if (next == NSNotFound || next + 28 > in.length) break;
        uint64_t same, own;
        memcpy(&same, in.bytes + next + 12, 8);
        memcpy(&own, in.bytes + next + 20, 8);
        at = endOfString(&in, next + 28, &stream);
        if (at == NSNotFound || at + 8 > in.length) break;
        at += 8 + 12 * (NSUInteger)little32(in.bytes + at + 4);
        entry.path = shortPath(path);
        entry.stream = stream;
        entry.same = same;
        entry.own = own;
        [found addObject:entry];
    }
    return found;
}

/* A component's mesh in its stream, for each of its bodies: its number, the component's stamp, the number of
 * faces, the faces. */
static SWMesh *meshWithStamp(NSData *stream, uint64_t stamp)
{
    const uint8_t *bytes = stream.bytes;
    NSUInteger length = stream.length, at = 0;
    SWMesh *mesh = [SWMesh new];
    while (at + 12 < length)
    {
        const uint8_t *found = memmem(bytes + at, length - at, &stamp, 8);
        if (!found || (at = found - bytes + 8) + 4 > length) break;
        uint32_t faces = little32(bytes + at);
        if (faces > 10000000) continue;
        for (uint32_t i = 0; i < faces && readFace(bytes, length, &at, NULL, mesh); ++i) {}
    }
    return mesh.triangles ? mesh : nil;
}

/* The colours of the parts of an assembly, in its Contents/DisplayLists:
 * {"name\nconfiguration": [part colour, opacity, face colours…]}. */
static NSDictionary<NSString *, NSArray<NSNumber *> *> *partColours(NSData *stream)
{
    static const char faceClass[] = "uoTempFaceTessData_c", partClass[] = "uoTempPartTessData_c";
    NSMutableDictionary *parts = [NSMutableDictionary dictionary];
    SWColours in = coloursIn(stream);
    const uint8_t *bytes = in.bytes, *end = bytes + in.length;
    const uint8_t *first = memmem(bytes, in.length, partClass, sizeof(partClass) - 1);
    const uint8_t *face = first ? memmem(first, end - first, faceClass, sizeof(faceClass) - 1) : NULL;
    if (!face) return parts;

    /* Parts, bodies and faces are new objects of classes numbered two apart, as each has one object before
     * the next class. The second face, or the next part, shows the numbers. */
    const uint8_t *firstFace = face + sizeof(faceClass) - 1;
    uint16_t number = 0;
    if (end - firstFace < 8) return parts;
    for (const uint8_t *scan = firstFace + 8; !number && scan < end; scan += 8)
    {
        if (!(scan = memmem(scan, end - scan, firstFace, 8))) break;
        uint16_t tag = little16(scan - 2);
        if (tag & 0x8000 && tag != 0xffff && tag > 0x8004) number = tag & 0x7fff;
    }
    for (const uint8_t *scan = firstFace + 8; !number && scan + 18 < end; ++scan)
    {
        uint16_t tag = little16(scan);
        if (tag & 0x8000 && tag < 0xfffb && little16(scan + 4) == tag + 2 && little16(scan + 8) == tag + 4 &&
            little16(scan + 2) && little16(scan + 6) && little32(scan + 10) - 1 < 256)
            number = (tag + 4) & 0x7fff;
    }
    uint8_t partTag[2] = {(uint8_t)(number - 4), (uint8_t)((number - 4) >> 8 | 0x80)};
    uint8_t bodyTag[2] = {(uint8_t)(number - 2), (uint8_t)((number - 2) >> 8 | 0x80)};
    uint8_t faceTag[2] = {(uint8_t)number, (uint8_t)(number >> 8 | 0x80)};

    const uint8_t *start = first - 6, *names = bytes;
    while (start && start < end)
    {
        /* The strings before the part: its path, "", "", its name, its configuration, where it was imported
         * from and a display state. */
        NSArray<NSString *> *strings = stringsBetween(&in, names - bytes, start - bytes);
        const uint8_t *body = start == first - 6 ? first + sizeof(partClass) - 1 : start + 2;
        const uint8_t *following = NULL;
        for (const uint8_t *scan = body; number >= 4 && scan < end; ++scan)
        {
            scan = memmem(scan, end - scan, partTag, 2);
            if (!scan || end - scan < 18) break;
            if (!memcmp(scan + 4, bodyTag, 2) && !memcmp(scan + 8, faceTag, 2) && little32(scan + 10) - 1 < 256)
            {
                following = scan;
                break;
            }
        }
        const uint8_t *limit = following ? following : end;

        NSMutableArray<NSNumber *> *colours = [NSMutableArray arrayWithObjects:@(SWNoColour), @1, nil];
        const uint8_t *states = start == first - 6 ? firstFace : start + 10; /* all in this part begin alike */
        for (const uint8_t *scan = states; scan < limit; ++scan)
        {
            scan = memmem(scan, limit - scan, states, 8);
            if (!scan) break;
            SWKnownColour colour;
            BOOL isFace = scan == firstFace || (number && !memcmp(scan - 2, faceTag, 2));
            if (!readStates(&in, scan - bytes, &colour)) colour = ownersColour;
            if (isFace)
                [colours addObject:@(colour.colour)];
            else if (colour.colour != SWNoColour)
            {
                /* Behind the faces: the colour of the part itself. */
                colours[0] = @(colour.colour);
                colours[1] = @(colour.opacity);
            }
        }
        for (NSInteger i = (NSInteger)strings.count - 4; i >= 0; --i)
        {
            if (strings[i].length || strings[i + 1].length || !strings[i + 2].length || !strings[i + 3].length) continue;
            NSString *file = i ? [strings[i - 1] componentsSeparatedByString:@"\\"].lastObject.stringByDeletingPathExtension : @"";
            NSString *key = [NSString stringWithFormat:@"%@\n%@", file.length ? file : strings[i + 2], strings[i + 3]].lowercaseString;
            if (!parts[key]) parts[key] = colours;
            break;
        }
        names = body;
        start = following;
    }
    return parts;
}

/* A part with its mesh in the Contents/DisplayLists of an assembly. */
@interface SWListedPart : NSObject
@property NSString *path; /* of the first component that shows it */
@property NSArray<NSString *> *keys; /* "name\nconfiguration", for its name and for that of its file */
@property SWMesh *mesh;
@end

@implementation SWListedPart
@end

static NSString *partKey(NSString *name, NSString *configuration)
{
    return [NSString stringWithFormat:@"%@\n%@", name, configuration].lowercaseString;
}

static BOOL isModelFile(NSString *text)
{
    NSString *kind = text.pathExtension.lowercaseString;
    return [kind isEqualToString:@"sldprt"] || [kind isEqualToString:@"sldasm"];
}

/* Each component is listed with its path, perhaps its colour, its configuration, name and file. The last one of these
 * is the owner of the mesh behind them; the paths of the other parts go to `others`. */
static SWListedPart *listedPart(NSArray<NSString *> *strings, BOOL hasMesh, NSMutableSet<NSString *> *others)
{
    SWListedPart *part = nil;
    for (NSInteger file = (NSInteger)strings.count - 1; file >= 3; --file)
    {
        if (!isModelFile(strings[file])) continue;
        NSInteger i = file - 3;
        while (i >= 0 && ![strings[i] containsString:@"@"] && !isModelFile(strings[i])) --i;
        if (i < 0 || ![strings[i] containsString:@"@"]) continue;
        NSString *path = shortPath(strings[i]);
        if (part || !hasMesh)
        {
            if ([strings[file].pathExtension.lowercaseString isEqualToString:@"sldprt"]) [others addObject:path];
            continue;
        }
        part = [SWListedPart new];
        part.path = path;
        part.keys = @[partKey(strings[file - 1], strings[file - 2]),
                      partKey([strings[file] componentsSeparatedByString:@"\\"].lastObject.stringByDeletingPathExtension, strings[file - 2])];
        part.mesh = [SWMesh new];
    }
    return part;
}

/* Behind the path of a component are a byte that is 1 if it is turned, that turn (nine doubles), three for its place, a
 * scale, a byte and ten doubles, then its own colour, if it has one: {short path: [colour, opacity]}. */
static void readComponentColours(const SWColours *in, NSUInteger from, NSUInteger to,
                                 NSMutableDictionary<NSString *, NSArray<NSNumber *> *> *colours)
{
    while (in->colourTag && from < to)
    {
        const uint8_t *found = memmem(in->bytes + from, to - from, stringMark, sizeof(stringMark));
        if (!found) break;
        NSString *path;
        NSUInteger end = endOfString(in, found - in->bytes, &path);
        from = found - in->bytes + 1;
        if (end == NSNotFound || end >= to) continue;
        from = end;
        NSUInteger tag = end + (in->bytes[end] == 1 ? 186 : 114);
        SWKnownColour colour;
        if (tag + 2 <= to && little16(in->bytes + tag) == in->colourTag && [path containsString:@"@"] &&
            readColour(in, tag + 2, &colour) != NSNotFound)
            colours[shortPath(path)] = @[@(colour.colour), @(colour.opacity)];
    }
}

/* Find what the display states of the colours in a part begin with, their number and that of the first one: they are
 * followed by two numbers and the same states again, or by a new colour. */
static BOOL findStates(const SWColours *in, NSUInteger from, NSUInteger to, uint8_t start[8])
{
    static const uint8_t only[8] = {1, 0, 0, 0, 0xff, 0xff, 0xff, 0xff};
    if (memmem(in->bytes + from, to - from, only, sizeof(only)))
    {
        memcpy(start, only, sizeof(only));
        return YES;
    }
    for (NSUInteger at = from; at + 16 < to; ++at)
    {
        uint32_t count = little32(in->bytes + at), first = little32(in->bytes + at + 4), last = 0;
        if (count < 2 || count > 256 || !first || first > 0xffff) continue;
        NSUInteger next = at + 4;
        BOOL valid = YES, whole = NO;
        for (uint32_t i = 0; i < count && valid && !whole; ++i)
        {
            valid = next + 6 <= to && little32(in->bytes + next) != last && little32(in->bytes + next) - 1 < 0xffff;
            if (!valid) break;
            last = little32(in->bytes + next);
            uint16_t tag = little16(in->bytes + next + 4);
            SWKnownColour colour;
            whole = in->colourTag && tag == in->colourTag && readColour(in, next + 6, &colour) != NSNotFound;
            next += tag == 0x7fff ? 10 : 6;
        }
        if (!valid || (!whole && (next + 16 > to || memcmp(in->bytes + next + 8, in->bytes + at, 8)))) continue;
        memcpy(start, in->bytes + at, 8);
        return YES;
    }
    return NO;
}

/* Behind the last face of a body are the display states of the body, each a uoBodyPropInfo_c that begins with its
 * colour, and behind the last body those of the part. */
static NSUInteger readBody(SWColours *in, NSUInteger from, NSUInteger to, const uint8_t states[8], SWKnownColour *colour)
{
    static const char bodyClass[] = "uoBodyPropInfo_c";
    *colour = ownersColour;
    while (from + 12 < to)
    {
        const uint8_t *found = memmem(in->bytes + from, to - from, states, 8);
        if (!found || (NSUInteger)(found - in->bytes) + 12 > to) break;
        NSUInteger at = found - in->bytes + 8;
        from = at;
        uint16_t tag = little16(in->bytes + at);
        if (!(tag & 0x8000)) continue;
        if (tag == in->colourTag) return found - in->bytes; /* already that of the part */
        at += 2;
        if (tag == 0xffff)
        {
            at += 4 + sizeof(bodyClass) - 1;
            if (at + 2 > to || memcmp(in->bytes + at - sizeof(bodyClass) + 1, bodyClass, sizeof(bodyClass) - 1)) continue;
        }
        if (at + 6 > to) break;
        uint32_t number = little16(in->bytes + at);
        if (number && number == in->colourTag)
        {
            if (readColour(in, at + 2, colour) == NSNotFound) *colour = ownersColour;
        }
        else if (number == 0x7fff)
            *colour = colourWithNumber(in, at, little32(in->bytes + at + 2));
        else if (number && !(number & 0x8000))
            *colour = colourWithNumber(in, at, number);
        return from;
    }
    return NSNotFound;
}

static void colourBody(SWMesh *mesh, NSUInteger firstFace, SWColour colour)
{
    SWFace *faces = mesh->_faceList.mutableBytes;
    for (NSUInteger i = firstFace; i < mesh->_faceList.length / sizeof(*faces); ++i)
        if (faces[i].colour == SWNoColour) faces[i].colour = colour;
}

/* Find the next face and have all of it. */
static NSUInteger nextFace(SWPagedStream *in, NSUInteger at)
{
    for (;;)
    {
        const uint8_t *found = in->ready > at ? memmem(in->bytes + at, in->ready - at, stripsHeader, sizeof(stripsHeader)) : NULL;
        if (!found)
        {
            at = MAX(at, in->ready > sizeof(stripsHeader) ? in->ready - sizeof(stripsHeader) : 0);
            if (!inflateTo(in, in->ready + 1)) return NSNotFound;
            continue;
        }
        NSUInteger place = found - in->bytes;
        at = place + 1;
        if (!inflateTo(in, place + 16)) continue;
        uint32_t strips = little32(found + 12);
        NSUInteger points = place + 16 + 4 * (NSUInteger)strips;
        if (strips > maxStrips || !inflateTo(in, points + 16) || memcmp(in->bytes + points, pointsHeader, 12)) continue;
        uint32_t count = little32(in->bytes + points + 12);
        if (pointsInStrips(found + 16, strips) != count) continue;
        /* The normals behind the points may be missing. */
        if (!inflateTo(in, points + 16 + 12 * (NSUInteger)count)) continue;
        inflateTo(in, MIN(points + 32 + 24 * (NSUInteger)count, in->size));
        return place;
    }
}

/* An assembly without FaceTessellations has the faces of its parts in Contents/DisplayLists, as a part does. Only one
 * component of those that show the same part has them. In front of the first face are the classes of the part, its
 * bodies and its faces; later ones begin with the number of the class: part, bodies, body, faces, face, two
 * numbers. Those of the last two classes are two apart. `others` gets the paths of components without a mesh of
 * their own, `ownColours` the colours of components. nil if the stream is damaged, is something else, or has more
 * than `limit` triangles in wanted parts. */
static NSArray<SWListedPart *> *listedParts(SWPagedStream *stream, NSUInteger limit, NSMutableSet<NSString *> *others,
                                            NSMutableDictionary<NSString *, NSArray<NSNumber *> *> *ownColours,
                                            BOOL (^wanted)(SWListedPart *part))
{
    static const char bodyClass[] = "uoTempBodyTessData_c", faceClass[] = "uoTempFaceTessData_c";
    enum { header = 18, margin = 4096, maxTries = 16 };
    const uint8_t *bytes = stream->bytes;
    SWColours in = coloursIn([NSData data]);
    in.bytes = bytes;
    NSMutableArray<SWListedPart *> *parts = [NSMutableArray array];
    SWListedPart *part = nil;
    SWMesh *mesh = nil;
    NSUInteger behind = 0, triangles = 0, bodies = 0, firstFace = 0, tries = 0;
    uint16_t faceTag = 0;
    uint8_t states[8];
    BOOL hasStates = NO, first = YES, last = NO;
    while (!last)
    {
        @autoreleasepool
        {
            NSUInteger place = nextFace(stream, behind);
            last = place == NSNotFound;
            NSUInteger end = last ? stream->ready : place;
            in.length = stream->ready;
            in.searched = MAX(in.searched, behind);
            findColours(&in, end);

            BOOL newBody = NO, newPart = NO;
            SWListedPart *following = nil;
            if (first)
            {
                /* 20 characters, 8 bytes; before the name ff ff, its version and length, before that the number of faces */
                if (last || place < 56 || memcmp(bytes + place - 28, faceClass, sizeof(faceClass) - 1) ||
                    memcmp(bytes + place - 56, bodyClass, sizeof(bodyClass) - 1)) return nil;
                newBody = newPart = YES;
            }
            else if (!last && place - behind >= header)
            {
                const uint8_t *tags = bytes + place - header;
                uint16_t tag = little16(tags + 8);
                if (!faceTag && tag > 0x8004 && tag != 0xffff) faceTag = tag;
                newBody = faceTag && tag == faceTag && little16(tags + 4) == faceTag - 2;
                newPart = newBody && little16(tags) & 0x8000 && little16(tags) < faceTag - 2;
            }
            if (newPart || last)
            {
                following = listedPart(stringsBetween(&in, behind, end), !last, others);
                newPart = following != nil;
                readComponentColours(&in, behind, end, ownColours);
                if (first && !newPart) return nil;
            }

            if (mesh)
            {
                /* What is behind the face before: its colour, then perhaps the end of its body and its part. */
                if (!hasStates && tries < maxTries) hasStates = findStates(&in, behind, end, states);
                ++tries;
                const uint8_t *found = hasStates ? memmem(bytes + behind, end - behind, states, sizeof(states)) : NULL;
                NSUInteger next = behind;
                SWKnownColour colour;
                if (found && readStates(&in, found - bytes, &colour))
                {
                    colourFace(mesh, mesh->_faceList.length / sizeof(SWFace) - 1, colour.colour);
                    next = found - bytes + sizeof(states);
                }
                if (hasStates && (newBody || last))
                {
                    SWKnownColour body = ownersColour, own = ownersColour;
                    next = readBody(&in, next, end, states, &body);
                    ++bodies;
                    BOOL ends = newPart || last;
                    if (ends && next != NSNotFound)
                        while ((found = memmem(bytes + next, end - next, states, sizeof(states))))
                        {
                            if (readStates(&in, found - bytes, &own)) break;
                            own = ownersColour;
                            next = found - bytes + 1;
                        }
                    if (ends && bodies == 1 && body.colour != SWNoColour) own = body;
                    else if (body.colour != SWNoColour) colourBody(mesh, firstFace, body.colour);
                    if (ends)
                    {
                        mesh.colour = own.colour;
                        mesh.opacity = own.opacity;
                    }
                }
            }
            if (newBody) firstFace = newPart ? 0 : mesh->_faceList.length / sizeof(SWFace);
            if (newPart || last)
            {
                if (part.mesh.triangles)
                {
                    triangles += part.mesh.triangles;
                    [parts addObject:part];
                }
                part = nil;
            }
            if (last) break;
            if (newPart)
            {
                mesh = following.mesh;
                if (wanted(following)) part = following;
                bodies = tries = 0;
                hasStates = NO;
            }
            first = NO;

            behind = readFaceAt(bytes, stream->ready, place, mesh);
            if (behind == NSNotFound)
            {
                /* Points that are no numbers: count it among the missing. */
                SWFace none = {(uint32_t)(mesh->_triangleIndices.length / 4), 0, SWNoColour};
                [mesh->_faceList appendBytes:&none length:sizeof(none)];
                ++mesh->_emptyFaces;
                behind = place + 16;
            }
            if (triangles + part.mesh.triangles > limit || mesh.triangles > limit) return nil;
            if (behind > margin) releaseTo(stream, behind - margin);
        }
    }
    return atEnd(stream) ? parts : nil;
}

static simd_float4x4 matrixFrom(NSString *text)
{
    NSArray<NSString *> *values = [text componentsSeparatedByString:@" "];
    if (values.count < 16) return matrix_identity_float4x4;
    simd_float4x4 matrix;
    for (int column = 0; column < 4; ++column)
        for (int row = 0; row < 4; ++row)
            matrix.columns[column][row] = values[4 * column + row].floatValue;
    return matrix;
}

/* swXmlContents/COMPINSTANCETREE: who is where. */
@interface SWTree : NSObject <NSXMLParserDelegate>
@property (readonly) NSMutableDictionary<NSString *, NSMutableArray<NSDictionary *> *> *models; /* id: its components */
@property (readonly) NSMutableDictionary<NSString *, NSArray<NSNumber *> *> *colours; /* short path: colour, opacity */
@property (readonly) NSString *root;
@end

/* What to do with a component; YES if that was all, also for those in it. */
typedef BOOL (^SWVisitor)(NSString *path, NSDictionary<NSString *, NSString *> *component, simd_float4x4 transform,
                          NSArray<NSNumber *> *colour, BOOL visible, BOOL leaf);

@implementation SWTree
{
    NSMutableArray *_current;
}

/* All components that are not suppressed. */
- (void)visit:(SWVisitor)visitor
{
    enum { maxComponents = 400000 };
    NSMutableArray *pending = [NSMutableArray array];
    if (_root)
        [pending addObject:@[_root, @"", [NSData dataWithBytes:&matrix_identity_float4x4 length:sizeof(simd_float4x4)],
                             @[@(SWNoColour), @1], @YES]];
    NSUInteger count = 0;
    for (NSUInteger next = 0; next < pending.count && count < maxComponents; ++next)
    {
        @autoreleasepool
        {
            NSArray *item = pending[next];
            pending[next] = NSNull.null;
            simd_float4x4 parent;
            [item[2] getBytes:&parent length:sizeof(parent)];
            for (NSDictionary<NSString *, NSString *> *component in _models[item[0]])
            {
                if ([component[@"swSuppressed"] isEqualToString:@"YES"]) continue;
                if (++count > maxComponents) break;
                BOOL visible = [item[4] boolValue] && ![component[@"swHidden"] isEqualToString:@"YES"];
                NSString *path = [NSString stringWithFormat:@"%@%@%@-%@", item[1], [item[1] length] ? @"/" : @"",
                                  component[@"swName"], component[@"swReferenceNumber"]].lowercaseString;
                simd_float4x4 transform = simd_mul(parent, matrixFrom(component[@"swTransform"]));
                NSArray<NSNumber *> *colour = [item[3][0] unsignedIntValue] != SWNoColour ? item[3] : _colours[path] ?: item[3];
                NSString *model = component[@"swModelRef"];
                /* A component inside itself would be endless. */
                BOOL leaf = !model || !_models[model].count || [path componentsSeparatedByString:@"/"].count >= 32;
                if (!visitor(path, component, transform, colour, visible, leaf) && !leaf)
                    [pending addObject:@[model, path, [NSData dataWithBytes:&transform length:sizeof(transform)], colour, @(visible)]];
            }
        }
    }
}
- (instancetype)initWithXML:(NSData *)xml
{
    if (!(self = [super init])) return nil;
    _models = [NSMutableDictionary dictionary];
    _colours = [NSMutableDictionary dictionary];
    NSXMLParser *parser = [[NSXMLParser alloc] initWithData:xml];
    parser.shouldResolveExternalEntities = NO;
    parser.delegate = self;
    [parser parse];
    return self;
}

- (void)parser:(NSXMLParser *)parser didStartElement:(NSString *)element namespaceURI:(NSString *)space
    qualifiedName:(NSString *)name attributes:(NSDictionary<NSString *, NSString *> *)attributes
{
    if ([element isEqualToString:@"swModel"])
    {
        _current = [NSMutableArray array];
        if (attributes[@"id"]) _models[attributes[@"id"]] = _current;
    }
    else if ([element isEqualToString:@"swReference"])
        [_current addObject:attributes];
    else if ([element isEqualToString:@"swConfiguration"])
    {
        if (!_root || [attributes[@"swMostRecentConfiguration"] isEqualToString:@"YES"]) _root = attributes[@"swModelRef"];
    }
    else if ([element isEqualToString:@"swProperty"] && attributes[@"swColor"] && attributes[@"swReference"])
    {
        NSArray<NSString *> *values = [attributes[@"swColor"] componentsSeparatedByString:@" "];
        double transparency = values.count > 7 ? values[7].doubleValue : 0;
        _colours[shortPath(attributes[@"swReference"])] =
            @[@((uint32_t)values[0].longLongValue & 0xffffff), @(transparency > 0 && transparency <= 1 ? 1 - transparency : 1)];
    }
}
@end

@implementation SWStoredModel

- (instancetype)initWithParts:(NSArray<SWPlacedMesh *> *)parts missing:(NSUInteger)missing
{
    if (!(self = [super init])) return nil;
    _parts = parts;
    _lower = simd_make_float3(INFINITY, INFINITY, INFINITY);
    _upper = -_lower;
    NSUInteger faces = 0, empty = 0;
    for (SWPlacedMesh *part in parts)
    {
        _triangles += part.mesh.triangles;
        faces += part.mesh->_faceList.length / sizeof(SWFace);
        empty += part.mesh->_emptyFaces;
        for (int corner = 0; corner < 8; ++corner)
        {
            simd_float3 a = part.mesh.lower, b = part.mesh.upper;
            simd_float4 point = simd_mul(part.transform, simd_make_float4(corner & 1 ? a.x : b.x, corner & 2 ? a.y : b.y,
                                                                          corner & 4 ? a.z : b.z, 1));
            _lower = simd_min(_lower, point.xyz);
            _upper = simd_max(_upper, point.xyz);
        }
    }
    _complete = empty * 50 <= faces && missing * 50 <= parts.count;
    return self;
}

static SWPlacedMesh *placedMesh(simd_float4x4 transform, NSArray<NSNumber *> *colour)
{
    SWPlacedMesh *part = [SWPlacedMesh new];
    part.transform = transform;
    part.colour = colour[0].unsignedIntValue;
    part.opacity = colour[1].floatValue;
    return part;
}

/* The parts from Contents/DisplayLists. `missing` gets the number of visible components without a mesh there. */
+ (NSArray<SWPlacedMesh *> *)listedPartsOfAssembly:(SWRecords *)records tree:(SWTree *)tree limit:(NSUInteger)limit
                                           missing:(NSUInteger *)missing
{
    NSMutableDictionary<NSString *, NSString *> *models = [NSMutableDictionary dictionary]; /* path: id */
    NSMutableSet<NSString *> *visibleModels = [NSMutableSet set], *visibleKeys = [NSMutableSet set];
    NSMutableArray<SWPlacedMesh *> *placed = [NSMutableArray array];
    NSMutableArray<NSArray<NSString *> *> *places = [NSMutableArray array]; /* path, id, key of each */
    [tree visit:^BOOL(NSString *path, NSDictionary<NSString *, NSString *> *component, simd_float4x4 transform,
                      NSArray<NSNumber *> *colour, BOOL visible, BOOL leaf) {
        if (!leaf) return NO;
        NSString *model = component[@"swModelRef"] ?: @"";
        NSString *key = partKey(component[@"swComponentName"] ?: component[@"swName"], component[@"swConfigurationName"]);
        models[path] = model;
        if (!visible) return YES;
        [visibleModels addObject:model];
        [visibleKeys addObject:key];
        [placed addObject:placedMesh(transform, colour)];
        [places addObject:@[path, model, key]];
        return YES;
    }];
    if (!placed.count) return nil;

    __block NSArray<SWListedPart *> *parts = nil;
    __block NSMutableSet<NSString *> *others;
    __block NSMutableDictionary<NSString *, NSArray<NSNumber *> *> *ownColours;
    [records readStream:@"Contents/DisplayLists" with:^BOOL(SWPagedStream *stream) {
        others = [NSMutableSet set];
        ownColours = [NSMutableDictionary dictionary];
        parts = listedParts(stream, limit, others, ownColours, ^BOOL(SWListedPart *part) {
            NSString *model = models[part.path];
            return (model && [visibleModels containsObject:model]) || [visibleKeys containsObject:part.keys[0]] ||
                   [visibleKeys containsObject:part.keys[1]];
        });
        return parts != nil;
    }];
    if (!parts.count) return nil;
    NSMutableDictionary<NSString *, SWMesh *> *byPath = [NSMutableDictionary dictionary], *byModel = [NSMutableDictionary dictionary],
                                              *byKey = [NSMutableDictionary dictionary];
    for (SWListedPart *part in parts)
    {
        NSString *model = models[part.path];
        if (!byPath[part.path]) byPath[part.path] = part.mesh;
        if (model.length && !byModel[model]) byModel[model] = part.mesh;
        for (NSString *key in part.keys)
            if (!byKey[key]) byKey[key] = part.mesh;
    }
    NSMutableArray<SWPlacedMesh *> *found = [NSMutableArray array];
    for (NSUInteger i = 0; i < placed.count; ++i)
    {
        NSArray<NSString *> *place = places[i];
        placed[i].mesh = byPath[place[0]] ?: byModel[place[1]] ?: byKey[place[2]];
        if (placed[i].mesh) [found addObject:placed[i]];
        if (placed[i].mesh && placed[i].colour == SWNoColour && ownColours.count)
        {
            /* That of the outermost assembly it is in goes over the others. */
            NSArray<NSString *> *names = [place[0] componentsSeparatedByString:@"/"];
            NSArray<NSNumber *> *own = nil;
            for (NSUInteger depth = 1; depth <= names.count && !own; ++depth)
                own = ownColours[[[names subarrayWithRange:NSMakeRange(0, depth)] componentsJoinedByString:@"/"]];
            if (own)
            {
                placed[i].colour = own[0].unsignedIntValue;
                placed[i].opacity = own[1].floatValue;
            }
        }
        /* One that is listed, but not with a mesh, has nothing to show: sketches, planes. */
        if (!placed[i].mesh && ![others containsObject:place[0]]) ++*missing;
    }
    return found;
}

+ (NSArray<SWPlacedMesh *> *)partsOfAssembly:(SWRecords *)records limit:(NSUInteger)limit missing:(NSUInteger *)missing
{
    NSData *directory = [records stream:@"FaceTessellations/Directory"];
    NSData *xml = [records stream:@"swXmlContents/COMPINSTANCETREE"];
    if (!xml) return nil;
    SWTree *tree = [[SWTree alloc] initWithXML:xml];
    if (!directory) return [self listedPartsOfAssembly:records tree:tree limit:limit missing:missing];
    NSMutableDictionary<NSString *, SWTessellation *> *entries = [NSMutableDictionary dictionary];
    NSMutableDictionary<NSNumber *, SWTessellation *> *sources = [NSMutableDictionary dictionary];
    for (SWTessellation *entry in tessellationsIn(directory))
    {
        entries[entry.path] = entry;
        if (entry.stream.length) sources[@(entry.own)] = entry;
    }

    /* The visible components with a mesh, by the stream that holds it. */
    NSMutableArray<SWPlacedMesh *> *placed = [NSMutableArray array];
    NSMutableDictionary<NSString *, NSMutableDictionary<NSNumber *, NSMutableArray<SWPlacedMesh *> *> *> *wanted =
        [NSMutableDictionary dictionary];
    NSMapTable<SWPlacedMesh *, NSString *> *names = [NSMapTable strongToStrongObjectsMapTable];
    [tree visit:^BOOL(NSString *path, NSDictionary<NSString *, NSString *> *component, simd_float4x4 transform,
                      NSArray<NSNumber *> *colour, BOOL visible, BOOL leaf) {
        if (!visible) return YES;
        SWTessellation *entry = entries[path];
        if (entry && !entry.stream.length) entry = sources[@(entry.same)];
        if (!entry) return NO;
        SWPlacedMesh *part = placedMesh(transform, colour);
        [placed addObject:part];
        [names setObject:partKey(component[@"swComponentName"] ?: component[@"swName"], component[@"swConfigurationName"]) forKey:part];
        NSMutableDictionary *stream = wanted[entry.stream] ?: (wanted[entry.stream] = [NSMutableDictionary dictionary]);
        [(stream[@(entry.own)] ?: (stream[@(entry.own)] = [NSMutableArray array])) addObject:part];
        return YES;
    }];

    NSData *lists = placed.count ? [records stream:@"Contents/DisplayLists"] : nil;
    NSDictionary<NSString *, NSArray<NSNumber *> *> *colours = lists ? partColours(lists) : nil;
    NSUInteger triangles = 0;
    for (NSString *name in wanted)
    {
        @autoreleasepool
        {
            NSData *stream = [records stream:[@"FaceTessellations/" stringByAppendingString:name]];
            for (NSNumber *stamp in wanted[name])
            {
                SWMesh *mesh = stream ? meshWithStamp(stream, stamp.unsignedLongLongValue) : nil;
                if ((triangles += mesh.triangles) > limit) return nil;
                NSArray<NSNumber *> *own = colours[[names objectForKey:wanted[name][stamp][0]]];
                if (mesh && own)
                {
                    mesh.colour = own[0].unsignedIntValue;
                    mesh.opacity = own[1].floatValue;
                    if (own.count - 2 == mesh->_faceList.length / sizeof(SWFace))
                        for (NSUInteger i = 2; i < own.count; ++i) colourFace(mesh, i - 2, own[i].unsignedIntValue);
                }
                for (SWPlacedMesh *part in wanted[name][stamp]) part.mesh = mesh;
            }
        }
    }
    return [placed filteredArrayUsingPredicate:[NSPredicate predicateWithBlock:^BOOL(SWPlacedMesh *part, NSDictionary *unused) {
        return part.mesh != nil;
    }]];
}

+ (instancetype)modelWithURL:(NSURL *)url triangleLimit:(NSUInteger)limit
{
    if (!url.isFileURL) return nil;
    NSNumber *regular, *size;
    if (![url getResourceValue:&regular forKey:NSURLIsRegularFileKey error:NULL] || !regular.boolValue ||
        ![url getResourceValue:&size forKey:NSURLFileSizeKey error:NULL] || size.unsignedLongLongValue > maxDocument)
        return nil;
    NSData *file = [NSData dataWithContentsOfURL:url options:NSDataReadingMappedIfSafe error:NULL];
    if (!file) return nil;

    SWRecords *records = [[SWRecords alloc] initWithFile:file];
    NSArray<SWPlacedMesh *> *parts = nil;
    NSUInteger missing = 0;
    if ([records has:@"swXmlContents/COMPINSTANCETREE"])
        parts = [self partsOfAssembly:records limit:limit missing:&missing];
    else if (![url.pathExtension.lowercaseString hasSuffix:@"drw"] && ![url.pathExtension.lowercaseString isEqualToString:@"drwdot"])
    {
        NSData *lists = [records stream:@"Contents/DisplayLists"];
        SWMesh *mesh = lists ? meshOfPart(lists, limit) : nil;
        if (mesh)
        {
            SWPlacedMesh *part = [SWPlacedMesh new];
            part.mesh = mesh;
            part.transform = matrix_identity_float4x4;
            part.colour = SWNoColour;
            part.opacity = 1;
            parts = @[part];
        }
    }
    if (!parts.count) return nil;
    NSMutableOrderedSet<SWMesh *> *meshes = [NSMutableOrderedSet orderedSet];
    for (SWPlacedMesh *part in parts) [meshes addObject:part.mesh];
    addOutlines(meshes.array);
    SWStoredModel *model = [[self alloc] initWithParts:parts missing:missing];
    return model.triangles <= maxUses * limit ? model : nil;
}
@end
