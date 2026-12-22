#import <PDFKit/PDFKit.h>

NS_ASSUME_NONNULL_BEGIN

/* The sheets of a drawing under each other on white paper. A sheet fits the view until the user zooms:
 * a pinch or a scroll with Command; double-click to fit again. */
@interface SWDrawingView : PDFView
@property (nonatomic) BOOL incomplete; /* says under the sheets that a part of the drawing is missing */
@property (nonatomic, copy) NSArray<NSString *> *languages; /* of that note; those of macOS */
@end

NS_ASSUME_NONNULL_END
