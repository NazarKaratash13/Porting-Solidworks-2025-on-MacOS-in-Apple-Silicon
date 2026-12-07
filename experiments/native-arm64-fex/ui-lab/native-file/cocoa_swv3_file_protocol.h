/* SPDX-License-Identifier: LGPL-2.1-or-later */
#import <Foundation/Foundation.h>

typedef NS_ENUM(NSInteger, SWV3FileOperation)
{
    SWV3FileOpen,
    SWV3FileSave
};

static const NSUInteger SWV3OpenMaxFiles = 16;

static NSString *swv3_file_key(SWV3FileOperation operation)
{
    switch (operation)
    {
        case SWV3FileOpen: return @"o";
        case SWV3FileSave: return @"s";
        default: return nil;
    }
}

/* No generic RunCommand dispatch from the menu. Save is exactly the guest's
 * regular File Save command. SOLIDWORKS owns every prompt and decision. */
static NSArray<NSString *> *swv3_file_arguments(SWV3FileOperation operation, NSArray<NSString *> *paths)
{
    NSString *bridge = @"C:\\sw-v3\\file-bridge.exe";
    switch (operation)
    {
        case SWV3FileOpen:
            if (!paths.count || paths.count > SWV3OpenMaxFiles) return nil;
            return [@[bridge, @"open"] arrayByAddingObjectsFromArray:paths];
        case SWV3FileSave:
            if (paths.count) return nil;
            return @[bridge, @"command", @"2"];
        default:
            return nil;
    }
}

static BOOL swv3_native_save_enabled(NSDictionary<NSString *, NSString *> *environment)
{
    return [environment[@"SWV3_NATIVE_SAVE"] isEqualToString:@"1"];
}
