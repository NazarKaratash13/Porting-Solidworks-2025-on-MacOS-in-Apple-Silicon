#import <Cocoa/Cocoa.h>
#import <QuickLookUI/QuickLookUI.h>
#import "ModelView.h"
#define main providerMain
#import "Provider.m"
#undef main

int main(int argc, char **argv)
{
    @autoreleasepool {
        if (argc != 2) return 2;
        [NSApplication sharedApplication];
        SWPreviewController *controller = [SWPreviewController new];
        __block BOOL finished = NO;
        __block NSError *reported = nil;
        [controller preparePreviewOfFileAtURL:[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]] completionHandler:^(NSError *error) {
            reported = error;
            finished = YES;
        }];
        NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:20];
        while (!finished && deadline.timeIntervalSinceNow > 0) {
            [[NSRunLoop mainRunLoop] runMode:NSDefaultRunLoopMode beforeDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
        }
        if (!finished) { printf("timeout\n"); return 3; }
        if (reported) { printf("error %ld\n", (long)reported.code); return 4; }
        for (NSView *view in controller.view.subviews) {
            if ([view isKindOfClass:[SWModelView class]]) {
                SWModelView *modelView = (SWModelView *)view;
                SWStoredModel *model = modelView.model;
                modelView.standardView = SWViewFront;
                if (modelView.standardView != SWViewFront) return 8;
                modelView.standardView = SWViewIsometric;
                CGImageRef image = SWCopyModelImage(model, CGSizeMake(256, 256));
                uint8_t pixels[256 * 256 * 4] = {0};
                CGColorSpaceRef colors = CGColorSpaceCreateDeviceRGB();
                CGContextRef ctx = CGBitmapContextCreate(pixels, 256, 256, 8, 256 * 4, colors,
                                                          kCGImageAlphaPremultipliedLast | kCGBitmapByteOrder32Big);
                CGColorSpaceRelease(colors);
                if (!ctx || !image) return 7;
                CGContextDrawImage(ctx, CGRectMake(0, 0, 256, 256), image);
                CGContextRelease(ctx);
                unsigned int different = 0;
                for (unsigned int i = 4; i < sizeof(pixels); i += 4) {
                    if (memcmp(pixels, pixels + i, 4)) different++;
                }
                printf("model parts=%lu triangles=%lu complete=%d differing_pixels=%u image=%lux%lu\n", (unsigned long)model.parts.count,
                       (unsigned long)model.triangles, model.complete, different, image ? CGImageGetWidth(image) : 0,
                       image ? CGImageGetHeight(image) : 0);
                if (image) CGImageRelease(image);
                return model.complete && model.triangles && different > 100 ? 0 : 5;
            }
            if ([view isKindOfClass:[NSImageView class]]) { printf("image fallback\n"); return 0; }
        }
        return 6;
    }
}
