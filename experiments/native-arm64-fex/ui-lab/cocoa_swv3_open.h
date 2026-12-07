/* SPDX-License-Identifier: LGPL-2.1-or-later */
#import <Cocoa/Cocoa.h>
#include <unistd.h>
#include "cocoa_swv3_open_paths.h"

#if defined(__arm64__)
static BOOL swv3_open_busy; /* AppKit main thread only. */
static char swv3_open_menu_marker;

static BOOL swv3_open_is_target(void)
{
    NSString *pid = [[NSProcessInfo processInfo] environment][@"SWV3_NATIVE_OPEN_PID"];
    return [pid isEqualToString:[NSString stringWithFormat:@"%d", getpid()]];
}

static BOOL swv3_open_config(NSString **root_out, NSString **drive_out, NSString **prefix_out,
                              NSString **wine_out)
{
    NSDictionary *env = [NSProcessInfo processInfo].environment;
    NSString *runtime = swv3_open_canonical(env[@"SWV3_NATIVE_OPEN_RUNTIME"], YES);
    NSString *prefix = swv3_open_canonical(env[@"WINEPREFIX"], YES);
    NSString *drive = swv3_open_drive(env[@"SWV3_NATIVE_OPEN_DRIVE"]);
    NSString *root = swv3_open_root(prefix, env[@"SWV3_NATIVE_OPEN_ROOT"], drive);
    NSString *wine = [runtime stringByAppendingPathComponent:@"Contents/MacOS/wine"];
    NSString *server = [runtime stringByAppendingPathComponent:@"Contents/MacOS/wineserver"];
    NSString *bridge = [prefix stringByAppendingPathComponent:@"drive_c/sw-v3/file-bridge.exe"];
    if (![runtime.pathExtension.lowercaseString isEqualToString:@"app"] || !root ||
        ![swv3_open_canonical(wine, NO) isEqualToString:wine] ||
        ![swv3_open_canonical(server, NO) isEqualToString:server] ||
        ![swv3_open_canonical(env[@"WINESERVER"], NO) isEqualToString:server] ||
        ![swv3_open_canonical(bridge, NO) isEqualToString:bridge] ||
        ![swv3_open_canonical(env[@"SWV3_NATIVE_OPEN_BRIDGE"], NO) isEqualToString:bridge] ||
        ![[NSFileManager defaultManager] isExecutableFileAtPath:wine])
        return NO;

    *root_out = root; *drive_out = drive; *prefix_out = prefix; *wine_out = wine;
    return YES;
}

static void swv3_open_error(NSString *detail)
{
    NSAlert *alert = [[[NSAlert alloc] init] autorelease];
    alert.messageText = @"Couldn’t open in SOLIDWORKS";
    alert.informativeText = detail;
    [alert runModal];
}

static void swv3_open_start(NSArray<NSURL *> *urls)
{
    NSString *root, *drive, *prefix, *wine;
    if (!swv3_open_config(&root, &drive, &prefix, &wine))
    {
        swv3_open_busy = NO;
        swv3_open_error(@"The session’s file bridge or approved folder mapping is unavailable.");
        return;
    }
    NSMutableArray *arguments = [NSMutableArray arrayWithArray:@[@"C:\\sw-v3\\file-bridge.exe", @"open"]];
    for (NSURL *url in urls)
    {
        NSString *path = swv3_open_windows_path(url, root, drive);
        if (!path)
        {
            swv3_open_busy = NO;
            swv3_open_error(@"Select a SOLIDWORKS part, assembly, or drawing inside the approved folder.");
            return;
        }
        [arguments addObject:path];
    }
    if (!urls.count)
    {
        swv3_open_busy = NO;
        return;
    }

    NSTask *task = [[[NSTask alloc] init] autorelease];
    NSMutableDictionary *environment = [NSMutableDictionary dictionaryWithDictionary:[NSProcessInfo processInfo].environment];
    [environment removeObjectsForKeys:@[@"SWV3_NATIVE_OPEN_PID", @"COR_ENABLE_PROFILING",
        @"COR_PROFILER", @"COR_PROFILER_PATH", @"COR_PROFILER_PATH_64", @"COR_PROFILER_PATH_32"]];
    environment[@"WINEPREFIX"] = prefix;
    environment[@"WINEDEBUG"] = @"-all";
    task.environment = environment;
    task.executableURL = [NSURL fileURLWithPath:wine];
    task.currentDirectoryURL = [NSURL fileURLWithPath:[prefix stringByAppendingPathComponent:@"drive_c"]];
    task.arguments = arguments;
    task.terminationHandler = ^(NSTask *child) {
        int status = child.terminationStatus;
        dispatch_async(dispatch_get_main_queue(), ^{
            swv3_open_busy = NO;
            if (status) swv3_open_error(@"The running SOLIDWORKS session did not confirm the open. Check its window before retrying.");
        });
    };
    NSError *error = nil;
    if (![task launchAndReturnError:&error])
    {
        swv3_open_busy = NO;
        swv3_open_error(error.localizedDescription ?: @"The file bridge could not start.");
    }
}

static void swv3_open_install_menu(NSMenu *main_menu, id target, SEL action)
{
    if (!main_menu || !swv3_open_is_target()) return;
    NSValue *marker = [NSValue valueWithPointer:&swv3_open_menu_marker];
    for (NSMenuItem *item in main_menu.itemArray)
        if ([item.representedObject isEqual:marker]) return;

    NSString *root, *drive, *prefix, *wine;
    if (!swv3_open_config(&root, &drive, &prefix, &wine)) return;
    NSMenu *file = [[[NSMenu alloc] initWithTitle:@"File"] autorelease];
    NSMenuItem *open = [file addItemWithTitle:@"Open on Mac…" action:action keyEquivalent:@"o"];
    open.keyEquivalentModifierMask = NSEventModifierFlagCommand;
    open.target = target;
    NSMenuItem *item = [[[NSMenuItem alloc] init] autorelease];
    item.title = @"File";
    item.submenu = file;
    item.representedObject = marker;
    [main_menu insertItem:item atIndex:MIN((NSInteger)1, main_menu.numberOfItems)];
}

static void swv3_open_show_panel(void)
{
    NSString *root, *drive, *prefix, *wine;
    if (swv3_open_busy || [NSApp modalWindow] || !swv3_open_is_target()) return;
    if (!swv3_open_config(&root, &drive, &prefix, &wine))
    {
        swv3_open_error(@"The session’s file bridge or approved folder mapping is unavailable.");
        return;
    }

    swv3_open_busy = YES;
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.title = @"Open in SOLIDWORKS";
    panel.directoryURL = [NSURL fileURLWithPath:root isDirectory:YES];
    panel.canChooseFiles = YES;
    panel.canChooseDirectories = NO;
    panel.allowsMultipleSelection = YES;
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
    panel.allowedFileTypes = @[@"sldprt", @"sldasm", @"slddrw"];
#pragma clang diagnostic pop
    [panel beginWithCompletionHandler:^(NSModalResponse result) {
        if (result == NSModalResponseOK) swv3_open_start(panel.URLs);
        else swv3_open_busy = NO;
    }];
}
#endif /* ARM64 host */
