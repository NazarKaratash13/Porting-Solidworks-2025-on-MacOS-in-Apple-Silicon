#import <SceneKit/SceneKit.h>
#import "StoredModel.h"

NS_ASSUME_NONNULL_BEGIN

/* The model seen isometrically, as SOLIDWORKS does: lights, a camera that shows all of it and, with
 * `edges`, the outlines of its faces. The background stays clear. */
SCNScene *SWSceneWithModel(SWStoredModel *model, BOOL edges);
typedef NS_ENUM(NSInteger, SWView) { SWViewIsometric, SWViewFront, SWViewTop, SWViewRight };
/* Turn the camera to one of the standard views, with all of the model in a picture of this shape. */
void SWShowAll(SCNScene *scene, SWStoredModel *model, SWView view, CGSize size);
/* The lights turn with the viewer: no side of the model is ever in the dark. For each frame of a view that
 * the user turns. */
void SWTurnLights(SCNScene *scene, SCNNode *camera);
/* How wide the model is in the isometric view for its height. */
CGFloat SWModelAspect(SWStoredModel *model);
/* A picture with a clear background; NULL without a GPU. */
CGImageRef _Nullable SWCopyModelImage(SWStoredModel *model, CGSize pixels) CF_RETURNS_RETAINED;

NS_ASSUME_NONNULL_END
