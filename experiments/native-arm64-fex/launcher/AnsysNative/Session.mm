#import <Foundation/Foundation.h>
#include "Session.h"
#include <cerrno>
#include <cctype>
#include <fcntl.h>
#include <fstream>
#include <stdexcept>
#include <sys/file.h>
#include <unistd.h>

namespace cad {
NSString *asString(const fs::path &path) {
    return [[NSFileManager defaultManager] stringWithFileSystemRepresentation:path.c_str() length:path.native().size()];
}

static bool present(const fs::path &path) {
    return fs::symlink_status(path).type() != fs::file_type::not_found;
}

bool inside(const fs::path &path, const fs::path &root) {
    const auto relative = path.lexically_relative(root);
    return !relative.empty() && relative != "." && !relative.is_absolute() && *relative.begin() != "..";
}

static void realDirectory(const fs::path &path) {
    fs::create_directories(path);
    if (!fs::is_directory(fs::symlink_status(path)))
        throw std::runtime_error("Expected a real directory at " + path.string());
}

class SessionLock {
    int fd_;
public:
    explicit SessionLock(const fs::path &path) : fd_(open(path.c_str(), O_CREAT | O_NOFOLLOW | O_CLOEXEC | O_RDWR, 0600)) {
        if (fd_ == -1) throw std::system_error(errno, std::generic_category(), "open ANSYS lab lock");
        if (flock(fd_, LOCK_EX | LOCK_NB) == 0) return;
        int reason = errno;
        close(fd_);
        if (reason == EWOULDBLOCK) throw std::runtime_error("Another ANSYS operation is already running.");
        throw std::system_error(reason, std::generic_category(), "acquire ANSYS lab lock");
    }
    ~SessionLock() { close(fd_); }
    SessionLock(const SessionLock &) = delete;
    SessionLock &operator=(const SessionLock &) = delete;
};

static NSDictionary<NSString *, NSString *> *wineEnvironment(const fs::path &root, const fs::path &server) {
    NSMutableDictionary *env = [NSMutableDictionary dictionary];
    NSDictionary *host = NSProcessInfo.processInfo.environment;
    NSArray *inheritedPrefixes = @[@"WINE", @"FEX", @"DYLD_", @"CADNATIVEUI_", @"CADMETALGL_", @"ANSYS", @"AWP_ROOT", @"COR_", @"CORECLR_"];
    for (NSString *key in host) {
        bool keep = true;
        for (NSString *prefix in inheritedPrefixes) {
            if ([key hasPrefix:prefix]) { keep = false; break; }
        }
        if (keep) env[key] = host[key];
    }
    env[@"WINEPREFIX"] = asString(root / "prefix");
    env[@"WINESERVER"] = asString(server);
    env[@"HOME"] = asString(root / "home");
    // Keep platform TMPDIR: Wine derives its server/socket namespace from the prefix inode.
    env[@"WINEDEBUG"] = @"-all,err+all";
    return env;
}

static void task(const fs::path &exe, NSArray<NSString *> *args, const fs::path &cwd,
                 NSDictionary *env, NSFileHandle *log, unsigned timeout = 0) {
    NSTask *child = [[NSTask alloc] init];
    child.executableURL = [NSURL fileURLWithPath:asString(exe)];
    child.currentDirectoryURL = [NSURL fileURLWithPath:asString(cwd) isDirectory:YES];
    child.arguments = args;
    child.environment = env;
    child.standardInput = NSFileHandle.fileHandleWithNullDevice;
    child.standardOutput = log;
    child.standardError = log;
    dispatch_semaphore_t ended = dispatch_semaphore_create(0);
    child.terminationHandler = ^(__unused NSTask *process) { dispatch_semaphore_signal(ended); };
    NSError *error = nil;
    if (![child launchAndReturnError:&error]) throw std::runtime_error(error.localizedDescription.UTF8String);
    auto deadline = timeout ? dispatch_time(DISPATCH_TIME_NOW, static_cast<int64_t>(timeout) * NSEC_PER_SEC)
                            : DISPATCH_TIME_FOREVER;
    if (dispatch_semaphore_wait(ended, deadline) != 0) {
        if (child.running) [child terminate];
        throw std::runtime_error(exe.filename().string() + " timed out. The ANSYS prefix and media were retained.");
    }
    if (child.terminationReason != NSTaskTerminationReasonExit || child.terminationStatus != 0)
        throw std::runtime_error(exe.filename().string() + " stopped with status " + std::to_string(child.terminationStatus));
}

fs::path workbench(const fs::path &root) {
    const auto drive = root / "prefix/drive_c";
    if (!fs::is_directory(drive) || fs::is_symlink(fs::symlink_status(root / "prefix")) || fs::canonical(drive) != drive)
        return {};
    // "Program Files/ANSYS Inc/<edition>/v<NNN>/Framework/bin/Win64/RunWB2.exe", the edition folder being
    // "ANSYS Student", "v271" itself (no edition folder) or another name; the highest version wins.
    fs::path best;
    std::string bestName;
    std::vector<fs::path> parents = {drive / "Program Files/ANSYS Inc", drive / "Program Files/ANSYS Student", drive / "ANSYS Student",
                                     drive / "ANSYS Inc"};
    std::error_code error;
    for (const auto &entry : fs::directory_iterator(drive / "Program Files/ANSYS Inc", error))
        if (entry.is_directory() && !fs::is_symlink(entry.symlink_status())) parents.push_back(entry.path());
    for (const auto &parent : parents) {
        for (const auto &entry : fs::directory_iterator(parent, error)) {
            const auto name = entry.path().filename().string();
            if (!entry.is_directory() || name.size() < 2 || name[0] != 'v' || !std::isdigit(static_cast<unsigned char>(name[1]))) continue;
            const auto exe = entry.path() / "Framework/bin/Win64/RunWB2.exe";
            if (fs::is_regular_file(exe) && inside(fs::canonical(exe), drive) && (bestName.empty() || name > bestName)) {
                best = exe;
                bestName = name;
            }
        }
    }
    return best;
}

static fs::path mediaDrive(const fs::path &drives, const fs::path &media) {
    for (const char letter : std::string("efgijklmnpqrstuvwxybd")) {
        const std::string name = std::string(1, letter) + ':';
        const auto link = drives / name;
        if (present(drives / (name + ':')) || present(link)) continue;
        std::error_code error;
        fs::create_directory_symlink(media, link, error);
        if (error == std::errc::file_exists) continue;
        if (error) throw std::system_error(error, "map ANSYS installer media");
        if (!present(drives / (name + ':'))) return link;
        if (fs::is_symlink(link) && fs::read_symlink(link) == media) fs::remove(link);
    }
    throw std::runtime_error("No free drive letter for ANSYS installation media.");
}

static std::string lowered(std::string text) {
    for (char &c : text) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return text;
}

// A file of `directory` whose name ends with `suffix`, compared without case ("WINX64.7z" is also "winx64.7z").
static bool hasFile(const fs::path &directory, const std::string &suffix) {
    std::error_code error;
    for (const auto &entry : fs::directory_iterator(directory, error))
        if (entry.is_regular_file() && lowered(entry.path().filename().string()).size() >= suffix.size() &&
            lowered(entry.path().filename().string()).ends_with(suffix)) return true;
    return false;
}

static void verifyMedia(const fs::path &media, bool probe, uintmax_t room, const fs::path &root) {
    for (const char *name : {"setup.exe", "instcore/relinfo.xml", "instcore/winx64.7z"}) {
        const auto file = media / name;
        if (!fs::is_regular_file(file) || !inside(fs::canonical(file), media))
            throw std::runtime_error(std::string("Missing ANSYS media file: ") + name);
    }
    if (!hasFile(media / "manifest/winx64", ".xml"))
        throw std::runtime_error("Missing ANSYS media file: manifest/winx64/*.xml");
    if (inside(root, media) || inside(media, root / "prefix") || media == root)
        throw std::runtime_error("Select an installer directory outside the ANSYS Wine prefix.");
    if (probe) {
        bool product = false;
        std::error_code error;
        for (const auto &entry : fs::directory_iterator(media, error))
            if (entry.is_directory() && entry.path().filename() != "instcore" && entry.path().filename() != "manifest" &&
                entry.path().filename() != "util" && hasFile(entry.path(), "winx64.7z")) product = true;
        if (product) throw std::runtime_error("The installer preview requires the prepared setup-only directory.");
        return;
    }
    bool product = false;
    std::error_code error;
    for (const auto &entry : fs::directory_iterator(media, error))
        if (entry.is_directory() && entry.path().filename() != "instcore" && hasFile(entry.path(), "winx64.7z")) product = true;
    if (!product) throw std::runtime_error("Select the fully extracted ANSYS distribution.");
    constexpr uintmax_t required = 60'000'000'000;
    if (room < required || fs::space(root).available < required)
        throw std::runtime_error("Full installation needs 60 GB for components and temporary files. This lab has less available within its storage limit.");
}

static void inspectDrives(const fs::path &prefix) {
    const auto drives = prefix / "dosdevices";
    if (fs::canonical(drives) != drives || fs::canonical(prefix / "drive_c") != prefix / "drive_c" ||
        !fs::is_symlink(drives / "c:") || fs::canonical(drives / "c:") != prefix / "drive_c")
        throw std::runtime_error("The ANSYS prefix does not have a private C: drive.");
    for (const char *name : {"z:", "z::", "h:", "h::"}) {
        const auto mapping = drives / name;
        if (fs::is_symlink(mapping)) fs::remove(mapping);
        else if (present(mapping)) throw std::runtime_error("Unexpected object at " + mapping.string());
    }
}

static bool registryHas(const fs::path &prefix, const char *needle) {
    std::ifstream registry(prefix / "system.reg");
    std::string line;
    while (std::getline(registry, line))
        if (line.find(needle) != std::string::npos) return true;
    return false;
}

// The vendor's setup runs its prerequisites itself, and under Wine its run of the .NET Framework 4.7.2 and
// Visual C++ 2022 installers ends in "There was a problem installing the following prerequisites". So they are
// made ready beforehand: Visual C++ is installed quietly (that works), and the .NET Framework 4.7.2 is
// declared in the registry, as wine-mono (bundled with the runtime) provides the 4.x runtime. A failure here
// is logged and not fatal: setup still gets its chance.
static void preparePrerequisites(const fs::path &root, const fs::path &wine, const fs::path &media, char letter,
                                 NSDictionary *env, NSFileHandle *log) {
    const auto prefix = root / "prefix";
    for (const auto &item : {std::pair<const char *, const char *>{"vcredist.x64.exe", "VC,redist.x64,amd64"},
                             std::pair<const char *, const char *>{"vcredist.x86.exe", "VC,redist.x86,x86"}}) {
        if (!fs::is_regular_file(media / "prereq" / item.first) || registryHas(prefix, item.second)) continue;
        try {
            task(wine, @[[NSString stringWithFormat:@"%c:\\prereq\\%s", letter, item.first], @"/install", @"/quiet", @"/norestart"],
                 media, env, log, 300);
        } catch (const std::exception &error) {
            [log writeData:[[NSString stringWithFormat:@"Prerequisite %s: %s\n", item.first, error.what()] dataUsingEncoding:NSUTF8StringEncoding]];
        }
    }
    const auto reg = prefix / "drive_c/ndp472.reg";
    std::ofstream(reg) << "Windows Registry Editor Version 5.00\r\n\r\n"
        "[HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\NET Framework Setup\\NDP\\v4\\Full]\r\n"
        "\"Install\"=dword:00000001\r\n\"Release\"=dword:00070bf0\r\n\"Version\"=\"4.7.03062\"\r\n\"TargetVersion\"=\"4.0.0\"\r\n\r\n"
        "[HKEY_LOCAL_MACHINE\\SOFTWARE\\WOW6432Node\\Microsoft\\NET Framework Setup\\NDP\\v4\\Full]\r\n"
        "\"Install\"=dword:00000001\r\n\"Release\"=dword:00070bf0\r\n\"Version\"=\"4.7.03062\"\r\n\"TargetVersion\"=\"4.0.0\"\r\n";
    try {
        task(wine, @[@"regedit", @"/S", @"C:\\ndp472.reg"], root, env, log, 60);
    } catch (const std::exception &error) {
        [log writeData:[[NSString stringWithFormat:@".NET Framework 4.7.2 entry: %s\n", error.what()] dataUsingEncoding:NSUTF8StringEncoding]];
    }
    fs::remove(reg);
}

// ANSYS Workbench is a .NET program, and Wine finds its Mono in C:\windows\mono\mono-2.0 before it looks next to
// the runtime, where it is not found in this runtime bundle ("Wine Mono is not installed", exit status 255).
// So the bundle's wine-mono is linked into the prefix; a link to another runtime is replaced.
static void linkMono(const fs::path &prefix, const fs::path &wine) {
    const auto share = wine.parent_path().parent_path() / "share/wine/mono";
    fs::path source;
    std::error_code error;
    for (const auto &entry : fs::directory_iterator(share, error))
        if (entry.is_directory() && entry.path().filename().string().rfind("wine-mono-", 0) == 0) source = entry.path();
    if (source.empty()) return;
    const auto folder = prefix / "drive_c/windows/mono";
    const auto link = folder / "mono-2.0";
    if (fs::is_symlink(link)) {
        if (fs::read_symlink(link) == source) return;
        fs::remove(link);
    } else if (present(link)) {
        return;
    }
    fs::create_directories(folder);
    fs::create_directory_symlink(source, link);
}

void run(Mode mode, const fs::path &lab, const fs::path &runtime, const fs::path &mediaPath,
         uintmax_t room, const fs::path &logPath) {
    realDirectory(lab);
    const auto root = fs::canonical(lab);
    const auto wine = fs::canonical(runtime) / "Contents/MacOS/wine";
    const auto server = wine.parent_path() / "wineserver";
    if (access(wine.c_str(), X_OK) || access(server.c_str(), X_OK) ||
        !fs::is_regular_file(wine.parent_path().parent_path() / "lib/wine/aarch64-unix/libarm64ecfex.so"))
        throw std::runtime_error("Select a native ARM64EC/FEX Wine runtime bundle.");
    fs::path media;
    if (mode != Mode::Workbench) {
        media = fs::canonical(mediaPath);
        verifyMedia(media, mode == Mode::Probe, room, root);
    }
    SessionLock locked(root / ".ansys.lock");
    const auto prefix = root / "prefix";
    const bool fresh = !present(prefix);
    if (!fresh && (!fs::is_directory(fs::symlink_status(prefix)) || fs::canonical(prefix) != prefix))
        throw std::runtime_error("The ANSYS prefix must be a real directory inside the lab.");
    realDirectory(root / "home");
    realDirectory(root / "logs");
    const int fd = open(logPath.c_str(), O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd == -1) throw std::system_error(errno, std::generic_category(), "open ANSYS log");
    NSFileHandle *log = [[NSFileHandle alloc] initWithFileDescriptor:fd closeOnDealloc:YES];
    auto env = wineEnvironment(root, server);
    if (fresh && mode == Mode::Workbench) throw std::runtime_error("Install ANSYS Student in this lab first.");
    // Query only an existing prefix so wineserver -w never initializes one implicitly.
    if (!fresh) task(server, @[@"-w"], root, env, log, 12);
    if (fresh || !fs::is_regular_file(prefix / "system.reg")) {
        NSMutableDictionary *boot = [env mutableCopy];
        boot[@"WINEDLLOVERRIDES"] = @"mscoree=;mshtml=";
        task(wine, @[@"wineboot", @"--init"], root, boot, log, 180);
        task(server, @[@"-w"], root, env, log, 120);
        if (!fs::is_regular_file(prefix / "system.reg")) throw std::runtime_error("Wine did not finish initializing the ANSYS prefix.");
    }
    inspectDrives(prefix);
    linkMono(prefix, wine);
    if (mode == Mode::Workbench) {
        const auto exe = workbench(root);
        if (exe.empty()) throw std::runtime_error("Workbench is missing from this lab's ANSYS prefix.");
        std::string path = "C:/" + exe.lexically_relative(prefix / "drive_c").string();
        for (char &character : path) if (character == '/') character = '\\';
        task(wine, @[[NSString stringWithUTF8String:path.c_str()]], exe.parent_path(), env, log);
        task(server, @[@"-w"], root, env, log);
        return;
    }
    const auto link = mediaDrive(prefix / "dosdevices", media);
    const char letter = static_cast<char>(std::toupper(static_cast<unsigned char>(link.filename().string()[0])));
    if (mode == Mode::Install) {
        preparePrerequisites(root, wine, media, letter, env, log);
        task(server, @[@"-w"], root, env, log, 120);
    }
    // setup.exe can exit before instcore.exe. Keep its drive until the server drains.
    task(wine, @[[NSString stringWithFormat:@"%c:\\setup.exe", letter]], media, env, log);
    task(server, @[@"-w"], root, env, log);
    if (fs::is_symlink(link) && fs::read_symlink(link) == media) fs::remove(link);
    if (mode == Mode::Install && workbench(root).empty())
        throw std::runtime_error("The installer closed without a detectable Workbench installation.");
}
}
