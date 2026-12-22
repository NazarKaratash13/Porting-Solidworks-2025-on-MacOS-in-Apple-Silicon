#import "ModelView.h"

@interface SWSceneView : SCNView
@property BOOL moved;
@end

@implementation SWSceneView
- (BOOL)mouseDownCanMoveWindow
{
    return NO; /* also in a window that moves by its background */
}
- (BOOL)acceptsFirstResponder
{
    return NO; /* the space bar and the arrow keys belong to the window: Quick Look or the list of files */
}
- (void)mouseDragged:(NSEvent *)event
{
    self.moved = YES;
    [super mouseDragged:event];
}
- (void)magnifyWithEvent:(NSEvent *)event
{
    self.moved = YES;
    [super magnifyWithEvent:event];
}
- (void)scrollWheel:(NSEvent *)event
{
    self.moved = YES;
    if (event.hasPreciseScrollingDeltas)
    {
        [super scrollWheel:event];
        return;
    }
    /* A wheel zooms around the pointer, as in SOLIDWORKS: away from the user makes the model smaller. */
    SCNNode *camera = self.pointOfView;
    NSPoint pointer = [self convertPoint:event.locationInWindow fromView:nil];
    CGFloat before = camera.camera.orthographicScale;
    CGFloat after = MIN(MAX(before * exp(event.scrollingDeltaY * 0.06), 1e-5), 20);
    CGFloat shift = (before - after) * 2 / MAX(self.bounds.size.height, 1);
    simd_float3 move = simd_make_float3((float)((pointer.x - NSMidX(self.bounds)) * shift),
                                        (float)((pointer.y - NSMidY(self.bounds)) * shift), 0);
    camera.camera.orthographicScale = after;
    camera.simdPosition += simd_act(camera.simdOrientation, move);
}
@end

/* A cube with the side the view looks at filled in. */
static NSImage *cubeIcon(SWView view)
{
    NSImage *icon = [NSImage imageWithSize:NSMakeSize(17, 17) flipped:NO drawingHandler:^BOOL(NSRect rect) {
        NSPoint middle = {8.5, 8.5}, corner[6];
        for (int i = 0; i < 6; ++i)
            corner[i] = NSMakePoint(middle.x + 6.9 * cos(M_PI / 6 + i * M_PI / 3), middle.y + 6.9 * sin(M_PI / 6 + i * M_PI / 3));
        /* 0 right top, 1 top, 2 left top, 3 left bottom, 4 bottom, 5 right bottom */
        int sides[3][3] = {{2, 3, 4}, {0, 1, 2}, {4, 5, 0}}; /* front, top, right */
        [NSColor.blackColor set];
        for (int side = 0; side < 3; ++side)
        {
            NSBezierPath *path = [NSBezierPath bezierPath];
            [path moveToPoint:middle];
            for (int i = 0; i < 3; ++i) [path lineToPoint:corner[sides[side][i]]];
            [path closePath];
            path.lineWidth = 1.1;
            path.lineJoinStyle = NSLineJoinStyleRound;
            if (view == SWViewFront + side) [path fill];
            [path stroke];
        }
        return YES;
    }];
    icon.template = YES;
    return icon;
}

static NSArray<NSString *> *viewNames(NSArray<NSString *> *languages)
{
    NSDictionary<NSString *, NSArray<NSString *> *> *names = @{
        @"en": @[@"Isometric", @"Front", @"Top", @"Right"],
        @"ru": @[@"Изометрия", @"Спереди", @"Сверху", @"Справа"],
        @"uk": @[@"Ізометрія", @"Спереду", @"Зверху", @"Справа"],
        @"de": @[@"Isometrisch", @"Vorne", @"Oben", @"Rechts"],
        @"fr": @[@"Isométrique", @"Face", @"Dessus", @"Droite"],
        @"es": @[@"Isométrica", @"Alzado", @"Planta", @"Derecha"],
        @"pt": @[@"Isométrica", @"Frontal", @"Superior", @"Direita"],
        @"ja": @[@"等角投影", @"正面", @"平面", @"右側面"],
        @"zh": @[@"等轴测", @"前视", @"上视", @"右视"],
    };
    NSString *language = [NSBundle preferredLocalizationsFromArray:names.allKeys
                                                    forPreferences:languages].firstObject;
    return names[language] ?: names[@"en"];
}

@implementation SWModelView
{
    SWSceneView *_scene;
    NSSegmentedControl *_views;
    NSVisualEffectView *_bar;
}

- (instancetype)initWithFrame:(NSRect)frame
{
    if (!(self = [super initWithFrame:frame])) return nil;
    _showsControls = YES;
    _scene = [[SWSceneView alloc] initWithFrame:self.bounds options:@{SCNPreferLowPowerDeviceKey: @YES}];
    _scene.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    _scene.backgroundColor = NSColor.clearColor;
    _scene.antialiasingMode = SCNAntialiasingModeMultisampling4X;
    _scene.allowsCameraControl = YES;
    _scene.defaultCameraController.interactionMode = SCNInteractionModeOrbitArcball;
    _scene.defaultCameraController.inertiaEnabled = YES;
    [self addSubview:_scene];
    NSClickGestureRecognizer *twice = [[NSClickGestureRecognizer alloc] initWithTarget:self action:@selector(showAgain:)];
    twice.numberOfClicksRequired = 2;
    [_scene addGestureRecognizer:twice];

    _views = [NSSegmentedControl segmentedControlWithImages:@[cubeIcon(SWViewIsometric), cubeIcon(SWViewFront),
                                                              cubeIcon(SWViewTop), cubeIcon(SWViewRight)]
                                               trackingMode:NSSegmentSwitchTrackingMomentary target:self action:@selector(chooseView:)];
    for (NSInteger i = 0; i < _views.segmentCount; ++i) [_views setWidth:34 forSegment:i];
    self.languages = NSLocale.preferredLanguages;
    [_views sizeToFit];
    _bar = [[NSVisualEffectView alloc] initWithFrame:NSInsetRect(_views.bounds, -6, -5)];
    _bar.material = NSVisualEffectMaterialHUDWindow;
    _bar.blendingMode = NSVisualEffectBlendingModeWithinWindow;
    _bar.state = NSVisualEffectStateActive;
    _bar.wantsLayer = YES;
    _bar.layer.cornerRadius = 10;
    _bar.layer.masksToBounds = YES;
    _views.frameOrigin = NSMakePoint(6, 5);
    [_bar addSubview:_views];
    [self addSubview:_bar];
    return self;
}

- (void)setLanguages:(NSArray<NSString *> *)languages
{
    _languages = [languages copy];
    [viewNames(_languages) enumerateObjectsUsingBlock:^(NSString *name, NSUInteger i, BOOL *stop) {
        [self->_views setToolTip:name forSegment:i];
        [self->_views imageForSegment:i].accessibilityDescription = name;
    }];
}

- (void)setModel:(SWStoredModel *)model
{
    [self showModel:model scene:model ? SWSceneWithModel(model, YES) : nil];
}

- (void)showModel:(SWStoredModel *)model scene:(SCNScene *)scene
{
    _model = model;
    _scene.scene = scene;
    _scene.pointOfView = [_scene.scene.rootNode childNodeWithName:@"camera" recursively:NO];
    _scene.moved = NO;
    self.needsLayout = YES;
}

- (void)setShowsControls:(BOOL)shows
{
    _showsControls = shows;
    self.needsLayout = YES;
}

- (void)layout
{
    [super layout];
    NSSize bar = _bar.frame.size;
    _bar.hidden = !_model || !_showsControls || self.bounds.size.width < bar.width + 60 || self.bounds.size.height < 4 * bar.height;
    _bar.frameOrigin = NSMakePoint(round((self.bounds.size.width - bar.width) / 2), 14);
    if (_model && !_scene.moved) [self fit];
}

/* The first drag makes SceneKit look through a camera of its own. The standard views move the camera of the
 * scene, so it takes over from where the other one is. */
- (void)takeCameraBack
{
    SCNNode *shown = _scene.pointOfView;
    SCNNode *camera = [_scene.scene.rootNode childNodeWithName:@"camera" recursively:NO];
    if (!camera || shown == camera) return;
    [SCNTransaction begin];
    SCNTransaction.animationDuration = 0;
    if (shown.camera)
    {
        camera.simdWorldTransform = shown.presentationNode.simdWorldTransform;
        camera.camera.orthographicScale = shown.camera.orthographicScale;
    }
    _scene.pointOfView = camera;
    [SCNTransaction commit];
    [SCNTransaction flush]; /* the animation to the standard view starts from here */
}

/* All of the model, above the buttons. */
- (void)fit
{
    NSSize size = self.bounds.size;
    CGFloat taken = _bar.hidden ? 0 : NSMaxY(_bar.frame), free = MAX(size.height - taken, 1);
    SWShowAll(_scene.scene, _model, _standardView, NSMakeSize(size.width, free));
    SCNNode *camera = _scene.pointOfView;
    CGFloat unit = 2 * camera.camera.orthographicScale / free;
    camera.camera.orthographicScale = unit * size.height / 2;
    camera.simdPosition -= simd_act(camera.simdOrientation, simd_make_float3(0, (float)(unit * taken / 2), 0));
}

- (void)setStandardView:(SWView)view
{
    _standardView = view;
    if (!_model) return;
    [_scene.defaultCameraController stopInertia];
    [self takeCameraBack];
    _scene.moved = NO;
    [SCNTransaction begin];
    SCNTransaction.animationDuration = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceMotion ? 0 : 0.35;
    [self fit];
    [SCNTransaction commit];
}

- (void)chooseView:(NSSegmentedControl *)sender
{
    self.standardView = (SWView)sender.selectedSegment;
}

- (void)showAgain:(id)sender
{
    self.standardView = _standardView;
}
@end
