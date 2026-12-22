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
    NSTextField *_note;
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
