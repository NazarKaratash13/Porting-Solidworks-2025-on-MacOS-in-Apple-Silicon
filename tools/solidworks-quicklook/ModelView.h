#import <AppKit/AppKit.h>
#import "ModelScene.h"

NS_ASSUME_NONNULL_BEGIN

/* A model to turn with the mouse or the trackpad, with buttons for the standard views. A view too small
 * for them shows only the model. */
@interface SWModelView : NSView
@property (nonatomic, nullable) SWStoredModel *model;
/* The same with its scene (SWSceneWithModel), which takes a while for a large assembly: make it in the
 * background. A scene is for one view at a time. */
- (void)showModel:(SWStoredModel *)model scene:(SCNScene *)scene NS_SWIFT_NAME(show(_:scene:));
@property (nonatomic) BOOL showsControls; /* YES */
@property (nonatomic) SWView standardView;
@property (nonatomic, copy) NSArray<NSString *> *languages; /* of the tooltips; those of macOS */
@end

NS_ASSUME_NONNULL_END
