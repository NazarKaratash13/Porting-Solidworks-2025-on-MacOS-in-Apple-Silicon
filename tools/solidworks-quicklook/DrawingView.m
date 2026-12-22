#import "DrawingView.h"

@implementation SWDrawingView
{
    BOOL _zoomed;
}

- (instancetype)initWithFrame:(NSRect)frame
{
    if (!(self = [super initWithFrame:frame])) return nil;
    self.displayMode = kPDFDisplaySinglePageContinuous;
    self.displaysPageBreaks = YES;
    self.backgroundColor = NSColor.clearColor;
    self.pageShadowsEnabled = YES;
    NSClickGestureRecognizer *twice = [[NSClickGestureRecognizer alloc] initWithTarget:self action:@selector(fitAgain:)];
    twice.numberOfClicksRequired = 2;
    [self addGestureRecognizer:twice];
    return self;
}

- (BOOL)mouseDownCanMoveWindow
{
    return NO;
}

- (void)setDocument:(PDFDocument *)document
{
    [super setDocument:document];
    _zoomed = NO;
    self.needsLayout = YES;
}

- (void)layout
{
    [super layout];
    if (!_zoomed) [self fit];
}

/* A whole sheet, not only its width (which autoScales gives). */
- (void)fit
{
    PDFPage *page = self.currentPage ?: [self.document pageAtIndex:0];
    if (!page || self.bounds.size.width < 1 || self.bounds.size.height < 1) return;
    NSSize paper = [self rowSizeForPage:page];
    CGFloat now = self.scaleFactor;
    CGFloat scale = MIN(self.bounds.size.width * now / MAX(paper.width, 1), self.bounds.size.height * now / MAX(paper.height, 1));
    self.minScaleFactor = scale / 4;
    self.maxScaleFactor = MAX(scale * 40, 8);
    if (fabs(scale - now) > 1e-4 * now) self.scaleFactor = scale;
}

- (void)magnifyWithEvent:(NSEvent *)event
{
    _zoomed = YES;
    [super magnifyWithEvent:event];
}

- (void)scrollWheel:(NSEvent *)event
{
    if (!(event.modifierFlags & NSEventModifierFlagCommand))
    {
        [super scrollWheel:event];
        return;
    }
    _zoomed = YES;
    CGFloat step = event.hasPreciseScrollingDeltas ? 0.004 : 0.06;
    self.scaleFactor = MIN(MAX(self.scaleFactor * exp(event.scrollingDeltaY * step), self.minScaleFactor), self.maxScaleFactor);
}

- (void)fitAgain:(id)sender
{
    _zoomed = NO;
    [self fit];
}
@end
