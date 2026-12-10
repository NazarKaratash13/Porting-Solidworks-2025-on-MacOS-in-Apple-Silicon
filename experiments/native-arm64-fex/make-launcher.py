#!/usr/bin/env python3
"""Build a tiny Mac launcher that references a private config, not an installed prefix."""
import argparse
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import subprocess as sp
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("output_app", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--ui-experiment", action="store_true",
                        help="Use the local v0.4.1 identity and write logs beside the config")
    mode.add_argument("--cad-native-ui", action="store_true",
                      help="Create the private CADNativeUI test application")
    args = parser.parse_args()
    output = args.output_app.expanduser().absolute()
    config = args.config.expanduser().resolve(strict=True)
    if output.suffix != ".app" or output.exists() or output.is_symlink() or not config.is_file():
        parser.error("Provide a private config and a new .app destination")
    source = Path(__file__).with_name("launch.py").resolve(strict=True)
    bundle_id = "org.swv3.arm64-fex"
    title = "SOLIDWORKS 2025 ARM64"
    version = "0.4.0"
    log_assignment = 'state="$HOME/Library/Logs/SOLIDWORKS-ARM64"'
    if args.ui_experiment:
        bundle_id += ".ui-stability"
        title = "SOLIDWORKS 2025 v0.4.1 UI Stability"
        version = "0.4.1"
        log_assignment = f"state={shlex.quote(str(config.parent / 'logs'))}"
    if args.cad_native_ui:
        bundle_id += ".cadnativeui"
        title = "SOLIDWORKS 2025 CADNativeUI Lab"
        version = "0.1.0"
        log_assignment = f"state={shlex.quote(str(config.parent / 'logs'))}"
    python = shlex.quote(str(Path(sys.executable).absolute()))
    with tempfile.TemporaryDirectory(prefix=".swv3-build-", dir=output.parent) as temp:
        app = Path(temp) / output.name
        macos = app / "Contents/MacOS"
        resources = app / "Contents/Resources"
        macos.mkdir(parents=True)
        resources.mkdir()
        for script_file in (source, source.with_name("launcher_runtime.py")):
            shutil.copyfile(script_file, resources / script_file.name)
        contents = app / "Contents"
        script = "#!/bin/sh\nset -eu\numask 077\n"
        script += log_assignment + "\n"
        script += """mkdir -p "$state"
log=$(mktemp "$state/session.XXXXXXXX")
chmod 600 "$log"
here=$(cd "$(dirname "$0")/../Resources" && pwd -P)
"""
        script += f'exec {python} "$here/launch.py" --config {shlex.quote(str(config))} "$@" >"$log" 2>&1\n'
        executable = macos / "SolidWorksARM64"
        executable.write_text(script)
        executable.chmod(0o755)
        with (contents / "Info.plist").open("wb") as file:
            plistlib.dump({"CFBundleIdentifier": bundle_id,
                "CFBundleName": title, "CFBundleDisplayName": title,
                "CFBundleExecutable": executable.name, "CFBundlePackageType": "APPL",
                "CFBundleVersion": "1", "CFBundleShortVersionString": version,
                "LSApplicationCategoryType": "public.app-category.productivity"}, file)
        sp.run(["/usr/bin/codesign", "--sign", "-", "--timestamp=none", app], check=True)
        sp.run(["/usr/bin/codesign", "--verify", "--strict", app], check=True)
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        app.rename(output)


if __name__ == "__main__":
    os.umask(0o077)
    main()
