#import <Foundation/Foundation.h>
#include "Session.h"
#include <cstdio>
#include <stdexcept>

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc == 3 && std::string(argv[1]) == "status") {
            try {
                const auto root = cad::fs::weakly_canonical(argv[2]);
                puts(cad::workbench(root).empty() ? "0" : "1");
                return 0;
            } catch (const std::exception &error) {
                fprintf(stderr, "%s\n", error.what());
                return 1;
            }
        }
        if (argc != 7) return 2;
        try {
            const std::string action = argv[1];
            const auto mode = action == "probe" ? cad::Mode::Probe : action == "install" ? cad::Mode::Install : cad::Mode::Workbench;
            if (action != "probe" && action != "install" && action != "run") return 2;
            cad::run(mode, argv[2], argv[3], argv[4], std::stoull(argv[5]), argv[6]);
            return 0;
        } catch (const std::exception &error) {
            fprintf(stderr, "%s\n", error.what());
            return 1;
        }
    }
}
