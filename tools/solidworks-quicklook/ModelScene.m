#import "ModelScene.h"
#import <AppKit/AppKit.h>
#import <Metal/Metal.h>

static NSString *const cameraName = @"camera";
static const SWColour plainColour = 0xeed1ca; /* what SOLIDWORKS gives a part nobody coloured */

/* From the right, above and in front: +X to the right, +Y up, +Z towards the viewer. */
static simd_float3x3 axesOf(SWView view)
{
    simd_float3 back = view == SWViewFront ? simd_make_float3(0, 0, 1) : view == SWViewTop ? simd_make_float3(0, 1, 0) :
                       view == SWViewRight ? simd_make_float3(1, 0, 0) : simd_normalize(simd_make_float3(1, 1, 1));
    simd_float3 up = view == SWViewTop ? simd_make_float3(0, 0, -1) : simd_make_float3(0, 1, 0);
    simd_float3 right = simd_normalize(simd_cross(up, back));
    return simd_matrix(right, simd_cross(back, right), back);
}

/* The model is drawn around the origin and one unit wide, so that the camera control works alike for a
 * screw and a ship. This is where that puts it in a view. */
static void seenBounds(SWStoredModel *model, simd_float3x3 axes, simd_float2 *lower, simd_float2 *upper)
{
    simd_float3 middle = (model.lower + model.upper) / 2;
    float scale = 1 / MAX(simd_length(model.upper - model.lower), 1e-9f);
    *lower = simd_make_float2(INFINITY, INFINITY);
    *upper = -*lower;
    for (SWPlacedMesh *part in model.parts)
        for (int corner = 0; corner < 8; ++corner)
        {
            simd_float3 a = part.mesh.lower, b = part.mesh.upper;
            simd_float4 point = simd_mul(part.transform, simd_make_float4(corner & 1 ? a.x : b.x, corner & 2 ? a.y : b.y,
                                                                          corner & 4 ? a.z : b.z, 1));
            simd_float3 seen = simd_mul((point.xyz - middle) * scale, axes);
            *lower = simd_min(*lower, seen.xy);
            *upper = simd_max(*upper, seen.xy);
        }
}

CGFloat SWModelAspect(SWStoredModel *model)
{
    simd_float2 lower, upper;
    seenBounds(model, axesOf(SWViewIsometric), &lower, &upper);
    simd_float2 size = simd_max(upper - lower, simd_make_float2(1e-4f, 1e-4f));
    return size.x / size.y;
}

static NSColor *colourOf(SWColour colour)
{
    return [NSColor colorWithSRGBRed:(colour & 0xff) / 255.0 green:(colour >> 8 & 0xff) / 255.0
                                blue:(colour >> 16 & 0xff) / 255.0 alpha:1];
}

static SCNMaterial *materialFor(SWColour colour, float opacity)
{
    SCNMaterial *material = [SCNMaterial material];
    material.lightingModelName = SCNLightingModelPhysicallyBased;
    material.diffuse.contents = colourOf(colour == SWNoColour ? plainColour : colour);
    material.metalness.contents = @0.05;
    material.roughness.contents = @0.45;
    material.doubleSided = YES;
    if (opacity < 1)
    {
        /* A part nobody could see any more would look like a missing one. */
        material.transparency = MAX(opacity, 0.12f);
        material.writesToDepthBuffer = NO;
        material.transparencyMode = SCNTransparencyModeDualLayer;
    }
    return material;
}

/* A soft studio: bright above, a light window on the left, darker below. */
static NSImage *studio(void)
{
    static NSImage *image;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        size_t width = 256, height = 128;
        CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        CGContextRef context = CGBitmapContextCreate(NULL, width, height, 8, 0, space, (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
        CGFloat stops[] = {0, 0.42, 0.55, 1}, values[] = {0.34, 0.34, 0.36, 1, 0.50, 0.50, 0.52, 1, 0.74, 0.75, 0.77, 1, 0.97, 0.97, 1, 1};
        CGGradientRef sky = CGGradientCreateWithColorComponents(space, values, stops, 4);
        CGContextDrawLinearGradient(context, sky, CGPointZero, CGPointMake(0, height), 0);
        CGFloat glow[] = {1, 1, 1, 0.95, 1, 1, 1, 0}, ends[] = {0, 1};
        CGGradientRef lamp = CGGradientCreateWithColorComponents(space, glow, ends, 2);
        CGContextDrawRadialGradient(context, lamp, CGPointMake(70, 92), 4, CGPointMake(70, 92), 34, 0);
        CGContextDrawRadialGradient(context, lamp, CGPointMake(196, 78), 2, CGPointMake(196, 78), 22, 0);
        CGImageRef pixels = CGBitmapContextCreateImage(context);
        image = [[NSImage alloc] initWithCGImage:pixels size:NSMakeSize(width, height)];
        CGImageRelease(pixels);
        CGGradientRelease(lamp);
        CGGradientRelease(sky);
        CGContextRelease(context);
        CGColorSpaceRelease(space);
    });
    return image;
}

static SCNGeometrySource *sourceOf(NSData *data, SCNGeometrySourceSemantic semantic)
{
    return [SCNGeometrySource geometrySourceWithData:data semantic:semantic vectorCount:data.length / 12 floatComponents:YES
                                 componentsPerVector:3 bytesPerComponent:4 dataOffset:0 dataStride:12];
}

/* One element for each colour of the mesh. */
static SCNGeometry *solidOf(SWMesh *mesh, SWColour colour, float opacity)
{
    NSMutableDictionary<NSNumber *, NSMutableData *> *indices = [NSMutableDictionary dictionary];
    const SWFace *faces = mesh.faces.bytes;
    const uint32_t *all = mesh.indices.bytes;
    for (NSUInteger i = 0; i < mesh.faces.length / sizeof(*faces); ++i)
    {
        SWColour own = colour != SWNoColour ? colour : faces[i].colour != SWNoColour ? faces[i].colour : mesh.colour;
        NSMutableData *data = indices[@(own)] ?: (indices[@(own)] = [NSMutableData data]);
        [data appendBytes:all + faces[i].firstIndex length:4 * (NSUInteger)faces[i].indexCount];
    }
    NSMutableArray *elements = [NSMutableArray array], *materials = [NSMutableArray array];
    [indices enumerateKeysAndObjectsUsingBlock:^(NSNumber *own, NSMutableData *data, BOOL *stop) {
        [elements addObject:[SCNGeometryElement geometryElementWithData:data primitiveType:SCNGeometryPrimitiveTypeTriangles
                                                         primitiveCount:data.length / 12 bytesPerIndex:4]];
        [materials addObject:materialFor(own.unsignedIntValue, opacity)];
    }];
    SCNGeometry *geometry = [SCNGeometry geometryWithSources:@[sourceOf(mesh.positions, SCNGeometrySourceSemanticVertex),
                                                               sourceOf(mesh.normals, SCNGeometrySourceSemanticNormal)]
                                                    elements:elements];
    geometry.materials = materials;
    return geometry;
}

static SCNGeometry *outlineWith(SCNGeometrySource *points, NSData *edges)
{
    SCNGeometry *geometry = [SCNGeometry geometryWithSources:@[points]
        elements:@[[SCNGeometryElement geometryElementWithData:edges primitiveType:SCNGeometryPrimitiveTypeLine
                                                primitiveCount:edges.length / 8 bytesPerIndex:4]]];
    static SCNMaterial *ink;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        ink = [SCNMaterial material];
        ink.lightingModelName = SCNLightingModelConstant;
        ink.diffuse.contents = [NSColor colorWithSRGBRed:0.07 green:0.08 blue:0.10 alpha:1];
        /* A line lies in its face: move it a little towards the viewer. */
        ink.shaderModifiers = @{SCNShaderModifierEntryPointGeometry:
            @"#pragma body\nfloat4 eye = scn_node.modelViewTransform * _geometry.position;\n"
             "eye.z += scn_frame.inverseProjectionTransform[1][1] * 0.0035;\n"
             "_geometry.position = scn_node.inverseModelViewTransform * eye;\n"};
    });
    geometry.materials = @[ink];
    return geometry;
}

static SCNGeometry *outlineOf(SWMesh *mesh)
{
    return mesh.edges.length ? outlineWith(sourceOf(mesh.positions, SCNGeometrySourceSemanticVertex), mesh.edges) : nil;
}

/* A machine of thousands of components: SceneKit spends its time on the nodes, not on the triangles. Put the
 * components of the same look into common geometry, in pieces that a view of a detail can leave out. */
enum { manyParts = 400, mostMerged = 3000000, pieceVertices = 400000 };

@interface SWPiece : NSObject
{
@public
    NSMutableData *points, *directions, *outline;
    NSMutableDictionary<NSNumber *, NSMutableData *> *indices;
}
@end
@implementation SWPiece
- (instancetype)init
{
    if ((self = [super init]))
    {
        points = [NSMutableData data];
        directions = [NSMutableData data];
        outline = [NSMutableData data];
        indices = [NSMutableDictionary dictionary];
    }
    return self;
}
@end

static void appendShifted(NSMutableData *to, const uint32_t *indices, NSUInteger count, uint32_t shift, BOOL turned)
{
    NSUInteger start = to.length;
    [to increaseLengthBy:4 * count];
    uint32_t *out = (uint32_t *)((uint8_t *)to.mutableBytes + start);
    for (NSUInteger i = 0; i < count; ++i) out[i] = indices[turned ? i - i % 3 + 2 - i % 3 : i] + shift;
}

static void addPart(SWPiece *piece, SWPlacedMesh *part)
{
    SWMesh *mesh = part.mesh;
    NSUInteger count = mesh.positions.length / 12, old = piece->points.length;
    uint32_t shift = (uint32_t)(old / 12);
    simd_float4x4 place = part.transform;
    simd_float3x3 turn = simd_matrix(place.columns[0].xyz, place.columns[1].xyz, place.columns[2].xyz);
    [piece->points increaseLengthBy:12 * count];
    [piece->directions increaseLengthBy:12 * count];
    const float *from = mesh.positions.bytes, *normals = mesh.normals.bytes;
    float *to = (float *)((uint8_t *)piece->points.mutableBytes + old);
    float *directions = (float *)((uint8_t *)piece->directions.mutableBytes + old);
    for (NSUInteger i = 0; i < 3 * count; i += 3)
    {
        simd_float4 point = simd_mul(place, simd_make_float4(from[i], from[i + 1], from[i + 2], 1));
        simd_float3 normal = simd_mul(turn, simd_make_float3(normals[i], normals[i + 1], normals[i + 2]));
        for (int axis = 0; axis < 3; ++axis) { to[i + axis] = point[axis]; directions[i + axis] = normal[axis]; }
    }
    /* A mirrored component keeps its front sides in front. */
    BOOL turned = simd_determinant(turn) < 0;
    const SWFace *faces = mesh.faces.bytes;
    for (NSUInteger i = 0; i < mesh.faces.length / sizeof(*faces); ++i)
    {
        SWColour own = part.colour != SWNoColour ? part.colour : faces[i].colour != SWNoColour ? faces[i].colour : mesh.colour;
        NSMutableData *data = piece->indices[@(own)] ?: (piece->indices[@(own)] = [NSMutableData data]);
        appendShifted(data, (const uint32_t *)mesh.indices.bytes + faces[i].firstIndex, faces[i].indexCount, shift, turned);
    }
    appendShifted(piece->outline, mesh.edges.bytes, mesh.edges.length / 4, shift, NO);
}

static float opacityOf(SWPlacedMesh *part)
{
    return part.colour != SWNoColour ? part.opacity : part.mesh.opacity;
}

/* Adds the opaque components to `root` and returns the others. */
static NSArray<SWPlacedMesh *> *mergeParts(NSArray<SWPlacedMesh *> *parts, SCNNode *root, BOOL edges)
{
    NSMutableArray<SWPlacedMesh *> *others = [NSMutableArray array];
    SWPiece *piece = nil;
    for (NSUInteger i = 0; i <= parts.count; ++i)
    {
        SWPlacedMesh *part = i < parts.count ? parts[i] : nil;
        if (piece && (!part || piece->points.length / 12 >= pieceVertices))
        {
            @autoreleasepool
            {
                NSMutableArray *elements = [NSMutableArray array], *materials = [NSMutableArray array];
                [piece->indices enumerateKeysAndObjectsUsingBlock:^(NSNumber *own, NSMutableData *data, BOOL *stop) {
                    if (!data.length) return;
                    [elements addObject:[SCNGeometryElement geometryElementWithData:data primitiveType:SCNGeometryPrimitiveTypeTriangles
                                                                     primitiveCount:data.length / 12 bytesPerIndex:4]];
                    [materials addObject:materialFor(own.unsignedIntValue, 1)];
                }];
                SCNGeometrySource *points = sourceOf(piece->points, SCNGeometrySourceSemanticVertex);
                SCNGeometry *solid = [SCNGeometry geometryWithSources:@[points, sourceOf(piece->directions, SCNGeometrySourceSemanticNormal)]
                                                             elements:elements];
                solid.materials = materials;
                SCNNode *node = [SCNNode nodeWithGeometry:solid];
                if (edges && piece->outline.length) [node addChildNode:[SCNNode nodeWithGeometry:outlineWith(points, piece->outline)]];
                [root addChildNode:node];
            }
            piece = nil;
        }
        if (!part) break;
        if (opacityOf(part) < 1)
        {
            [others addObject:part];
            continue;
        }
        if (!piece) piece = [SWPiece new];
        addPart(piece, part);
    }
    return others;
}

static SCNNode *light(SCNLightType type, CGFloat intensity, simd_float3 from)
{
    SCNNode *node = [SCNNode node];
    node.light = [SCNLight light];
    node.light.type = type;
    node.light.intensity = intensity;
    if (type == SCNLightTypeDirectional) [node simdLookAt:-from up:simd_make_float3(0, 1, 0) localFront:simd_make_float3(0, 0, -1)];
    return node;
}

SCNScene *SWSceneWithModel(SWStoredModel *model, BOOL edges)
{
    SCNScene *scene = [SCNScene scene];
    SCNNode *root = [SCNNode node];
    NSMutableDictionary<NSString *, SCNGeometry *> *solids = [NSMutableDictionary dictionary];
    NSMapTable<SWMesh *, SCNGeometry *> *outlines = [NSMapTable strongToStrongObjectsMapTable];
    NSArray<SWPlacedMesh *> *parts = model.parts;
    if (parts.count > manyParts && model.triangles <= mostMerged) parts = mergeParts(parts, root, edges);
    for (SWPlacedMesh *part in parts)
    {
        NSString *key = [NSString stringWithFormat:@"%p %x %f", part.mesh, part.colour, part.opacity];
        SCNGeometry *solid = solids[key] ?: (solids[key] = solidOf(part.mesh, part.colour, opacityOf(part)));
        SCNNode *node = [SCNNode nodeWithGeometry:solid];
        node.simdTransform = part.transform;
        [root addChildNode:node];
        if (!edges) continue;
        SCNGeometry *outline = [outlines objectForKey:part.mesh];
        if (!outline && (outline = outlineOf(part.mesh))) [outlines setObject:outline forKey:part.mesh];
        if (outline) [node addChildNode:[SCNNode nodeWithGeometry:outline]];
    }
    simd_float3 middle = (model.lower + model.upper) / 2, size = model.upper - model.lower;
    float scale = 1 / MAX(simd_length(size), 1e-9f);
    root.simdScale = simd_make_float3(scale, scale, scale);
    root.simdPosition = -middle * scale;
    [scene.rootNode addChildNode:root];

    scene.lightingEnvironment.contents = studio();
    scene.lightingEnvironment.intensity = 0.9;
    SCNNode *camera = [SCNNode node];
    camera.name = cameraName;
    camera.camera = [SCNCamera camera];
    camera.camera.usesOrthographicProjection = YES;
    camera.camera.zNear = 0.01;
    camera.camera.zFar = 20;
    /* The lights turn with the viewer: no side of the model is ever in the dark. */
    [camera addChildNode:light(SCNLightTypeDirectional, 520, simd_make_float3(-0.45, 0.9, 1))];
    [camera addChildNode:light(SCNLightTypeDirectional, 180, simd_make_float3(0.9, -0.2, 0.6))];
    [scene.rootNode addChildNode:camera];
    SWShowAll(scene, model, SWViewIsometric, CGSizeMake(1, 1));
    return scene;
}

void SWShowAll(SCNScene *scene, SWStoredModel *model, SWView view, CGSize size)
{
    SCNNode *camera = [scene.rootNode childNodeWithName:cameraName recursively:NO];
    simd_float3x3 axes = axesOf(view);
    simd_float2 lower, upper;
    seenBounds(model, axes, &lower, &upper);
    simd_float2 centre = (lower + upper) / 2, half = (upper - lower) / 2;
    float shape = size.height > 0 ? (float)(size.width / size.height) : 1;
    camera.camera.orthographicScale = MAX(MAX(half.y, half.x / MAX(shape, 0.01f)), 1e-4f) * 1.06;
    simd_float3 place = axes.columns[0] * centre.x + axes.columns[1] * centre.y + axes.columns[2] * 5;
    camera.simdTransform = (simd_float4x4){{simd_make_float4(axes.columns[0], 0), simd_make_float4(axes.columns[1], 0),
                                            simd_make_float4(axes.columns[2], 0), simd_make_float4(place, 1)}};
}

CGImageRef SWCopyModelImage(SWStoredModel *model, CGSize pixels)
{
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device || pixels.width < 1 || pixels.height < 1) return NULL;
    /* An outline is one pixel wide, which is too much ink for an icon or a machine of a thousand screws: draw
     * that larger, then shrink it. */
    CGFloat larger = MIN(4, ceil((model.triangles > 300000 ? 1400 : 440) / MAX(pixels.width, pixels.height)));
    CGSize drawn = CGSizeMake(pixels.width * larger, pixels.height * larger);
    SCNScene *scene = SWSceneWithModel(model, YES);
    SWShowAll(scene, model, SWViewIsometric, pixels);
    SCNRenderer *renderer = [SCNRenderer rendererWithDevice:device options:nil];
    renderer.scene = scene;
    renderer.pointOfView = [scene.rootNode childNodeWithName:cameraName recursively:NO];
    scene.background.contents = NSColor.clearColor;
    NSImage *image = [renderer snapshotAtTime:0 withSize:drawn antialiasingMode:SCNAntialiasingModeMultisampling4X];
    CGImageRef picture = CGImageRetain([image CGImageForProposedRect:NULL context:nil hints:nil]);
    if (!picture || larger == 1) return picture;
    CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef context = CGBitmapContextCreate(NULL, (size_t)pixels.width, (size_t)pixels.height, 8, 0, space,
                                                 (CGBitmapInfo)kCGImageAlphaPremultipliedLast);
    CGColorSpaceRelease(space);
    if (!context) return picture;
    CGContextSetInterpolationQuality(context, kCGInterpolationHigh);
    CGContextDrawImage(context, CGRectMake(0, 0, CGBitmapContextGetWidth(context), CGBitmapContextGetHeight(context)), picture);
    CGImageRelease(picture);
    picture = CGBitmapContextCreateImage(context);
    CGContextRelease(context);
    return picture;
}
