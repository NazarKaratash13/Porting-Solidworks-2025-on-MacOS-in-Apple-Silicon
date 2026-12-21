"""Read-only preflight for an engineering application catalog. Never unpack or execute kits."""
import argparse
import json
from pathlib import Path
import shutil
import zipfile

import ansys_student
import product
import programs
import setup_media

GIB = 1 << 30


def catalog():
    return [{"id": f"solidworks-{year}", "version": str(year),
             "status": "tested-sp5" if year == product.TESTED else "beta",
             "media": "Installation Manager", "prefix": f"solidworks-{year}"}
            for year in product.YEARS] + [
        {"id": "ansys-student-2027r1", "status": "installer-preview", "media": "ZIP", "prefix": "ansys-student-2027r1"},
        {"id": "nx", "status": "unverified", "media": None},
        {"id": "electrical", "status": "unverified", "media": None},
    ]


def plan(target, required, reserve, *, probe=None, minimum=False):
    if reserve < 0:
        raise ValueError("Negative reserve")
    target = target.expanduser().resolve(strict=True)
    if not target.is_dir():
        raise ValueError("Select an existing installation parent directory")
    free = shutil.disk_usage(target).free
    available = max(0, free - reserve)
    return {"free_bytes": free, "reserve_bytes": reserve, "install_bytes": required,
            "estimate": "launcher-minimum" if minimum else "expanded-kit-plus-reserve",
            "install_budget_met": available >= required,
            "shortfall_bytes": max(0, required - available),
            "remaining_after_estimate_bytes": free - required,
            "probe_bytes": probe, "probe_budget_met": None if probe is None else available >= probe}


def inspect(app, media, target, reserve):
    item = next(row for row in catalog() if row["id"] == app)
    if not item["media"]:
        raise ValueError("No verified installer adapter for this product")
    if item["media"] == "ZIP":
        with zipfile.ZipFile(media) as archive:
            members = ansys_student.entries(archive)
            def size(probe):
                return sum(z.file_size for _, _, z in ansys_student.chosen(members, probe))
            budget = plan(target, size(False) + ansys_student.INSTALL_RESERVE, reserve,
                          probe=size(True) + ansys_student.PROBE_RESERVE)
    else:
        kit = setup_media.inspect(media, int(item["version"]))
        item["sp"] = kit.service_pack
        budget = plan(target, programs.INSTALL_SPACE, reserve, minimum=True)
    return {"product": item, "budget": budget, "scope": "media metadata and estimated disk space only"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--product", choices=[row["id"] for row in catalog()])
    parser.add_argument("--media", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--reserve-gib", type=int, default=25)
    args = parser.parse_args()
    if not any((args.product, args.media, args.target)):
        print(json.dumps(catalog(), indent=2))
        return 0
    if not all((args.product, args.media, args.target)):
        parser.error("Provide --product, --media and --target together")
    try:
        result = inspect(args.product, args.media, args.target, args.reserve_gib * GIB)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0 if result["budget"]["install_budget_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
