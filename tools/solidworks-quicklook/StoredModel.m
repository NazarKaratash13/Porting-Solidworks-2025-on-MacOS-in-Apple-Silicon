#import "StoredModel.h"
#include <zlib.h>

/* A document is a sequence of records: 4 bytes, this marker, 4 bytes, then CRC, packed size, size and the
 * length of the name (32 bits each), the name with the halves of every byte swapped, and raw deflate data.
 * Some names have records in front of the real one whose data does not inflate. */
static const uint8_t recordMarker[] = {0x14, 0x00, 0x06, 0x00, 0x08, 0x00};
enum { recordHeader = 26 };
static const NSUInteger maxDocument = 1024u * 1024 * 1024, maxStream = 512u * 1024 * 1024;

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
- (instancetype)init
{
    if ((self = [super init]))
    {
        _points = [NSMutableData data];
        _directions = [NSMutableData data];
        _triangleIndices = [NSMutableData data];
        _faceList = [NSMutableData data];
        _outline = [NSMutableData data];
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
- (NSUInteger)triangles { return _triangleIndices.length / 12; }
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

@interface SWRecords : NSObject
{
    NSData *_file;
    NSMutableDictionary<NSString *, NSMutableArray<NSValue *> *> *_places;
}
- (instancetype)initWithFile:(NSData *)file;
- (BOOL)has:(NSString *)name;
- (NSData *)stream:(NSString *)name;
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
        NSMutableData *data = [NSMutableData dataWithLength:place.size];
        z_stream stream = {.next_in = (uint8_t *)_file.bytes + place.offset, .avail_in = (uInt)place.packed,
                           .next_out = data.mutableBytes, .avail_out = (uInt)place.size};
        if (!data || inflateInit2(&stream, -MAX_WBITS) != Z_OK) continue;
        int status = inflate(&stream, Z_FINISH);
        inflateEnd(&stream);
        if (status == Z_STREAM_END && !stream.avail_out) return data;
    }
    return nil;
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
    uint16_t number; /* 0 until something referred to it */
} SWKnownColour;

typedef struct
{
    const uint8_t *bytes;
    NSUInteger length, searched; /* for colours */
    uint16_t colourTag;          /* of a new colour; 0 until there was a second one */
    NSMutableData *known;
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
            if (in->known.length) known[0].number = (tag & 0x7fff) + 1;
        }
        [in->known appendBytes:&colour length:sizeof(colour)];
    }
}

static SWKnownColour colourWithNumber(SWColours *in, NSUInteger at, uint16_t number)
{
    findColours(in, at);
    SWKnownColour *known = in->known.mutableBytes;
    NSInteger count = in->known.length / sizeof(*known), best = -1;
    for (NSInteger i = 0; i < count && known[i].place < at; ++i)
    {
        if (known[i].number == number) return known[i];
        if (known[i].number > number) break;
        best = known[i].number ? -1 : i;
    }
    if (best < 0) return ownersColour;
    known[best].number = number;
    return known[best];
}

/* The colour of a face or a part in each display state: the number of states, then for each its number and
 * a colour. There is one for state -1 if nobody made another. Takes the first; NO if this is something else. */
static BOOL readStates(SWColours *in, NSUInteger at, SWKnownColour *colour)
{
    enum { maxStates = 256 };
    uint16_t tags[maxStates];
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
        tags[read] = little16(in->bytes + next + 4);
        next += 6;
        complete = (tags[read] & 0x8000) != 0;
        if (!complete) continue;
        SWKnownColour own;
        if (tags[read] == 0xffff)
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
        if (tags[read] && !(tags[read] & 0x8000))
        {
            SWKnownColour own = colourWithNumber(in, places[read], tags[read]);
            if (!read) *colour = own;
        }
    return YES;
}

static SWColours coloursIn(NSData *stream)
{
    return (SWColours){stream.bytes, stream.length, 0, 0, [NSMutableData data]};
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
    NSMutableData *table = [NSMutableData dataWithLength:slots * sizeof(Edge)];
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

/* A face: {4, 8, 2, strips} and the points of each strip, {12, 100, 2, points} and the points, then the
 * same for their normals; one without triangles has no strips and no points. Finds the next one at or after
 * `*at` and leaves `*at` behind it. */
static BOOL readFace(const uint8_t *bytes, NSUInteger length, NSUInteger *at, NSUInteger *start, SWMesh *mesh)
{
    static const uint8_t stripsHeader[12] = {4, 0, 0, 0, 8, 0, 0, 0, 2}, pointsHeader[12] = {12, 0, 0, 0, 100, 0, 0, 0, 2};
    NSUInteger cursor = *at;
    while (cursor + 16 < length)
    {
        const uint8_t *found = memmem(bytes + cursor, length - cursor, stripsHeader, sizeof(stripsHeader));
        if (!found) break;
        cursor = found - bytes + 1;
        if (cursor + 15 > length) break;
        if (start) *start = found - bytes;
        uint32_t strips = little32(found + 12);
        NSUInteger points = (NSUInteger)(found - bytes) + 16 + 4 * (NSUInteger)strips;
        if (strips > 4000000 || points + 16 > length || memcmp(bytes + points, pointsHeader, 12)) continue;
        uint32_t count = little32(bytes + points + 12);
        if (!strips && !count && points + 32 <= length && !memcmp(bytes + points + 16, bytes + points, 16))
        {
            SWFace none = {(uint32_t)(mesh->_triangleIndices.length / 4), 0, SWNoColour};
            [mesh->_faceList appendBytes:&none length:sizeof(none)];
            ++mesh->_emptyFaces;
            *at = points + 32;
            return YES;
        }
        NSUInteger normals = points + 16 + 12 * (NSUInteger)count;
        if (!strips || count < 3 || normals > length) continue;
        uint64_t sum = 0;
        BOOL valid = YES;
        for (uint32_t i = 0; i < strips && valid; ++i)
        {
            uint32_t strip = little32(found + 16 + 4 * (NSUInteger)i);
            sum += strip;
            valid = strip >= 3 && sum <= count;
        }
        if (!valid || sum != count) continue;
        const float *values = (const float *)(bytes + points + 16);
        simd_float3 lower = mesh.lower, upper = mesh.upper;
        for (uint32_t i = 0; i < count && valid; ++i)
        {
            float point[3];
            memcpy(point, (const uint8_t *)values + 12 * (NSUInteger)i, 12);
            simd_float3 p = simd_make_float3(point[0], point[1], point[2]);
            valid = simd_all(simd_abs(p) < 1e5f); /* also false for NaN */
            lower = simd_min(lower, p);
            upper = simd_max(upper, p);
        }
        if (!valid) continue;

        BOOL hasNormals = normals + 16 + 12 * (NSUInteger)count <= length && !memcmp(bytes + normals, pointsHeader, 12) &&
                          little32(bytes + normals + 12) == count;
        uint32_t base = (uint32_t)(mesh->_points.length / 12);
        SWFace face = {(uint32_t)(mesh->_triangleIndices.length / 4), 0, SWNoColour};
        [mesh->_points appendBytes:bytes + points + 16 length:12 * (NSUInteger)count];
        if (hasNormals)
            [mesh->_directions appendBytes:bytes + normals + 16 length:12 * (NSUInteger)count];
        else
            [mesh->_directions increaseLengthBy:12 * (NSUInteger)count];
        NSMutableData *indices = [NSMutableData dataWithCapacity:12 * (NSUInteger)count];
        for (uint32_t i = 0, start = base; i < strips; ++i)
        {
            uint32_t strip = little32(found + 16 + 4 * (NSUInteger)i);
            for (uint32_t j = 0; j + 2 < strip; ++j)
            {
                uint32_t triangle[3] = {start + j, start + j + 1 + (j & 1), start + j + 2 - (j & 1)};
                [indices appendBytes:triangle length:12];
            }
            start += strip;
        }
        face.indexCount = (uint32_t)(indices.length / 4);
        [mesh->_triangleIndices appendData:indices];
        [mesh->_faceList appendBytes:&face length:sizeof(face)];
        addOutline(mesh, indices.bytes, face.indexCount);
        mesh.lower = lower;
        mesh.upper = upper;
        *at = hasNormals ? normals + 16 + 12 * (NSUInteger)count : normals;
        return YES;
    }
    *at = length;
    return NO;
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
        if (!readStates(&(SWColours){bytes, in->length, 0, 0, nil}, at + 4, &colour)) continue;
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
        NSMutableArray<NSString *> *strings = [NSMutableArray array];
        for (const uint8_t *scan = names; scan < start;)
        {
            scan = memmem(scan, start - scan, stringMark, sizeof(stringMark));
            if (!scan) break;
            NSString *text;
            NSUInteger next = endOfString(&in, scan - bytes, &text);
            if (next == NSNotFound) { ++scan; continue; }
            [strings addObject:text ?: @""];
            scan = bytes + next;
        }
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

/* swXmlContents/COMPINSTANCETREE: who is where. */
@interface SWTree : NSObject <NSXMLParserDelegate>
@property (readonly) NSMutableDictionary<NSString *, NSMutableArray<NSDictionary *> *> *models; /* id: its components */
@property (readonly) NSMutableDictionary<NSString *, NSArray<NSNumber *> *> *colours; /* short path: colour, opacity */
@property (readonly) NSString *root;
@end

@implementation SWTree
{
    NSMutableArray *_current;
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

@implementation SWStoredModel

- (instancetype)initWithParts:(NSArray<SWPlacedMesh *> *)parts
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
    _complete = empty * 50 <= faces;
    return self;
}

+ (NSArray<SWPlacedMesh *> *)partsOfAssembly:(SWRecords *)records limit:(NSUInteger)limit
{
    NSData *directory = [records stream:@"FaceTessellations/Directory"];
    NSData *xml = [records stream:@"swXmlContents/COMPINSTANCETREE"];
    if (!directory || !xml) return nil;
    SWTree *tree = [[SWTree alloc] initWithXML:xml];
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
    NSMutableArray *pending = [NSMutableArray array];
    if (tree.root)
        [pending addObject:@[tree.root, @"", [NSData dataWithBytes:&matrix_identity_float4x4 length:sizeof(simd_float4x4)],
                             @[@(SWNoColour), @1]]];
    for (NSUInteger next = 0; next < pending.count && placed.count < 200000 && next < 200000; ++next)
    {
        NSArray *item = pending[next];
        simd_float4x4 parent;
        [item[2] getBytes:&parent length:sizeof(parent)];
        for (NSDictionary<NSString *, NSString *> *component in tree.models[item[0]])
        {
            if ([component[@"swHidden"] isEqualToString:@"YES"] || [component[@"swSuppressed"] isEqualToString:@"YES"]) continue;
            NSString *path = [NSString stringWithFormat:@"%@%@%@-%@", item[1], [item[1] length] ? @"/" : @"",
                              component[@"swName"], component[@"swReferenceNumber"]].lowercaseString;
            simd_float4x4 transform = simd_mul(parent, matrixFrom(component[@"swTransform"]));
            NSArray<NSNumber *> *colour = [item[3][0] unsignedIntValue] != SWNoColour ? item[3] : tree.colours[path] ?: item[3];
            NSString *model = component[@"swModelRef"];
            SWTessellation *entry = entries[path];
            if (entry && !entry.stream.length) entry = sources[@(entry.same)];
            if (entry)
            {
                SWPlacedMesh *part = [SWPlacedMesh new];
                part.transform = transform;
                part.colour = colour[0].unsignedIntValue;
                part.opacity = colour[1].floatValue;
                [placed addObject:part];
                [names setObject:[NSString stringWithFormat:@"%@\n%@", component[@"swComponentName"] ?: component[@"swName"],
                                  component[@"swConfigurationName"]].lowercaseString forKey:part];
                NSMutableDictionary *stream = wanted[entry.stream] ?: (wanted[entry.stream] = [NSMutableDictionary dictionary]);
                [(stream[@(entry.own)] ?: (stream[@(entry.own)] = [NSMutableArray array])) addObject:part];
            }
            /* A component inside itself would be endless. */
            else if (model && [tree.models[model] count] && [path componentsSeparatedByString:@"/"].count < 32)
                [pending addObject:@[model, path, [NSData dataWithBytes:&transform length:sizeof(transform)], colour]];
        }
    }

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
    if ([records has:@"swXmlContents/COMPINSTANCETREE"])
        parts = [self partsOfAssembly:records limit:limit];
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
    return parts.count ? [[self alloc] initWithParts:parts] : nil;
}
@end
