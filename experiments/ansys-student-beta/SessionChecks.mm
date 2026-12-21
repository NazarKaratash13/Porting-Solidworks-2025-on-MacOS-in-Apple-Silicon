#import <Foundation/Foundation.h>
#include "Session.h"
#include <cassert>
#include <cstdio>
#include <fstream>
#include <stdexcept>
#include <unistd.h>

namespace fs = std::filesystem;

static void file(const fs::path &path, const std::string &text = {}) {
    fs::create_directories(path.parent_path());
    std::ofstream output(path);
    output << text;
    if (!output) throw std::runtime_error("Failed to write fixture file");
}

static void rejects(const std::string &message, auto test) {
    try { test(); }
    catch (const std::exception &error) {
        if (std::string(error.what()).find(message) != std::string::npos) return;
        throw;
    }
    throw std::runtime_error("Expected a failure: " + message);
}

int main() {
    @autoreleasepool {
        char directory[] = "/tmp/sw-ansys-check.XXXXXXXX";
        assert(mkdtemp(directory));
        const auto root = fs::canonical(directory);
        try {
            const auto lab = root / "lab";
            const auto media = root / "media";
            const auto runtime = root / "Stub Wine.app";
            const auto prefix = lab / "prefix";
            const auto drives = prefix / "dosdevices";
            const auto log = lab / "logs/launcher.log";
            file(prefix / "system.reg");
            fs::create_directories(prefix / "drive_c");
            fs::create_directories(drives);
            fs::create_directory_symlink("../drive_c", drives / "c:");
            fs::create_directory_symlink("/", drives / "z:");
            fs::create_directory_symlink("/media/other", drives / "e:");
            fs::create_symlink("/dev/other", drives / "f::");
            for (auto part : {"setup.exe", "271-1.dvd", "instcore/relinfo.xml", "instcore/winx64.7z", "manifest/winx64/student.xml"})
                file(media / part);
            file(runtime / "Contents/lib/wine/aarch64-unix/libarm64ecfex.so");
            const auto wine = runtime / "Contents/MacOS/wine";
            const auto server = wine.parent_path() / "wineserver";
            file(wine, R"SH(#!/bin/sh
set -eu
[ ! -L "$WINEPREFIX/dosdevices/z:" ]
[ -z "${ANSYS_INHERITED_TEST-}" ]
[ "$HOME" = "${WINEPREFIX%/prefix}/home" ]
if [ "$1" = 'G:\setup.exe' ]; then
    [ "$PWD" = "$(readlink "$WINEPREFIX/dosdevices/g:")" ]
    touch "$WINEPREFIX/wine-ran"
else
    [ "$1" = 'C:\Program Files\ANSYS Inc\ANSYS Student\v271\Framework\bin\Win64\RunWB2.exe' ]
    touch "$WINEPREFIX/workbench-ran"
fi
)SH");
            file(server, R"(#!/bin/sh
set -eu
[ "$1" = '-w' ]
if [ -f "$WINEPREFIX/wine-ran" ]; then
    [ -L "$WINEPREFIX/dosdevices/g:" ]
    if [ -f "$WINEPREFIX/fail-stop" ]; then exit 7; fi
    rm "$WINEPREFIX/wine-ran"
    touch "$WINEPREFIX/waited"
fi
)");
            fs::permissions(wine, fs::perms::owner_all);
            fs::permissions(server, fs::perms::owner_all);
            cad::run(cad::Mode::Probe, lab, runtime, media, 0, log);
            assert(fs::is_regular_file(prefix / "waited"));
            assert(!fs::is_symlink(drives / "g:"));
            assert(fs::read_symlink(drives / "e:") == "/media/other");
            assert(fs::read_symlink(drives / "f::") == "/dev/other");
            file(prefix / "fail-stop");
            rejects("status 7", [&] { cad::run(cad::Mode::Probe, lab, runtime, media, 0, log); });
            assert(fs::read_symlink(drives / "g:") == media);
            fs::remove(prefix / "fail-stop");
            fs::remove(prefix / "wine-ran");

            for (auto part : {"student/WINX64.7z", "corewb/WINX64.7z", "solver/WINX64.7z",
                              "prereq/vcredist.x86.exe", "prereq/vcredist.x64.exe",
                              "prereq/dotnet-hosting-10.0.12-win.exe", "prereq/windowsdesktop-runtime-10.0.12-win-x64.exe",
                              "prereq/ndp472-kb4054530-x86-x64-allos-enu.exe"}) file(media / part);
            rejects("60 GB", [&] { cad::run(cad::Mode::Install, lab, runtime, media, 1, log); });
            rejects("setup-only", [&] { cad::run(cad::Mode::Probe, lab, runtime, media, 0, log); });
            const auto exe = prefix / "drive_c/Program Files/ANSYS Inc/ANSYS Student/v271/Framework/bin/Win64/RunWB2.exe";
            file(exe);
            assert(cad::workbench(lab) == exe);
            cad::run(cad::Mode::Workbench, lab, runtime, {}, 0, log);
            assert(fs::is_regular_file(prefix / "workbench-ran"));
            fs::remove(exe);
            fs::create_symlink(media / "setup.exe", exe);
            assert(cad::workbench(lab).empty());
            fs::remove_all(root);
            puts("PASS: ANSYS prefix, media, drain, budget, and Workbench dispatch");
        } catch (const std::exception &error) {
            fs::remove_all(root);
            fprintf(stderr, "%s\n", error.what());
            return 1;
        }
    }
}
