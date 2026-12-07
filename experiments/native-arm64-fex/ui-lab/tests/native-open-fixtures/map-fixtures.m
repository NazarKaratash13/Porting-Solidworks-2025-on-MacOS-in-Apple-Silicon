#import "../../cocoa_swv3_open_paths.h"

static void check(BOOL condition, NSString *label)
{
    if (!condition)
    {
        fprintf(stderr, "FAIL: %s\n", label.UTF8String);
        exit(1);
    }
    printf("PASS: %s\n", label.UTF8String);
}

int main(int argc, char **argv)
{
    @autoreleasepool
    {
        if (argc != 2) return 2;
        NSFileManager *fm = [NSFileManager defaultManager];
        NSString *fixture = swv3_open_canonical(@(argv[1]), YES);
        if (!fixture) return 2;
        NSString *prefix = [fixture stringByAppendingPathComponent:@"prefix"];
        NSString *devices = [prefix stringByAppendingPathComponent:@"dosdevices"];
        NSString *root = [fixture stringByAppendingPathComponent:@"models"];
        NSString *other = [fixture stringByAppendingPathComponent:@"models-sibling"];
        for (NSString *dir in @[devices, root, other])
            check([fm createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:NULL],
                @"fixture directory created");

        NSString *drive = swv3_open_drive(@"m");
        check([drive isEqualToString:@"M"] && !swv3_open_drive(@"Z") && !swv3_open_drive(@"C") &&
            !swv3_open_drive(@"ß") && !swv3_open_drive(@"1"), @"drive syntax and scope");
        check([fm createSymbolicLinkAtPath:[devices stringByAppendingPathComponent:@"m:"]
                      withDestinationPath:root error:NULL], @"explicit existing drive mapping");
        check([swv3_open_root(prefix, root, drive) isEqualToString:root], @"approved root matches drive");
        check(!swv3_open_root(prefix, other, drive) && !swv3_open_root(prefix, @"/", drive),
                @"mapping mismatch and root mount rejected");

        NSString *part = [root stringByAppendingPathComponent:@"Деталь [01].SLDPRT"];
        NSString *assembly = [other stringByAppendingPathComponent:@"Outside.sldasm"];
        NSString *link = [root stringByAppendingPathComponent:@"Escaped.sldasm"];
        NSString *unsafe = [root stringByAppendingPathComponent:@"Colon:name.slddrw"];
        NSString *safe_link = [root stringByAppendingPathComponent:@"Alias.sldprt"];
        for (NSString *file in @[part, assembly, unsafe])
            check([fm createFileAtPath:file contents:[NSData data] attributes:nil], @"fixture file created");
        check([fm createSymbolicLinkAtPath:link withDestinationPath:assembly error:NULL], @"escape fixture");
        check([fm createSymbolicLinkAtPath:safe_link withDestinationPath:part error:NULL], @"internal symlink fixture");

        NSString *mapped = swv3_open_windows_path([NSURL fileURLWithPath:part], root, drive);
        check([mapped isEqualToString:@"M:\\Деталь [01].SLDPRT"], @"Unicode, spaces and uppercase");
        check([swv3_open_windows_path([NSURL fileURLWithPath:safe_link], root, drive) isEqualToString:mapped],
            @"canonicalized symlink inside approved root");
        check(!swv3_open_windows_path([NSURL fileURLWithPath:assembly], root, drive),
            @"sibling prefix not accepted");
        check(!swv3_open_windows_path([NSURL fileURLWithPath:link], root, drive),
            @"external symlink not accepted");
        check(!swv3_open_windows_path([NSURL fileURLWithPath:unsafe], root, drive),
            @"invalid Windows path rejected");
        check(!swv3_open_windows_path([NSURL fileURLWithPath:root], root, drive) &&
            !swv3_open_windows_path([NSURL URLWithString:@"https://example.invalid/a.sldasm"], root, drive),
            @"non-regular paths and non-file URLs rejected");
    }
    return 0;
}
