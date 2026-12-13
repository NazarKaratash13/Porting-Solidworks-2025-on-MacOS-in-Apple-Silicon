"""The installed Windows program a configuration launches: SOLIDWORKS 2019 to 2027.

Everything that differs between the versions is here; launch.py and the launcher take it from the
configuration ("year", "program"), which programs.py fills in from the installed SLDWORKS.exe."""
from pathlib import Path, PurePosixPath
import re

YEARS = range(2019, 2028)
TESTED = 2025
EXECUTABLE = "SLDWORKS.exe"


class Product:
    def __init__(self, cfg):
        self.year = cfg.get("year", TESTED)
        if type(self.year) is not int or self.year not in YEARS:
            raise RuntimeError(f"This launcher knows SOLIDWORKS {YEARS[0]} to {YEARS[-1]}, not {self.year!r}")
        self.program = cfg.get("program", "drive_c/Program Files/SOLIDWORKS/SLDWORKS.exe")
        parts = PurePosixPath(self.program).parts
        if parts[:1] != ("drive_c",) or ".." in parts or parts[-1].casefold() != EXECUTABLE.casefold():
            raise RuntimeError("The program of the configuration must be SLDWORKS.exe on drive C:")
        self.tested = self.year == TESTED
        self.name = cfg.get("product_name") or f"SOLIDWORKS {self.year}"
        # The registry key SOLIDWORKS keeps its settings in, in the two notations of reg.exe and of .reg files.
        self.key = rf"HKCU\Software\SolidWorks\SOLIDWORKS {self.year}"
        self.file_key = rf"HKEY_CURRENT_USER\Software\SolidWorks\SOLIDWORKS {self.year}"

    def executable(self, prefix):
        return Path(prefix) / self.program

    @property
    def guest(self):
        """The Windows path of the program."""
        return "C:\\" + "\\".join(PurePosixPath(self.program).parts[1:])


# The device name Metal gives an Apple chip, as CADMetalGL reports it to SOLIDWORKS: "M4 (WineMetalGL)",
# "M3 Pro (WineMetalGL)".
RENDERER = re.compile(r"M\d+(?: (?:Pro|Max|Ultra))? \(WineMetalGL\)")
