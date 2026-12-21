#import <AppKit/AppKit.h>
#include "Session.h"
#include <limits>

static NSURL *labURL() {
    NSString *configured = [NSBundle.mainBundle objectForInfoDictionaryKey:@"CADBetaLabRoot"];
    if (configured.length) return [NSURL fileURLWithPath:configured isDirectory:YES];
    NSURL *support = [NSFileManager.defaultManager URLsForDirectory:NSApplicationSupportDirectory inDomains:NSUserDomainMask].firstObject;
    return [support URLByAppendingPathComponent:@"CAD Launcher Beta/ANSYS Student 2027 R1" isDirectory:YES];
}

static NSTextField *label(NSString *text, NSFont *font) {
    NSTextField *field = [NSTextField wrappingLabelWithString:text];
    field.font = font;
    return field;
}

@interface Launcher : NSObject <NSApplicationDelegate>
@property NSWindow *window;
@property NSTextField *status;
@property NSButton *launchANSYS;
@property NSButton *installANSYS;
@property NSButton *previewANSYS;
@property NSButton *chooseRuntime;
@property BOOL busy;
@end

@implementation Launcher
- (void)applicationDidFinishLaunching:(__unused NSNotification *)note {
    NSMenu *bar = [NSMenu new];
    NSMenuItem *appItem = [NSMenuItem new];
    appItem.submenu = [NSMenu new];
    [appItem.submenu addItemWithTitle:@"Завершить CAD Launcher Beta" action:@selector(terminate:) keyEquivalent:@"q"];
    [bar addItem:appItem];
    NSApp.mainMenu = bar;
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,540,370)
                                               styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
                                                 backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"CAD Launcher Beta";
    self.window.releasedWhenClosed = NO;
    NSView *body = self.window.contentView;
    NSStackView *layout = [NSStackView new];
    layout.orientation = NSUserInterfaceLayoutOrientationVertical;
    layout.alignment = NSLayoutAttributeLeading;
    layout.spacing = 12;
    layout.translatesAutoresizingMaskIntoConstraints = NO;
    [body addSubview:layout];
    [NSLayoutConstraint activateConstraints:@[
        [layout.leadingAnchor constraintEqualToAnchor:body.leadingAnchor constant:24],
        [layout.trailingAnchor constraintEqualToAnchor:body.trailingAnchor constant:-24],
        [layout.topAnchor constraintEqualToAnchor:body.topAnchor constant:22],
        [layout.bottomAnchor constraintLessThanOrEqualToAnchor:body.bottomAnchor constant:-16]
    ]];
    [layout addArrangedSubview:label(@"Программы", [NSFont boldSystemFontOfSize:24])];
    [layout addArrangedSubview:[NSButton buttonWithTitle:@"Открыть лаунчер SOLIDWORKS 2025" target:self action:@selector(solidworks:)]];
    [layout setCustomSpacing:21 afterView:layout.arrangedSubviews.lastObject];
    [layout addArrangedSubview:label(@"ANSYS Student 2027 R1 · Beta", [NSFont boldSystemFontOfSize:17])];
    self.launchANSYS = [NSButton buttonWithTitle:@"Запустить Workbench" target:self action:@selector(workbench:)];
    self.installANSYS = [NSButton buttonWithTitle:@"Установить…" target:self action:@selector(install:)];
    self.chooseRuntime = [NSButton buttonWithTitle:@"Выбрать Wine…" target:self action:@selector(runtime:)];
    [layout addArrangedSubview:[NSStackView stackViewWithViews:@[self.launchANSYS,self.installANSYS,self.chooseRuntime]]];
    if ([NSBundle.mainBundle objectForInfoDictionaryKey:@"CADBetaSetupProbe"]) {
        self.previewANSYS = [NSButton buttonWithTitle:@"Открыть тестовое окно установщика" target:self action:@selector(probe:)];
        [layout addArrangedSubview:self.previewANSYS];
    }
    self.status = label(@"", [NSFont systemFontOfSize:13]);
    [layout addArrangedSubview:self.status];
    [self.status.widthAnchor constraintEqualToAnchor:layout.widthAnchor].active = YES;
    [layout addArrangedSubview:[NSButton buttonWithTitle:@"Открыть журнал ANSYS" target:self action:@selector(log:)]];
    [self refresh];
    [self.window center];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activate];
}

- (void)refresh {
    bool installed = false;
    try { installed = !cad::workbench(cad::fs::weakly_canonical(labURL().fileSystemRepresentation)).empty(); }
    catch (const std::exception &) { }
    NSNumber *room = [NSBundle.mainBundle objectForInfoDictionaryKey:@"CADBetaInstallRoom"];
    self.launchANSYS.enabled = !self.busy && installed;
    self.installANSYS.enabled = !self.busy && (!room || room.unsignedLongLongValue >= 60'000'000'000);
    self.chooseRuntime.enabled = self.previewANSYS.enabled = !self.busy;
    if (self.busy) return;
    if (!self.installANSYS.enabled && !installed)
        self.status.stringValue = @"Для полной установки не хватает места в бюджете лаборатории. Можно открыть тестовое окно установщика.";
    else if (!installed) self.status.stringValue = @"Выберите папку с распакованным дистрибутивом ANSYS Student 2027 R1.";
    else self.status.stringValue = @"Файл запуска Workbench найден в префиксе ANSYS.";
}

- (BOOL)applicationShouldHandleReopen:(__unused NSApplication *)app hasVisibleWindows:(__unused BOOL)visible {
    [self.window makeKeyAndOrderFront:nil];
    return YES;
}

- (NSApplicationTerminateReply)applicationShouldTerminate:(__unused NSApplication *)app {
    if (!self.busy) return NSTerminateNow;
    [self.window makeKeyAndOrderFront:nil];
    self.status.stringValue = @"Сначала закройте окно ANSYS. Лаунчер дождётся завершения дочерних процессов.";
    return NSTerminateCancel;
}

- (void)solidworks:(__unused id)sender {
    NSURL *url = [NSWorkspace.sharedWorkspace URLForApplicationWithBundleIdentifier:@"org.swv3.arm64-fex"];
    if (!url) {
        self.status.stringValue = @"Лаунчер SOLIDWORKS 2025 не найден.";
        return;
    }
    [NSWorkspace.sharedWorkspace openApplicationAtURL:url configuration:[NSWorkspaceOpenConfiguration configuration]
                                   completionHandler:^(__unused NSRunningApplication *app, NSError *error) {
        if (error) dispatch_async(dispatch_get_main_queue(), ^{ self.status.stringValue = error.localizedDescription; });
    }];
}

- (void)runtime:(__unused id)sender {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.message = @"Выберите приложение Wine для Apple Silicon с ARM64EC/FEX.";
    panel.canChooseDirectories = YES;
    panel.canChooseFiles = YES;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse result) {
        if (result == NSModalResponseOK) {
            [[NSUserDefaults standardUserDefaults] setObject:panel.URL.path forKey:@"CADBetaWineRuntime"];
            self.status.stringValue = @"Путь к Wine сохранён.";
        }
    }];
}

- (void)install:(__unused id)sender {
    NSOpenPanel *panel = [NSOpenPanel openPanel];
    panel.message = @"Выберите папку с setup.exe из распакованного архива ANSYS Student 2027 R1.";
    panel.canChooseDirectories = YES;
    panel.canChooseFiles = NO;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse result) {
        if (result == NSModalResponseOK) [self run:cad::Mode::Install media:panel.URL];
    }];
}

- (void)probe:(__unused id)sender {
    NSString *path = [NSBundle.mainBundle objectForInfoDictionaryKey:@"CADBetaSetupProbe"];
    if (path.length) [self run:cad::Mode::Probe media:[NSURL fileURLWithPath:path isDirectory:YES]];
}

- (void)workbench:(__unused id)sender { [self run:cad::Mode::Workbench media:nil]; }
- (NSURL *)logURL { return [labURL() URLByAppendingPathComponent:@"logs/launcher.log"]; }

- (void)log:(__unused id)sender {
    if (![NSFileManager.defaultManager fileExistsAtPath:self.logURL.path]) {
        self.status.stringValue = @"Журнал появится после первого запуска ANSYS из лаунчера.";
        return;
    }
    [NSWorkspace.sharedWorkspace openURL:self.logURL];
}

- (void)run:(cad::Mode)mode media:(NSURL *)media {
    if (self.busy) return;
    NSString *runtime = [[NSUserDefaults standardUserDefaults] stringForKey:@"CADBetaWineRuntime"]
        ?: [NSBundle.mainBundle objectForInfoDictionaryKey:@"CADBetaWineRuntime"];
    if (!runtime.length) {
        self.status.stringValue = @"Сначала выберите Wine для Apple Silicon.";
        return;
    }
    NSNumber *room = [NSBundle.mainBundle objectForInfoDictionaryKey:@"CADBetaInstallRoom"];
    NSURL *log = self.logURL;
    self.busy = YES;
    [self refresh];
    self.status.stringValue = mode == cad::Mode::Workbench ? @"Запускаю Workbench…" : @"Запускаю установщик ANSYS…";
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        @autoreleasepool {
            NSString *message;
            try {
                cad::run(mode, labURL().fileSystemRepresentation, runtime.fileSystemRepresentation,
                         media ? media.fileSystemRepresentation : "",
                         room ? room.unsignedLongLongValue : std::numeric_limits<uintmax_t>::max(), log.fileSystemRepresentation);
                message = mode == cad::Mode::Install ? @"Установщик завершён. Проверьте запуск Workbench."
                    : mode == cad::Mode::Workbench ? @"Сеанс Workbench завершён." : @"Тестовое окно установщика закрыто.";
            } catch (const std::exception &error) {
                message = [NSString stringWithUTF8String:error.what()] ?: @"Ошибка запуска ANSYS. Откройте журнал.";
            }
            dispatch_async(dispatch_get_main_queue(), ^{
                self.busy = NO;
                [self refresh];
                self.status.stringValue = message;
            });
        }
    });
}
@end

int main() {
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        Launcher *launcher = [Launcher new];
        NSApp.delegate = launcher;
        [NSApp run];
    }
}
