#import <Foundation/Foundation.h>
#import <simd/simd.h>

NS_ASSUME_NONNULL_BEGIN

/* The display mesh SOLIDWORKS 2015 and later stores in a part or an assembly: what its own viewers show
 * before any geometry is loaded. Nothing here needs SOLIDWORKS, and no other file is read. */

/* Colours as SOLIDWORKS writes them, 0x00BBGGRR; SWNoColour for what takes the colour of its owner. */
typedef uint32_t SWColour;
enum { SWNoColour = 0xffffffff };

/* A face: its triangles and its own colour. */
typedef struct
{
    uint32_t firstIndex, indexCount;
    SWColour colour;
} SWFace;

/* Empty data that gives its pages back to the system as soon as it is freed. malloc keeps them, which for the meshes
 * of a large assembly are hundreds of megabytes. */
NSMutableData *SWPagedData(void);

@interface SWMesh : NSObject
@property (readonly) NSData *positions; /* packed float x, y, z in metres */
@property (readonly) NSData *normals;   /* the same layout */
@property (readonly) NSData *indices;   /* uint32_t triangles */
@property (readonly) NSData *faces;     /* SWFace */
@property (readonly) NSData *edges;     /* uint32_t pairs: the outlines of the faces */
@property (readonly) SWColour colour;   /* of the part */
@property (readonly) float opacity;
@property (readonly) simd_float3 lower, upper;
@property (readonly) NSUInteger triangles;
/* Someone else, such as the GPU, has the data now: free it. Only colour, opacity, bounds and the number of triangles are
 * left. */
- (void)dropData;
@end

@interface SWPlacedMesh : NSObject
@property (readonly) SWMesh *mesh;
@property (readonly) simd_float4x4 transform;
@property (readonly) SWColour colour; /* of the component, over every colour of the part */
@property (readonly) float opacity;
@end

@interface SWStoredModel : NSObject
@property (readonly) NSArray<SWPlacedMesh *> *parts;
@property (readonly) NSUInteger triangles; /* drawn: shared meshes count for each use */
@property (readonly) simd_float3 lower, upper;
/* SOLIDWORKS stores some faces without triangles, and some components without a mesh. NO if there are so many
 * that the model looks broken. */
@property (readonly) BOOL complete;

/* nil when the file holds no mesh (drawings, SOLIDWORKS 2014 and earlier, a document saved without its
 * display data), or when it has more than `limit` different triangles or five times as many to draw. */
+ (nullable instancetype)modelWithURL:(NSURL *)url triangleLimit:(NSUInteger)limit;
@end

NS_ASSUME_NONNULL_END
