#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurface.h>
#import <xpc/xpc.h>
#import <unistd.h>
#import "SurfaceProbe.h"

#define SURFACE_SERVICE "local.swv3.native.surface-lab"

static id<MTLTexture> surface_texture(id<MTLDevice> device, IOSurfaceRef surface, MTLTextureUsage usage)
{
    MTLTextureDescriptor *descriptor = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:IOSurfaceGetWidth(surface) height:IOSurfaceGetHeight(surface) mipmapped:NO];
    descriptor.storageMode = MTLStorageModeShared;
    descriptor.usage = usage;
    return [device newTextureWithDescriptor:descriptor iosurface:surface plane:0];
}

#ifdef SW_SURFACE_PRODUCER
static void render_surface(xpc_connection_t peer, xpc_object_t request, id<MTLDevice> device,
                           id<MTLCommandQueue> queue)
{
    xpc_object_t reply = xpc_dictionary_create_reply(request);
    if (!reply) return;
    size_t width = xpc_dictionary_get_uint64(request, "width");
    size_t height = xpc_dictionary_get_uint64(request, "height");
    uint64_t generation = xpc_dictionary_get_uint64(request, "generation");
    if (!width || !height || width > 1024 || height > 1024 || (generation != 1 && generation != 2))
    {
        xpc_dictionary_set_string(reply, "error", "invalid extent or generation");
        xpc_connection_send_message(peer, reply);
        return;
    }
    size_t row = IOSurfaceAlignProperty(kIOSurfaceBytesPerRow, width * 4);
    NSDictionary *properties = @{
        (__bridge NSString *)kIOSurfaceWidth: @(width),
        (__bridge NSString *)kIOSurfaceHeight: @(height),
        (__bridge NSString *)kIOSurfaceBytesPerElement: @4,
        (__bridge NSString *)kIOSurfaceBytesPerRow: @(row),
        (__bridge NSString *)kIOSurfacePixelFormat: @(0x42475241u)
    };
    IOSurfaceRef surface = IOSurfaceCreate((__bridge CFDictionaryRef)properties);
    id<MTLTexture> texture = surface ? surface_texture(device, surface, MTLTextureUsageRenderTarget) : nil;
    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = texture;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = generation == 1
        ? MTLClearColorMake(1, 0, 1, 1) : MTLClearColorMake(0, 1, 0, 1);
    id<MTLRenderCommandEncoder> encoder = texture ? [buffer renderCommandEncoderWithDescriptor:pass] : nil;
    if (!encoder)
    {
        if (surface) CFRelease(surface);
        xpc_dictionary_set_string(reply, "error", "Metal could not encode the producer pass");
        xpc_connection_send_message(peer, reply);
        return;
    }
    [encoder endEncoding];
    [buffer addCompletedHandler:^(id<MTLCommandBuffer> finished) {
        if (finished.status == MTLCommandBufferStatusCompleted)
        {
            xpc_dictionary_set_value(reply, "surface", IOSurfaceCreateXPCObject(surface));
            xpc_dictionary_set_uint64(reply, "id", IOSurfaceGetID(surface));
            xpc_dictionary_set_uint64(reply, "generation", generation);
            xpc_dictionary_set_int64(reply, "producer_pid", getpid());
        }
        else xpc_dictionary_set_string(reply, "error", "producer GPU command failed");
        xpc_connection_send_message(peer, reply);
        CFRelease(surface);
    }];
    [buffer commit];
}

static void accept_peer(xpc_connection_t peer)
{
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    id<MTLCommandQueue> queue = [device newCommandQueue];
    xpc_connection_set_event_handler(peer, ^(xpc_object_t event) {
        if (xpc_get_type(event) == XPC_TYPE_DICTIONARY) render_surface(peer, event, device, queue);
    });
    xpc_connection_resume(peer);
}

int main(void)
{
    @autoreleasepool { xpc_main(accept_peer); }
    return 0;
}
#else
static xpc_object_t request_frame(xpc_connection_t connection, size_t width, size_t height, uint64_t generation)
{
    xpc_object_t request = xpc_dictionary_create(NULL, NULL, 0);
    xpc_dictionary_set_uint64(request, "width", width);
    xpc_dictionary_set_uint64(request, "height", height);
    xpc_dictionary_set_uint64(request, "generation", generation);
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    __block xpc_object_t reply;
    xpc_connection_send_message_with_reply(connection, request, dispatch_get_global_queue(QOS_CLASS_DEFAULT, 0),
        ^(xpc_object_t result) { reply = result; dispatch_semaphore_signal(done); });
    if (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC))) return nil;
    return reply;
}

static BOOL verify_frame(id<MTLDevice> device, id<MTLCommandQueue> queue, id<MTLComputePipelineState> pipeline,
                         xpc_connection_t connection, size_t width, size_t height, uint64_t generation,
                         id<MTLTexture> __strong *retained)
{
    xpc_object_t reply = request_frame(connection, width, height, generation);
    if (!reply || xpc_get_type(reply) != XPC_TYPE_DICTIONARY)
    {
        if (reply)
        {
            char *description = xpc_copy_description(reply);
            fprintf(stderr, "surface XPC reply: %s\n", description);
            free(description);
        }
        return NO;
    }
    xpc_object_t value = xpc_dictionary_get_value(reply, "surface");
    if (!value || xpc_dictionary_get_uint64(reply, "generation") != generation ||
        xpc_dictionary_get_int64(reply, "producer_pid") == getpid()) return NO;
    IOSurfaceRef surface = IOSurfaceLookupFromXPCObject(value);
    if (!surface) return NO;
    uint32_t id_value = IOSurfaceGetID(surface);
    IOSurfaceRef old_surface = (*retained).iosurface;
    BOOL distinct = !old_surface || IOSurfaceGetID(old_surface) != id_value;
    BOOL correct_surface = distinct && IOSurfaceGetWidth(surface) == width && IOSurfaceGetHeight(surface) == height &&
                           id_value == xpc_dictionary_get_uint64(reply, "id");
    id<MTLTexture> texture = correct_surface ? surface_texture(device, surface, MTLTextureUsageShaderRead) : nil;
    CFRelease(surface);
    id<MTLBuffer> scalar = [device newBufferWithLength:sizeof(uint32_t) options:MTLResourceStorageModeShared];
    if (!texture || !scalar) return NO;
    *(uint32_t *)scalar.contents = 0;
    uint32_t expected = (uint32_t)generation;
    id<MTLCommandBuffer> buffer = [queue commandBuffer];
    id<MTLComputeCommandEncoder> encoder = [buffer computeCommandEncoder];
    if (!encoder) return NO;
    [encoder setComputePipelineState:pipeline];
    [encoder setTexture:texture atIndex:0];
    [encoder setBuffer:scalar offset:0 atIndex:0];
    [encoder setBytes:&expected length:sizeof(expected) atIndex:1];
    [encoder dispatchThreads:MTLSizeMake(width, height, 1) threadsPerThreadgroup:MTLSizeMake(8, 4, 1)];
    [encoder endEncoding];
    dispatch_semaphore_t completion = dispatch_semaphore_create(0);
    [buffer addCompletedHandler:^(id<MTLCommandBuffer> finished) {
        (void)finished;
        dispatch_semaphore_signal(completion);
    }];
    [buffer commit];
    if (dispatch_semaphore_wait(completion, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC))) return NO;
    if (buffer.status != MTLCommandBufferStatusCompleted || *(uint32_t *)scalar.contents) return NO;
    *retained = texture;
    printf("{\"generation\":%llu,\"width\":%zu,\"height\":%zu,\"surface_id\":%u,"
           "\"producer_pid\":%lld,\"consumer_pid\":%d,\"diagnostic_readback_bytes\":4}\n",
           generation, width, height, id_value, xpc_dictionary_get_int64(reply, "producer_pid"), getpid());
    return YES;
}

int SWRunSurfaceProbe(void)
{
    @autoreleasepool
    {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        id<MTLCommandQueue> queue = [device newCommandQueue];
        NSError *error = nil;
        NSString *shader = @"#include <metal_stdlib>\nusing namespace metal;"
            "kernel void verify(texture2d<float, access::read> src [[texture(0)]],"
            "device atomic_uint &failed [[buffer(0)]], constant uint &gen [[buffer(1)]],"
            "uint2 pos [[thread_position_in_grid]]) {"
            "float4 expected = gen == 1 ? float4(1,0,1,1) : float4(0,1,0,1);"
            "if (any(abs(src.read(pos)-expected) > 0.01))"
            "atomic_fetch_or_explicit(&failed, 1u, memory_order_relaxed); }";
        id<MTLLibrary> library = [device newLibraryWithSource:shader options:nil error:&error];
        id<MTLFunction> function = [library newFunctionWithName:@"verify"];
        id<MTLComputePipelineState> pipeline = function ? [device newComputePipelineStateWithFunction:function error:&error] : nil;
        if (!pipeline || !queue)
        {
            fprintf(stderr, "Metal validation setup: %s\n", error.localizedDescription.UTF8String ?: "unavailable");
            return 2;
        }
        xpc_connection_t connection = xpc_connection_create(SURFACE_SERVICE, NULL);
        xpc_connection_set_event_handler(connection, ^(xpc_object_t event) { (void)event; });
        xpc_connection_resume(connection);
        xpc_object_t negative = request_frame(connection, 0, 24, 1);
        id<MTLTexture> retained = nil;
        BOOL passed = negative && xpc_get_type(negative) == XPC_TYPE_DICTIONARY &&
            xpc_dictionary_get_string(negative, "error") &&
            verify_frame(device, queue, pipeline, connection, 32, 24, 1, &retained) &&
            verify_frame(device, queue, pipeline, connection, 65, 37, 2, &retained);
        xpc_connection_cancel(connection);
        if (!passed) fputs("IOSurface transport validation failed.\n", stderr);
        return passed ? 0 : 1;
    }
}
#endif
