#import "ModelScene.h"
#import <AppKit/AppKit.h>
#import <Metal/Metal.h>
#import <objc/runtime.h>

static NSString *const cameraName = @"camera";
static NSString *const lightsName = @"lights";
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
    /* A part nobody could see any more would look like a missing one. The alpha has to be in the colour: SceneKit does
     * not blend a material that has only `transparency`. */
    NSColor *diffuse = colourOf(colour == SWNoColour ? plainColour : colour);
    material.diffuse.contents = opacity < 1 ? [diffuse colorWithAlphaComponent:MAX(opacity, 0.12f)] : diffuse;
    material.metalness.contents = @0.05;
    material.roughness.contents = @0.45;
    material.doubleSided = YES;
    if (opacity < 1)
    {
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

/* A mesh as the GPU reads it. SceneKit copies data into buffers of its own, but uses buffers as they are: the mesh is
 * moved into them, so that all its scenes share one copy. */
@interface SWMeshBuffers : NSObject
@property SCNGeometrySource *positions, *normals;
@property NSArray<NSNumber *> *colours;
@property NSArray<id<MTLBuffer>> *indices; /* for each colour */
@property id<MTLBuffer> edges;             /* nil if there are none */
@end

@implementation SWMeshBuffers
@end

static id<MTLBuffer> bufferWith(id<MTLDevice> device, NSData *data)
{
    return data.length ? [device newBufferWithBytes:data.bytes length:data.length options:MTLResourceStorageModeShared] : nil;
}

static SCNGeometrySource *sourceOf(id<MTLBuffer> buffer, SCNGeometrySourceSemantic semantic)
{
    return [SCNGeometrySource geometrySourceWithBuffer:buffer vertexFormat:MTLVertexFormatFloat3 semantic:semantic
                                           vertexCount:buffer.length / 12 dataOffset:0 dataStride:12];
}

/* The triangles of each colour. */
static BOOL sortIndices(SWMesh *mesh, id<MTLDevice> device, SWMeshBuffers *buffers)
{
    NSMutableDictionary<NSNumber *, NSMutableData *> *indices = [NSMutableDictionary dictionary];
    NSMutableArray<NSNumber *> *colours = [NSMutableArray array];
    NSMutableArray<id<MTLBuffer>> *sorted = [NSMutableArray array];
    const SWFace *faces = mesh.faces.bytes;
    const uint32_t *all = mesh.indices.bytes;
    for (NSUInteger i = 0; i < mesh.faces.length / sizeof(*faces); ++i)
    {
        if (!faces[i].indexCount) continue;
        NSNumber *own = @(faces[i].colour != SWNoColour ? faces[i].colour : mesh.colour);
        if (!indices[own])
        {
            indices[own] = SWPagedData();
            [colours addObject:own];
        }
        [indices[own] appendBytes:all + faces[i].firstIndex length:4 * (NSUInteger)faces[i].indexCount];
    }
    for (NSNumber *own in colours)
    {
        id<MTLBuffer> buffer = bufferWith(device, indices[own]);
        if (!buffer) return NO;
        [sorted addObject:buffer];
        [indices removeObjectForKey:own];
    }
    buffers.colours = colours;
    buffers.indices = sorted;
    return colours.count > 0;
}

/* nil for a mesh without triangles, or without a GPU. */
static SWMeshBuffers *buffersOf(SWMesh *mesh)
{
    static const char key;
    static id<MTLDevice> device;
    static dispatch_once_t once;
    dispatch_once(&once, ^{ device = MTLCreateSystemDefaultDevice(); });
    @synchronized(mesh)
    {
        SWMeshBuffers *buffers = objc_getAssociatedObject(mesh, &key);
        if (buffers || !device) return buffers;
        @autoreleasepool
        {
            id<MTLBuffer> positions = bufferWith(device, mesh.positions), normals = bufferWith(device, mesh.normals);
            buffers = [SWMeshBuffers new];
            buffers.edges = bufferWith(device, mesh.edges);
            if (!positions || !normals || (mesh.edges.length && !buffers.edges) || !sortIndices(mesh, device, buffers)) return nil;
            buffers.positions = sourceOf(positions, SCNGeometrySourceSemanticVertex);
            buffers.normals = sourceOf(normals, SCNGeometrySourceSemanticNormal);
            [mesh dropData];
        }
        objc_setAssociatedObject(mesh, &key, buffers, OBJC_ASSOCIATION_RETAIN);
        return buffers;
    }
}

static void setBounds(SCNGeometry *geometry, SWMesh *mesh)
{
    SCNVector3 lower = SCNVector3FromFloat3(mesh.lower), upper = SCNVector3FromFloat3(mesh.upper);
    [geometry setBoundingBoxMin:&lower max:&upper];
}

/* One element for each colour of the mesh. */
static SCNGeometry *solidOf(SWMesh *mesh, SWColour colour, float opacity)
{
    SWMeshBuffers *buffers = buffersOf(mesh);
    if (!buffers) return nil;
    NSMutableArray *elements = [NSMutableArray array], *materials = [NSMutableArray array];
    SCNMaterial *only = colour != SWNoColour ? materialFor(colour, opacity) : nil;
    [buffers.indices enumerateObjectsUsingBlock:^(id<MTLBuffer> indices, NSUInteger i, BOOL *stop) {
        [elements addObject:[SCNGeometryElement geometryElementWithBuffer:indices primitiveType:SCNGeometryPrimitiveTypeTriangles
                                                           primitiveCount:indices.length / 12 bytesPerIndex:4]];
        [materials addObject:only ?: materialFor(buffers.colours[i].unsignedIntValue, opacity)];
    }];
    SCNGeometry *geometry = [SCNGeometry geometryWithSources:@[buffers.positions, buffers.normals] elements:elements];
    geometry.materials = materials;
    setBounds(geometry, mesh);
    return geometry;
}

static SCNGeometry *outlineOf(SWMesh *mesh)
{
    SWMeshBuffers *buffers = buffersOf(mesh);
    if (!buffers.edges) return nil;
    SCNGeometry *geometry = [SCNGeometry geometryWithSources:@[buffers.positions]
        elements:@[[SCNGeometryElement geometryElementWithBuffer:buffers.edges primitiveType:SCNGeometryPrimitiveTypeLine
                                                  primitiveCount:buffers.edges.length / 8 bytesPerIndex:4]]];
    setBounds(geometry, mesh);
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
    for (SWPlacedMesh *part in model.parts)
    {
        BOOL own = part.colour != SWNoColour;
        NSString *key = [NSString stringWithFormat:@"%p %x %f", part.mesh, part.colour, part.opacity];
        SCNGeometry *solid = solids[key] ?: (solids[key] = solidOf(part.mesh, part.colour, own ? part.opacity : part.mesh.opacity));
        if (!solid) continue;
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
    scene.lightingEnvironment.intensity = 0.8;
    SCNNode *camera = [SCNNode node];
    camera.name = cameraName;
    camera.camera = [SCNCamera camera];
    camera.camera.usesOrthographicProjection = YES;
    camera.camera.zNear = 0.01;
    camera.camera.zFar = 20;
    SCNNode *lights = [SCNNode node];
    lights.name = lightsName;
    [lights addChildNode:light(SCNLightTypeDirectional, 330, simd_make_float3(-0.45, 0.9, 1))];
    [lights addChildNode:light(SCNLightTypeDirectional, 110, simd_make_float3(0.9, -0.2, 0.6))];
    [scene.rootNode addChildNode:lights];
    [scene.rootNode addChildNode:camera];
    SWShowAll(scene, model, SWViewIsometric, CGSizeMake(1, 1));
    return scene;
}

void SWTurnLights(SCNScene *scene, SCNNode *camera)
{
    SCNNode *lights = [scene.rootNode childNodeWithName:lightsName recursively:NO];
    simd_quatf turn = camera.presentationNode.simdOrientation;
    if (fabsf(simd_dot(turn.vector, lights.simdOrientation.vector)) < 0.999999f) lights.simdOrientation = turn;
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
    [scene.rootNode childNodeWithName:lightsName recursively:NO].simdOrientation = camera.simdOrientation;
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
