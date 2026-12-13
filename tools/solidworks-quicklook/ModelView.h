#import <AppKit/AppKit.h>
#import "ModelScene.h"

NS_ASSUME_NONNULL_BEGIN

/* A model to turn with the mouse or the trackpad, with buttons for the standard views. A view too small
 * for them shows only the model. */
@interface SWModelView : NSView
@property (nonatomic, nullable) SWStoredModel *model;
@property (nonatomic) BOOL showsControls; /* YES */
@property (nonatomic) SWView standardView;
@property (nonatomic, copy) NSArray<NSString *> *languages; /* of the tooltips; those of macOS */
@end

NS_ASSUME_NONNULL_END
