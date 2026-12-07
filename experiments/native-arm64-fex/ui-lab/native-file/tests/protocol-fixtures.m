#import "../cocoa_swv3_file_protocol.h"

static void check(BOOL condition, NSString *label)
{
    if (!condition)
    {
        fprintf(stderr, "FAIL: %s\n", label.UTF8String);
        exit(1);
    }
    printf("PASS: %s\n", label.UTF8String);
}

int main(void)
{
    @autoreleasepool
    {
        NSString *bridge = @"C:\\sw-v3\\file-bridge.exe";
        check([swv3_file_key(SWV3FileOpen) isEqualToString:@"o"] &&
              [swv3_file_key(SWV3FileSave) isEqualToString:@"s"], @"distinct native File keys");
        check(swv3_file_key((SWV3FileOperation)620) == nil &&
              swv3_file_arguments((SWV3FileOperation)620, nil) == nil,
              @"no Save As binding or arbitrary command dispatch");
        check([swv3_file_arguments(SWV3FileSave, nil) isEqualToArray:@[bridge, @"command", @"2"]],
              @"Save is precisely guest swCommands_Save, not a path or silent save");
        check(!swv3_file_arguments(SWV3FileSave, @[@"X:\\out.sldprt"]),
              @"Save does not accept a replacement output path");
        check(!swv3_native_save_enabled(@{}) &&
              !swv3_native_save_enabled(@{@"SWV3_NATIVE_SAVE": @"0"}) &&
              !swv3_native_save_enabled(@{@"SWV3_NATIVE_SAVE": @"true"}) &&
              swv3_native_save_enabled(@{@"SWV3_NATIVE_SAVE": @"1"}),
              @"Save needs explicit opt-in independently of open");
        NSString *model = @"M:\\Деталь.SLDPRT";
        check([swv3_file_arguments(SWV3FileOpen, @[model]) isEqualToArray:@[bridge, @"open", model]],
              @"Open still routes the already mapped path");
        NSMutableArray *many = [NSMutableArray array];
        for (NSUInteger i = 0; i <= SWV3OpenMaxFiles; i++) [many addObject:model];
        check(!swv3_file_arguments(SWV3FileOpen, @[]) &&
              !swv3_file_arguments(SWV3FileOpen, many), @"reject empty and oversized open batches");
    }
    return 0;
}
