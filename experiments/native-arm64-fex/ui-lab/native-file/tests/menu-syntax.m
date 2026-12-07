#import "../cocoa_swv3_open.h"

#if defined(__arm64__)
@interface SWV3MenuActions : NSObject
@end
@implementation SWV3MenuActions
- (void)installInMenu:(NSMenu *)menu
{
    swv3_open_install_menu(menu, self, @selector(swv3OpenMacFiles:), @selector(swv3SaveMacFile:));
}
- (void)swv3OpenMacFiles:(id)sender
{
    (void)sender;
    swv3_open_show_panel();
}
- (void)swv3SaveMacFile:(id)sender
{
    (void)sender;
    swv3_save_in_cad();
}
@end
#endif
