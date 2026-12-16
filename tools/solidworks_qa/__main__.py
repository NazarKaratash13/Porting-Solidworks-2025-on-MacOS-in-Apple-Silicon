"""Run automated SOLIDWORKS QA, inspect coverage, compare platforms and evaluate a release."""
import argparse
from contextlib import ExitStack
import json
from pathlib import Path, PureWindowsPath
import platform
import subprocess as sp
import sys
import tempfile

from . import engine, quicklook, reduce, remediation, sanitizers
from .geometry import CHANGED_THICKNESS, TEETH, THICKNESS, property_checks, verify_pattern, verify_volume
from .runtime import FEX, Mac, TEMPLATE, command, run_gear


def windows_case(bridge, template):
    def exercise(folder):
        # The Windows operator provisions a disposable Windows desktop and opens an
        # empty SOLIDWORKS session. The scenario refuses a session with an active document.
        with tempfile.TemporaryDirectory(prefix="qa-gear-") as directory:
            work = Path(directory)
            return run_gear([bridge.resolve(strict=True)], None, work, PureWindowsPath(directory),
                            folder, str(template.resolve(strict=True)))
    return exercise


def ui_case(reference, candidate, folder):
    from tools.compat_lab.visual import inspect

    result = inspect(reference, candidate, folder / "inspection")
    if result["kind"] != "live" or result["status"] == "INCONCLUSIVE":
        raise ValueError("PropertyManager needs a conclusive live comparison. See inspection/report.json")
    engine.require(result["status"] == "PASSED", "ui.propertymanager-composited", str(result["counts"]))
    return result


def gdi_blit_case(adapter, executable, folder):
    from tools.api_compat import probe

    output = folder / "contract"
    probe.run(executable, adapter.runtime, adapter.engine, output, adapter.seed, ("gdi",))
    with (output / "gdi.log").open(encoding="utf-8", errors="replace") as log:
        rows = [json.loads(line[8:]) for line in log if line.startswith("QA_JSON ")]
    results = [row for row in rows if row.get("kind") == "contract" and row.get("api") == "gdi32.dll!BitBlt"]
    expected = {"window-dc-to-same-window", "desktop-dc-to-window"}
    if len(results) != len(expected) or {row["test"] for row in results} != expected:
        raise ValueError("BitBlt fixture did not produce both contract results")
    engine.write(folder / "contract-results.json", {"observations": results})
    for result in results:
        engine.require(result["passed"] is True, "graphics.bitblt." + result["test"],
                       f'{result["test"]} returned {result["retval"]}, matching pixel {result["output_changed"]}')
    return {"observations": results}


def run(args, policy):
    system = "windows" if platform.system() == "Windows" else "mac" if platform.system() == "Darwin" else "portable"
    cases = {"oracle": property_checks, "sanitizers": sanitizers.run,
             "portable": lambda folder: command([sys.executable, engine.ROOT / "tools/dev.py", "check"],
                                                 folder, "portable", 120, cwd=engine.ROOT),
             "launcher": lambda folder: command(["bash", FEX / "launcher/test-launcher.sh"], folder, "launcher",
                                                 180, cwd=engine.ROOT)}
    selected = args.only or engine.suite(args.profile, args.changed, policy)
    if system == "mac" and "quicklook-system" in selected:
        fixture = args.preview_fixture or args.out.resolve() / "gear-1/gear-changed.SLDPRT"
        cases["quicklook-system"] = lambda folder: quicklook.system(folder, fixture, args.app)
    if system == "mac" and "quicklook-controller" in selected:
        fixture = args.preview_fixture or args.out.resolve() / "gear-1/gear-changed.SLDPRT"
        cases["quicklook-controller"] = lambda folder: quicklook.run(folder, fixture)
    if "gdi-desktop-blit" in selected and not (system == "mac" and args.lab and args.gdi_probe):
        raise ValueError("Desktop BitBlt QA needs an Apple Silicon lab and --gdi-probe")
    if "propertymanager-ui" in selected:
        if not (args.ui_reference and args.ui_candidate):
            raise ValueError("PropertyManager UI comparison needs --ui-reference and --ui-candidate")
        cases["propertymanager-ui"] = lambda folder: ui_case(args.ui_reference, args.ui_candidate, folder)
    if args.candidate_checkout and (args.profile not in {"integration", "release"}
                                    or not args.zip or not args.dmg or not args.lab):
        raise ValueError("--candidate-checkout needs a Mac package run with both candidate archives")
    if not 1 <= args.attempts <= 5:
        raise ValueError("--attempts must be between 1 and 5")
    if args.profile == "release" and (args.only or args.changed):
        raise ValueError("The release profile always runs its complete suite")
    if args.zip or args.dmg:
        if not (args.zip and args.dmg and args.zip.suffix == ".zip" and args.dmg.suffix == ".dmg"):
            raise ValueError("Pass both --zip and --dmg for package evaluation")
    if args.profile == "release" and not (system == "mac" and args.lab and args.runtime and args.zip and args.dmg):
        raise ValueError("Release QA needs Apple Silicon, --lab, --runtime, --zip and --dmg")
    with ExitStack() as stack:
        identity = {}
        if system == "mac" and args.lab and {"gear", "glu", "gdi-desktop-blit"}.intersection(selected):
            if args.runtime is None:
                raise ValueError("--runtime is required for the Mac laboratory")
            adapter = Mac(args.lab, args.slot, args.runtime, args.app, [args.zip, args.dmg] if args.zip else [])
            identity = stack.enter_context(adapter.package())
            cases.update(gear=lambda folder: adapter.gear(folder, extended=args.profile == "nightly"), glu=adapter.glu)
            if "gdi-desktop-blit" in selected:
                fixture = args.gdi_probe.resolve(strict=True)
                cases["gdi-desktop-blit"] = lambda folder: gdi_blit_case(adapter, fixture, folder)
        if system == "windows" and args.windows_bridge:
            if not args.windows_disposable:
                raise ValueError("Use a disposable Windows desktop with an empty CAD session")
            identity = {"bridge": engine.sha(args.windows_bridge), "template": engine.sha(args.windows_template)}
            cases["gear"] = windows_case(args.windows_bridge, args.windows_template)
        if "propertymanager-ui" in selected:
            capture = engine.load(args.ui_candidate)
            build = capture.get("build") or {}
            overlay = build.get("overlay")
            if identity.get("overlay_manifest") and identity["overlay_manifest"] != overlay:
                raise ValueError("The live UI evidence and the QA package have different overlay hashes")
            if not identity:
                identity = {"package_version": build.get("package_version"), "overlay_manifest": overlay,
                            "ui_candidate_sha256": engine.sha(args.ui_candidate)}
        report = engine.run(args.profile, system, args.out.resolve(), cases, policy, selected, identity,
                            checkout=args.candidate_checkout or engine.ROOT, attempts_override=args.attempts)
    if any(item["status"] in {"FAILED", "PARTIAL", "FLAKY"} for item in report["checks"].values()):
        triage_path = args.out.resolve().with_name(args.out.name + "-triage.json")
        triage(args.out / "report.json", triage_path)
    if args.prepare_repairs and report["clean"]:
        for name, result in report["checks"].items():
            if result["status"] == "FAILED" and len(result["attempts"]) > 1:
                plan = args.out.resolve().with_name(f"{args.out.name}-{name}-repair.json")
                remediation.prepare(args.out / "report.json", name, plan)
                print(f"{name}: isolated repair plan written to {plan}")
    for check, value in report["checks"].items():
        print(f"{check}: {value['status']}")
    return int(any(check["status"] in {"FAILED", "PARTIAL", "FLAKY"}
                   or (policy["checks"][name].get("required") and check["status"] == "NOT TESTED")
                   for name, check in report["checks"].items()))


def compare(mac_path, windows_path):
    mac, windows = remediation.intact(mac_path), remediation.intact(windows_path)
    if (mac["platform"], windows["platform"]) != ("mac", "windows") or mac["policy"] != windows["policy"]:
        raise ValueError("Both runs must use the same policy, one on the Mac and one on Windows")
    left, right = (report["checks"].get("gear", {}) for report in (mac, windows))
    if left.get("status") != "PASSED" or right.get("status") != "PASSED":
        raise ValueError("A passing end-to-end gear result is required on both platforms")
    if windows["candidate"].get("template") != mac["candidate"]["settings"]["template_sha256"]:
        raise ValueError("Part template digests differ")
    references = [attempt["result"] for attempt in right["attempts"]]
    candidates = [attempt["result"] for attempt in left["attempts"]]
    for result in references + candidates:
        for stage, thickness in (("original", THICKNESS), ("changed", CHANGED_THICKNESS),
                                 ("reopened", CHANGED_THICKNESS)):
            value = result[stage]
            engine.require(value["instances"] == TEETH and value["bodies"] == 1,
                           "differential.geometry", f"{stage}: invalid pattern or body count")
            verify_pattern(value["centers"])
            verify_volume(value["volume"], thickness)
            engine.require(len(value["feature_types"]) == 3, "differential.features", f"{stage}: incomplete tree")
    for candidate in candidates:
        for reference in references:
            if candidate["revision"] != reference["revision"]:
                raise ValueError("SOLIDWORKS revisions differ")
            for stage in ("original", "changed", "reopened"):
                a, b = candidate[stage], reference[stage]
                for key in ("bodies", "instances", "feature_types"):
                    engine.require(a[key] == b[key], "differential." + key, f"{stage}: {a[key]} != {b[key]}")
                engine.require(engine.close(a["volume"], b["volume"], absolute=2e-10),
                               "differential.volume", f"{stage}: volume differs")
                for point in a["centers"]:
                    engine.require(sum(all(engine.close(x, y, absolute=2e-6) for x, y in zip(point, other))
                                       for other in b["centers"]) == 1, "differential.centers", f"{stage}: {point}")
    reference = references[0]
    return {"status": "PASSED", "mode": "native-windows-differential", "revision": reference["revision"],
            "metrics": ["solid bodies", "cut centers", "pattern count", "feature types", "volume"],
            "visual_method": "Each platform must pass the local redraw invariant"}


def bisect_verdict(report_path, check, signature, checkout):
    try:
        report = remediation.intact(report_path)
        if report.get("clean") is not True or report.get("commit") != engine.git("rev-parse", "HEAD", checkout=checkout):
            return 125
        attempts = report["checks"].get(check, {}).get("attempts", [])
        state = engine.summarize(attempts)
        if state == "PASSED":
            return 0
        return 1 if state == "FAILED" and len(attempts) >= 2 and all(
            item.get("signature") == signature for item in attempts) else 125
    except (ValueError, KeyError, TypeError, OSError, sp.SubprocessError):
        return 125


def triage(report_path, output):
    report = remediation.intact(report_path)
    defects = []
    zones = {"ui": "Wine/Win32/window lifecycle", "visual": "OpenGL/Metal/presentation",
             "geometry": "SOLIDWORKS model/COM/guest execution", "graphics": "GLU/CADMetalGL",
             "gear": "SOLIDWORKS COM or guest execution"}
    for check, data in report["checks"].items():
        for i, attempt in enumerate(data["attempts"], 1):
            if attempt["status"] == "PASSED":
                continue
            folder = f"{check}-{i}"
            trace = report_path.parent / folder / "steps.json"
            signature = attempt["signature"]
            defects.append({"check": check, "status": data["status"], "signature": signature,
                            "attempt": folder, "probable_subsystem": zones.get(signature.split(".")[0], check),
                            "failing_prefix": [phase["step"] for phase in engine.load(trace)] if trace.exists() else [],
                            "detail": attempt["detail"],
                            "evidence": [path for path in report["evidence"] if path.startswith(folder + "/")]})
    engine.write(output, {"commit": report["commit"], "candidate": report["candidate"], "defects": defects})
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    policy = engine.load(engine.POLICY)
    run_parser = sub.add_parser("run")
    run_parser.add_argument("--out", type=Path, required=True)
    run_parser.add_argument("--profile", choices=("quick", "integration", "release", "nightly"), default="quick")
    run_parser.add_argument("--changed", action="append", default=[])
    run_parser.add_argument("--only", choices=policy["checks"], action="append")
    run_parser.add_argument("--attempts", type=int, default=1)
    run_parser.add_argument("--prepare-repairs", action="store_true",
                            help="Create isolated branches for reproduced failures in clean checkouts")
    run_parser.add_argument("--candidate-checkout", type=Path, help="Clean candidate checkout when the QA driver lives in a separate checkout")
    run_parser.add_argument("--lab", type=Path)
    run_parser.add_argument("--slot", default="dev-v070")
    run_parser.add_argument("--runtime", type=Path)
    run_parser.add_argument("--app", type=Path, default=Path("/Applications/SOLIDWORKS 2025.app"))
    run_parser.add_argument("--zip", type=Path)
    run_parser.add_argument("--dmg", type=Path)
    run_parser.add_argument("--windows-bridge", type=Path)
    run_parser.add_argument("--windows-template", type=Path, default=Path(TEMPLATE))
    run_parser.add_argument("--windows-disposable", action="store_true")
    run_parser.add_argument("--preview-fixture", type=Path, help="Private SOLIDWORKS part with complete display mesh")
    run_parser.add_argument("--gdi-probe", type=Path, help="Compiled x64 Win32 contract fixture for desktop BitBlt QA")
    run_parser.add_argument("--ui-reference", type=Path)
    run_parser.add_argument("--ui-candidate", type=Path)
    inventory = sub.add_parser("inventory", help="Discover tested and unexplored Win32 controls in captured states")
    inventory.add_argument("reports", type=Path, nargs="+")
    cov = sub.add_parser("coverage")
    cov.add_argument("reports", type=Path, nargs="+")
    diff = sub.add_parser("compare")
    diff.add_argument("mac", type=Path)
    diff.add_argument("windows", type=Path)
    tri = sub.add_parser("triage")
    tri.add_argument("report", type=Path)
    tri.add_argument("output", type=Path)
    shrink = sub.add_parser("minimize")
    shrink.add_argument("sequence", type=Path)
    shrink.add_argument("--runner", type=Path, required=True)
    shrink.add_argument("--signature", required=True)
    shrink.add_argument("--budget", type=int, default=24)
    shrink.add_argument("--out", type=Path, required=True)
    repair = sub.add_parser("prepare-repair")
    repair.add_argument("report", type=Path)
    repair.add_argument("--check", choices=policy["checks"], required=True)
    repair.add_argument("--out", type=Path, required=True)
    review = sub.add_parser("verify-repair")
    review.add_argument("before", type=Path)
    review.add_argument("after", type=Path)
    review.add_argument("review", type=Path)
    review.add_argument("--signature", type=Path, required=True)
    review.add_argument("--allowed-reviewers", type=Path, required=True)
    review.add_argument("--check", choices=policy["checks"], required=True)
    verdict = sub.add_parser("bisect-verdict", help="Exit 0 for good, 1 for the target defect, 125 for inconclusive")
    verdict.add_argument("report", type=Path)
    verdict.add_argument("--check", required=True, choices=policy["checks"])
    verdict.add_argument("--signature", required=True)
    verdict.add_argument("--checkout", type=Path, default=engine.ROOT)
    gate = sub.add_parser("gate")
    gate.add_argument("--report", type=Path, required=True)
    gate.add_argument("--baseline", type=Path, required=True)
    gate.add_argument("--commit", default=None)
    gate.add_argument("archives", type=Path, nargs=2)
    args = parser.parse_args()
    try:
        if args.action == "run":
            return run(args, policy)
        if args.action == "triage":
            return triage(args.report, args.output)
        if args.action == "minimize":
            reduce.replay_sequence(args.sequence, args.runner.resolve(strict=True), args.signature, args.out, args.budget)
            return 0
        if args.action == "prepare-repair":
            print(remediation.prepare(args.report, args.check, args.out))
            return 0
        if args.action == "verify-repair":
            print(json.dumps(remediation.verify(args.before, args.after, args.check, args.review, args.signature, args.allowed_reviewers), ensure_ascii=False))
            return 0
        if args.action == "bisect-verdict":
            return bisect_verdict(args.report, args.check, args.signature, args.checkout)
        if args.action == "gate":
            failures = engine.gate(args.report, args.baseline, args.archives,
                                   args.commit or engine.git("rev-parse", "HEAD"), policy)
            print("\n".join(failures) if failures else "Release QA passed")
            return int(bool(failures))
        if args.action == "compare":
            data = compare(args.mac, args.windows)
        elif args.action == "inventory":
            controls = {}
            for path in args.reports:
                report = remediation.intact(path)
                for name in report["evidence"]:
                    if not name.endswith(("windows-before.json", "windows-after.json")):
                        continue
                    frame = engine.load(path.parent / name)
                    for window in frame["windows"]:
                        for control in window.get("controls", []):
                            key = (window["class"], control["class"], control["id"], control["text"])
                            item = controls.setdefault(key, {"frame_class": key[0], "class": key[1],
                                                             "id": key[2], "label": key[3], "observations": [],
                                                             "status": "NOT TESTED"})
                            item["observations"].append({"commit": report["commit"], "state": name,
                                                         "visible": control["visible"], "enabled": control["enabled"]})
            data = list(controls.values())
        else:
            data = engine.coverage([remediation.intact(path) for path in args.reports], policy)
        print(json.dumps(data, ensure_ascii=False, indent=2))
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, sp.SubprocessError, engine.Violation) as error:
        print(f"QA: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
