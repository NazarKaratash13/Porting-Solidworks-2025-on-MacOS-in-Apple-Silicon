#import <PDFKit/PDFKit.h>

NS_ASSUME_NONNULL_BEGIN

/* The sheets of a drawing under each other on white paper. A sheet fits the view until the user zooms:
 * a pinch or a scroll with Command; double-click to fit again. */
@interface SWDrawingView : PDFView
@end

NS_ASSUME_NONNULL_END
