#import "DrawingView.h"

static NSString *incompleteNote(NSArray<NSString *> *languages)
{
    NSDictionary<NSString *, NSString *> *notes = @{
        @"en": @"Part of the drawing is not shown",
        @"de": @"Ein Teil der Zeichnung wird nicht angezeigt",
        @"es": @"Parte del dibujo no se muestra",
        @"fi": @"Osaa piirustuksesta ei näytetä",
        @"fr": @"Une partie de la mise en plan n’est pas affichée",
        @"it": @"Una parte del disegno non è visualizzata",
        @"ja": @"図面の一部は表示されていません",
        @"ko": @"도면의 일부가 표시되지 않습니다",
        @"pl": @"Część rysunku nie jest widoczna",
        @"pt-BR": @"Parte do desenho não é exibida",
        @"ru": @"Часть чертежа не показана",
        @"uk": @"Частину креслення не показано",
        @"zh-Hans": @"工程图的部分内容未显示",
        @"zh-Hant": @"工程圖的部分內容未顯示",
    };
    NSString *language = [NSBundle preferredLocalizationsFromArray:notes.allKeys
                                                    forPreferences:languages].firstObject;
    return notes[language] ?: notes[@"en"];
}

@implementation SWDrawingView
{
    BOOL _zoomed;
    CGFloat _fitted; /* the scale that shows a whole sheet; 0 until it is known */
    NSSize _shown;   /* the size of the view that the sheet was placed in */
    id _wheel;
    NSTextField *_note;
}

- (instancetype)initWithFrame:(NSRect)frame
{
    if (!(self = [super initWithFrame:frame])) return nil;
    self.displayMode = kPDFDisplaySinglePageContinuous;
    self.displaysPageBreaks = YES;
    self.backgroundColor = NSColor.clearColor;
    self.pageShadowsEnabled = YES;
    [NSNotificationCenter.defaultCenter addObserver:self selector:@selector(scaleChanged:)
                                               name:PDFViewScaleChangedNotification object:self];

    _note = [NSTextField labelWithString:@""];
    _note.font = [NSFont systemFontOfSize:NSFont.smallSystemFontSize];
    _note.drawsBackground = YES;
    _note.hidden = YES;
    _note.translatesAutoresizingMaskIntoConstraints = NO;
    [self addSubview:_note];
    [NSLayoutConstraint activateConstraints:@[
        [_note.centerXAnchor constraintEqualToAnchor:self.centerXAnchor],
        [_note.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-8],
        [_note.widthAnchor constraintLessThanOrEqualToAnchor:self.widthAnchor constant:-16],
    ]];
    [_note setContentCompressionResistancePriority:1 forOrientation:NSLayoutConstraintOrientationHorizontal];
    self.languages = NSLocale.preferredLanguages;
    return self;
}

- (void)setIncomplete:(BOOL)incomplete
{
    _incomplete = incomplete;
    _note.hidden = !incomplete;
}

- (void)setLanguages:(NSArray<NSString *> *)languages
{
    _languages = [languages copy];
    _note.stringValue = incompleteNote(_languages);
}

- (void)dealloc
{
    [NSNotificationCenter.defaultCenter removeObserver:self];
    if (_wheel) [NSEvent removeMonitor:_wheel];
}

/* The scroll view inside PDFView takes the wheel first, so a scroll with Command is caught before it. */
- (void)viewDidMoveToWindow
{
    [super viewDidMoveToWindow];
    if (_wheel) [NSEvent removeMonitor:_wheel];
    _wheel = nil;
    if (!self.window) return;
    __weak SWDrawingView *weak = self;
    _wheel = [NSEvent addLocalMonitorForEventsMatchingMask:NSEventMaskScrollWheel handler:^NSEvent *(NSEvent *event) {
        SWDrawingView *view = weak;
        if (!view || !(event.modifierFlags & NSEventModifierFlagCommand) || event.window != view.window) return event;
        NSView *under = [view.window.contentView hitTest:[view.window.contentView.superview convertPoint:event.locationInWindow fromView:nil]];
        if (![under isDescendantOf:view]) return event;
        CGFloat step = event.hasPreciseScrollingDeltas ? 0.004 : 0.06;
        view.scaleFactor = MIN(MAX(view.scaleFactor * exp(event.scrollingDeltaY * step), view.minScaleFactor), view.maxScaleFactor);
        return nil;
    }];
}

- (void)scaleChanged:(NSNotification *)change
{
    if (_fitted > 0) _zoomed = fabs(self.scaleFactor - _fitted) > 1e-3 * _fitted;
}

- (BOOL)mouseDownCanMoveWindow
{
    return NO;
}

- (void)setDocument:(PDFDocument *)document
{
    _fitted = 0;
    _shown = NSZeroSize;
    [super setDocument:document];
    _zoomed = NO;
    self.needsLayout = YES;
}

- (void)layout
{
    [super layout];
    if (_zoomed) return;
    BOOL place = !NSEqualSizes(_shown, self.bounds.size); /* otherwise the user may have scrolled */
    PDFPage *page = self.currentPage;
    [self fit];
    if (place) [self showWhole:page];
}

/* A whole sheet, not only its width (which autoScales gives). */
- (void)fit
{
    PDFPage *page = self.currentPage ?: [self.document pageAtIndex:0];
    if (!page || self.bounds.size.width < 1 || self.bounds.size.height < 1) return;
    /* Scroll bars that take room would cover the edges of the sheet. */
    self.documentView.enclosingScrollView.scrollerStyle = NSScrollerStyleOverlay;
    NSSize paper = [self rowSizeForPage:page];
    CGFloat now = self.scaleFactor;
    CGFloat scale = MIN(self.bounds.size.width * now / MAX(paper.width, 1), self.bounds.size.height * now / MAX(paper.height, 1));
    self.minScaleFactor = scale / 4;
    self.maxScaleFactor = MAX(scale * 40, 8);
    _fitted = scale;
    if (fabs(scale - now) > 1e-4 * now) self.scaleFactor = scale;
    _zoomed = NO;
}

/* The scale alone leaves the scroll position as it was, with the sheet cut by the edge of the view. */
- (void)showWhole:(PDFPage *)page
{
    page = page ?: [self.document pageAtIndex:0];
    NSView *sheets = self.documentView;
    NSClipView *clip = sheets.enclosingScrollView.contentView;
    if (!page || !clip) return;
    _shown = self.bounds.size;
    [self layoutDocumentView];
    NSRect sheet = [sheets convertRect:[self convertRect:[page boundsForBox:self.displayBox] fromPage:page] fromView:self];
    NSRect seen = clip.bounds;
    seen.origin = NSMakePoint(NSMidX(sheet) - seen.size.width / 2, NSMidY(sheet) - seen.size.height / 2);
    [clip scrollToPoint:[clip constrainBoundsRect:seen].origin];
    [sheets.enclosingScrollView reflectScrolledClipView:clip];
}

- (void)mouseDown:(NSEvent *)event
{
    if (event.clickCount != 2)
    {
        [super mouseDown:event];
        return;
    }
    PDFPage *page = self.currentPage;
    [self fit];
    [self showWhole:page];
}
@end
