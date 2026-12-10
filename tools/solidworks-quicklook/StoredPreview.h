#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>

CGImageRef _Nullable SWCopyStoredPreview(NSURL * _Nonnull url) CF_RETURNS_RETAINED;
/* The image cropped to its content (with a margin) when it sits on a wide plain background. */
CGImageRef _Nonnull SWCopyTrimmedImage(CGImageRef _Nonnull image) CF_RETURNS_RETAINED;
