#import "ModelScene.h"
#import "StoredPreview.h"

/* More triangles than this take too long, or too much memory, for a look at a file. */
static const NSUInteger maxTriangles = 6000000;

/* nil if the stored picture shows more than what is left of the model. */
static SWStoredModel *modelOf(NSURL *url)
{
    SWStoredModel *model = [SWStoredModel modelWithURL:url triangleLimit:maxTriangles];
    return model.complete ? model : nil;
}

static NSError *missingImage(void)
{
    return [NSError errorWithDomain:@"local.solidworks2025.quicklook" code:1
                            userInfo:@{NSLocalizedDescriptionKey: @"The file holds no stored SOLIDWORKS preview image."}];
}

#if SW_THUMBNAIL
#import <QuickLookThumbnailing/QuickLookThumbnailing.h>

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

@interface SWThumbnailProvider : QLThumbnailProvider
@end

@implementation SWThumbnailProvider
- (void)provideThumbnailForFileRequest:(QLFileThumbnailRequest *)request
                      completionHandler:(void (^)(QLThumbnailReply *, NSError *))completion
{
    /* The model itself, sharp at any size; the stored picture for drawings and files without a mesh. */
    SWStoredModel *model = modelOf(request.fileURL);
    if (model)
    {
        CGFloat aspect = MIN(MAX(SWModelAspect(model), 0.25), 4);
        CGSize most = request.maximumSize;
        CGSize size = CGSizeMake(MAX(1, floor(MIN(most.width, most.height * aspect))),
                                 MAX(1, floor(MIN(most.height, most.width / aspect))));
        id drawn = CFBridgingRelease(SWCopyModelImage(model, CGSizeMake(ceil(size.width * request.scale), ceil(size.height * request.scale))));
        if (drawn)
        {
            completion([QLThumbnailReply replyWithContextSize:size drawingBlock:^BOOL(CGContextRef context) {
                drawFilling(context, (__bridge CGImageRef)drawn);
                return YES;
            }], nil);
            return;
        }
    }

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
#import "ModelView.h"
#import <QuickLookUI/QuickLookUI.h>

@interface SWPreviewController : NSViewController <QLPreviewingController>
@end

@implementation SWPreviewController
- (void)loadView
{
    self.view = [[NSView alloc] initWithFrame:NSMakeRect(0, 0, 800, 600)];
}

- (void)preparePreviewOfFileAtURL:(NSURL *)url completionHandler:(void (^)(NSError *))completion
{
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        SWStoredModel *model = modelOf(url);
        SCNScene *scene = model ? SWSceneWithModel(model, YES) : nil;
        id image = model ? nil : CFBridgingRelease(SWCopyStoredPreview(url));
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!model && !image)
            {
                completion(missingImage());
                return;
            }
            NSView *view;
            if (model)
            {
                SWModelView *shown = [[SWModelView alloc] initWithFrame:self.view.bounds];
                [shown showModel:model scene:scene];
                view = shown;
            }
            else
            {
                CGImageRef pixels = (__bridge CGImageRef)image;
                NSSize size = NSMakeSize(CGImageGetWidth(pixels), CGImageGetHeight(pixels));
                NSImageView *shown = [NSImageView imageViewWithImage:[[NSImage alloc] initWithCGImage:pixels size:size]];
                shown.imageScaling = NSImageScaleProportionallyUpOrDown;
                [shown setContentCompressionResistancePriority:1 forOrientation:NSLayoutConstraintOrientationHorizontal];
                [shown setContentCompressionResistancePriority:1 forOrientation:NSLayoutConstraintOrientationVertical];
                shown.frame = self.view.bounds;
                self.preferredContentSize = size;
                view = shown;
            }
            view.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
            for (NSView *old in self.view.subviews.copy) [old removeFromSuperview];
            [self.view addSubview:view];
            completion(nil);
        });
    });
}
@end
#endif

extern int NSExtensionMain(int argc, char *argv[]);

int main(int argc, char *argv[])
{
    return NSExtensionMain(argc, argv);
}
