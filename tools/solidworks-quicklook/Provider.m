#import "StoredPreview.h"

/* Fills the whole context: Quick Look hands a bitmap of contextSize x scale pixels, and whether its
 * transform already includes the scale differs, so go from the bitmap's pixels to user space. */
static void drawFilling(CGContextRef context, CGImageRef image)
{
    CGRect pixels = CGRectMake(0, 0, CGBitmapContextGetWidth(context), CGBitmapContextGetHeight(context));
    CGRect target = pixels.size.width > 0 ? CGContextConvertRectToUserSpace(context, pixels)
                                           : CGContextGetClipBoundingBox(context);
    CGContextSetInterpolationQuality(context, kCGInterpolationHigh);
    CGContextDrawImage(context, target, image);
}

static NSError *missingImage(void)
{
    return [NSError errorWithDomain:@"local.solidworks2025.quicklook" code:1
                            userInfo:@{NSLocalizedDescriptionKey: @"The file holds no stored SOLIDWORKS preview image."}];
}

#if SW_THUMBNAIL
#import <QuickLookThumbnailing/QuickLookThumbnailing.h>

@interface SWThumbnailProvider : QLThumbnailProvider
@end

@implementation SWThumbnailProvider
- (void)provideThumbnailForFileRequest:(QLFileThumbnailRequest *)request
                      completionHandler:(void (^)(QLThumbnailReply *, NSError *))completion
{
    id stored = CFBridgingRelease(SWCopyStoredPreview(request.fileURL));
    if (!stored)
    {
        completion(nil, missingImage());
        return;
    }

    /* SOLIDWORKS draws the model small on a 640x480 canvas: an icon shows just the model. */
    id image = CFBridgingRelease(SWCopyTrimmedImage((__bridge CGImageRef)stored));
    CGImageRef pixels = (__bridge CGImageRef)image;
    CGFloat width = CGImageGetWidth(pixels), height = CGImageGetHeight(pixels);
    CGFloat scale = MIN(request.maximumSize.width / width, request.maximumSize.height / height);
    CGSize size = CGSizeMake(MAX(1, floor(width * scale)), MAX(1, floor(height * scale)));
    completion([QLThumbnailReply replyWithContextSize:size drawingBlock:^BOOL(CGContextRef context) {
        drawFilling(context, (__bridge CGImageRef)image);
        return YES;
    }], nil);
}
@end

#else
#import <QuickLookUI/QuickLookUI.h>

@interface SWPreviewProvider : QLPreviewProvider <QLPreviewingController>
@end

@implementation SWPreviewProvider
- (void)providePreviewForFileRequest:(QLFilePreviewRequest *)request
                  completionHandler:(void (^)(QLPreviewReply *, NSError *))completion
{
    id image = CFBridgingRelease(SWCopyStoredPreview(request.fileURL));
    if (!image)
    {
        completion(nil, missingImage());
        return;
    }

    CGImageRef pixels = (__bridge CGImageRef)image;
    CGSize size = CGSizeMake(CGImageGetWidth(pixels), CGImageGetHeight(pixels));
    QLPreviewReply *reply = [[QLPreviewReply alloc] initWithContextSize:size isBitmap:YES
        drawingBlock:^BOOL(CGContextRef context, QLPreviewReply *unused, NSError **error) {
            drawFilling(context, (__bridge CGImageRef)image);
            return YES;
        }];
    reply.title = request.fileURL.lastPathComponent;
    completion(reply, nil);
}
@end
#endif

extern int NSExtensionMain(int argc, char *argv[]);

int main(int argc, char *argv[])
{
    return NSExtensionMain(argc, argv);
}
