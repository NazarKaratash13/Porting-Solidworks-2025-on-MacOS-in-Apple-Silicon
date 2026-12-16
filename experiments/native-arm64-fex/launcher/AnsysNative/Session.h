#pragma once
#import <Foundation/Foundation.h>
#include <filesystem>

namespace cad {
namespace fs = std::filesystem;
enum class Mode { Probe, Install, Workbench };
NSString *asString(const fs::path &path);
bool inside(const fs::path &path, const fs::path &root);
fs::path workbench(const fs::path &root);
void run(Mode mode, const fs::path &lab, const fs::path &runtime, const fs::path &media,
         uintmax_t room, const fs::path &logPath);
}
