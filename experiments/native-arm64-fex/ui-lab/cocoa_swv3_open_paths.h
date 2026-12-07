/* SPDX-License-Identifier: LGPL-2.1-or-later */
#import <Foundation/Foundation.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static NSString *swv3_open_canonical(NSString *path, BOOL directory)
{
    char resolved[PATH_MAX];
    struct stat status;

    if (![path isAbsolutePath] || !realpath(path.fileSystemRepresentation, resolved) ||
        stat(resolved, &status) || !(directory ? S_ISDIR(status.st_mode) : S_ISREG(status.st_mode)))
        return nil;
    return [[NSFileManager defaultManager] stringWithFileSystemRepresentation:resolved length:strlen(resolved)];
}

static NSString *swv3_open_drive(NSString *value)
{
    if (value.length != 1) return nil;
    unichar letter = [value characterAtIndex:0];
    if (letter >= 'a' && letter <= 'z') letter -= 'a' - 'A';
    if (letter < 'A' || letter > 'Y' || letter == 'C') return nil;
    return [NSString stringWithFormat:@"%C", letter];
}

/* Never create/rewrite a mount. Only use the single preexisting mapping
 * whose target exactly matches the explicitly configured root. */
static NSString *swv3_open_root(NSString *prefix, NSString *configured, NSString *drive)
{
    if (!prefix || !drive) return nil;
    NSString *root = swv3_open_canonical(configured, YES);
    NSString *home = swv3_open_canonical(NSHomeDirectory(), YES);
    if (!root || [root isEqualToString:@"/"] || [root isEqualToString:home] ||
        [root isEqualToString:@"/Users"] || [root isEqualToString:@"/Volumes"] ||
        (home && [home hasPrefix:[root stringByAppendingString:@"/"]]))
        return nil;

    NSString *devices = [prefix stringByAppendingPathComponent:@"dosdevices"];
    if (![[swv3_open_canonical(devices, YES) ?: @"" stringByAppendingString:@"/"]
          isEqualToString:[devices stringByAppendingString:@"/"]])
        return nil;
    NSString *mount = [devices stringByAppendingPathComponent:
        [drive.lowercaseString stringByAppendingString:@":"]];
    if (![[[NSFileManager defaultManager] destinationOfSymbolicLinkAtPath:mount error:NULL] length])
        return nil;
    NSString *mapped = swv3_open_canonical(mount, YES);
    return [mapped isEqualToString:root] ? root : nil;
}

static BOOL swv3_open_extension(NSString *path)
{
    NSString *suffix = path.pathExtension.lowercaseString;
    return [@[@"sldprt", @"sldasm", @"slddrw"] containsObject:suffix];
}

static NSString *swv3_open_windows_path(NSURL *url, NSString *root, NSString *drive)
{
    if (!url.isFileURL || (url.host.length && ![url.host isEqualToString:@"localhost"]) ||
        !root || !drive || !swv3_open_extension(url.path))
        return nil;

    NSString *file = swv3_open_canonical(url.path, NO);
    NSString *boundary = [root stringByAppendingString:@"/"];
    if (![file hasPrefix:boundary] || !swv3_open_extension(file)) return nil;

    NSString *relative = [file substringFromIndex:boundary.length];
    NSCharacterSet *invalid = [NSCharacterSet characterSetWithCharactersInString:@"<>:\"\\|?*"];
    NSCharacterSet *controls = [NSCharacterSet controlCharacterSet];
    for (NSString *piece in [relative componentsSeparatedByString:@"/"])
        if (!piece.length || [piece hasSuffix:@"."] || [piece hasSuffix:@" "] ||
            [piece rangeOfCharacterFromSet:invalid].location != NSNotFound ||
            [piece rangeOfCharacterFromSet:controls].location != NSNotFound)
            return nil;

    return [NSString stringWithFormat:@"%@:\\%@", drive,
        [relative stringByReplacingOccurrencesOfString:@"/" withString:@"\\"]];
}
