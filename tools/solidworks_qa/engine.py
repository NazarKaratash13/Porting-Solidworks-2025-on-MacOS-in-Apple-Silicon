"""Scenario contracts, results, regression decisions and functional coverage."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import re
from pathlib import Path
import statistics
import subprocess
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
POLICY = Path(__file__).with_name("policy.json")
SCHEMA = 1
STATUS = {"PASSED", "FAILED", "FLAKY", "PARTIAL", "NOT TESTED", "UNSUPPORTED"}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def sha(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def git(*args, checkout=ROOT):
    return subprocess.check_output(["git", "-C", str(checkout), *args], text=True, timeout=30).strip()


def clean_checkout(checkout=ROOT):
    return not git("status", "--porcelain", "--untracked-files=normal", "--", ".", ":(exclude).serena",
                   checkout=checkout)


def now():
    return datetime.now(timezone.utc).isoformat()


class Violation(Exception):
    def __init__(self, check, detail):
        super().__init__(detail)
        self.check = check


def require(condition, check, detail):
    if not condition:
        raise Violation(check, detail)


def close(actual, expected, *, absolute=1e-8, relative=1e-6):
    return (type(actual) in (float, int) and math.isfinite(actual)
            and math.isclose(actual, expected, abs_tol=absolute, rel_tol=relative))


def suite(profile, paths, policy):
    if profile != "quick" or not paths:
        return [name for name, cfg in policy["checks"].items() if profile in cfg["profiles"]]
    return [name for name, cfg in policy["checks"].items() if "quick" in cfg["profiles"]
            and (cfg.get("always") or any(path.startswith(prefix)
                for path in paths for prefix in cfg.get("paths", [])))]


def run_attempt(fn, folder):
    folder.mkdir()
    start = time.monotonic()
    try:
        result = fn(folder)
        return {"status": "PASSED", "seconds": time.monotonic() - start, "result": result}
    except Violation as error:
        return {"status": "FAILED", "seconds": time.monotonic() - start,
                "signature": error.check, "detail": str(error)}
    except Exception as error:
        (folder / "harness-error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        return {"status": "PARTIAL", "seconds": time.monotonic() - start,
                "signature": type(error).__name__, "detail": str(error)}


def summarize(attempts):
    outcomes = {(item["status"], item.get("signature")) for item in attempts}
    return "FLAKY" if len(outcomes) > 1 else attempts[0]["status"] if attempts else "NOT TESTED"


def evidence(folder):
    return {path.relative_to(folder).as_posix(): sha(path)
            for path in sorted(folder.rglob("*")) if path.is_file() and not path.is_symlink()
            and path.name not in {"report.json", "report.json.tmp"}}


def run(profile, platform, folder, cases, policy, selected, identity, checkout=ROOT, attempts_override=1):
    folder.mkdir(parents=True, mode=0o700, exist_ok=False)
    report = {"schema": SCHEMA, "created": now(), "commit": git("rev-parse", "HEAD", checkout=checkout),
              "harness_commit": git("rev-parse", "HEAD"), "clean": clean_checkout(checkout) and clean_checkout(), "policy": sha(POLICY), "platform": platform,
              "profile": profile, "candidate": identity, "checks": {}}
    for name in selected:
        checks = policy["checks"][name]
        action = cases.get(name)
        attempts = []
        if action and platform in checks["platforms"]:
            count = max(attempts_override, checks.get("repeat", {}).get(profile, 1))
            for i in range(count):
                attempt = run_attempt(action, folder / f"{name}-{i + 1}")
                attempts.append(attempt)
                # Reproduce an unexpected result in a fresh attempt, even on quick runs.
                if count == 1 and attempt["status"] == "FAILED":
                    attempts.append(run_attempt(action, folder / f"{name}-2"))
        status = summarize(attempts)
        if platform not in checks["platforms"]:
            status = "UNSUPPORTED"
        for index, attempt in enumerate(attempts, 1):
            trace = folder / f"{name}-{index}" / "steps.json"
            if trace.is_file():
                attempt["steps"] = {step["step"]: step["status"] for step in load(trace)}
            write(trace.with_name("attempt.json"), attempt)
        report["checks"][name] = {"status": status, "attempts": attempts}
        report["evidence"] = evidence(folder)
        write(folder / "report.json", report)
    report["clean"] = (report["clean"] and clean_checkout(checkout) and clean_checkout()
                       and report["commit"] == git("rev-parse", "HEAD", checkout=checkout)
                       and report["harness_commit"] == git("rev-parse", "HEAD"))
    report["evidence"] = evidence(folder)
    write(folder / "report.json", report)
    return report


def coverage(reports, policy):
    unique = {}
    for report in reports:
        content = json.dumps(report, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        unique.setdefault(content, report)
    reports = list(unique.values())
    result = {}
    for feature, definition in policy["features"].items():
        required = definition["checks"]
        history, last_pass = [], None
        for report in sorted(reports, key=lambda report: report["created"]):
            observed = {name: report["checks"][name]["status"] for name in required if name in report["checks"]}
            if not observed:
                continue
            for name, steps in definition.get("stages", {}).items():
                if name in observed and observed[name] != "UNSUPPORTED":
                    stage_attempts = []
                    for attempt in report["checks"][name]["attempts"]:
                        statuses = [attempt.get("steps", {}).get(step) for step in steps]
                        overall = attempt.get("status")
                        if "FAILED" in statuses:
                            status = "FAILED"
                        elif "FLAKY" in statuses:
                            status = "FLAKY"
                        elif overall == "PASSED" and statuses and all(item == "PASSED" for item in statuses):
                            status = "PASSED"
                        elif overall == "FLAKY" and any(item in ("PASSED", "PARTIAL") for item in statuses):
                            status = "FLAKY"
                        elif overall in {"PASSED", "FAILED", "PARTIAL"} and any(
                                item in ("PASSED", "PARTIAL") for item in statuses):
                            status = "PARTIAL"
                        else:
                            status = "NOT TESTED"
                        stage_attempts.append({"status": status,
                                               "signature": attempt.get("signature") if status == "FAILED" else None})
                    observed[name] = summarize(stage_attempts)
            states = set(observed.values())
            if "FAILED" in states:
                status = "FAILED"
            elif "FLAKY" in states:
                status = "FLAKY"
            elif len(observed) == len(required) and states == {"PASSED"}:
                status = "PASSED"
                last_pass = report["created"]
            elif states == {"UNSUPPORTED"} and len(observed) == len(required):
                status = "UNSUPPORTED"
            elif states <= {"NOT TESTED", "UNSUPPORTED"}:
                status = "NOT TESTED"
            else:
                status = "PARTIAL"
            history.append({"created": report["created"], "commit": report["commit"], "status": status,
                            "platform": report["platform"], "checks": observed,
                            "defects": [a["signature"] for name in observed
                                        for a in report["checks"][name]["attempts"] if "signature" in a],
                            "evidence": report.get("evidence", {})})
        result[feature] = {**definition, "status": history[-1]["status"] if history else "NOT TESTED",
                           "last_pass": last_pass, "history": history}
    return result


def durations(check):
    return [a.get("result", {}).get("rebuild_seconds") for a in check.get("attempts", [])
            if a["status"] == "PASSED"]


def recorded_attempts(report, report_path):
    checks = report.get("checks")
    if report.get("schema") != SCHEMA or not isinstance(checks, dict):
        return False
    try:
        for name, check in checks.items():
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
                return False
            if not isinstance(check, dict):
                return False
            attempts = check.get("attempts")
            status = check.get("status")
            if not isinstance(attempts, list) or status not in STATUS:
                return False
            if attempts:
                if any(not isinstance(attempt, dict) or attempt.get("status") not in STATUS for attempt in attempts):
                    return False
                if summarize(attempts) != status:
                    return False
            elif status not in {"NOT TESTED", "UNSUPPORTED"}:
                return False
            for number, attempt in enumerate(attempts, 1):
                folder = Path(report_path).parent / f"{name}-{number}"
                record = folder / "attempt.json"
                if folder.is_symlink() or record.is_symlink() or not record.is_file() or load(record) != attempt:
                    return False
    except (OSError, ValueError, TypeError, KeyError):
        return False
    return True



def gate(report_path, baseline_path, archives, commit, policy):
    report, baseline = load(report_path), load(baseline_path)
    failures = []
    actual = {Path(path).name: sha(path) for path in archives}
    if (report.get("schema"), report.get("policy"), report.get("commit"), report.get("clean"),
            report.get("platform"), report.get("profile")) != (SCHEMA, sha(POLICY), commit, True, "mac", "release"):
        failures.append("Report must come from this clean commit and policy on the Mac release profile")
    if report.get("candidate", {}).get("archives") != actual or len(actual) != 2:
        failures.append("Candidate package digests differ")
    if (report.get("evidence") != evidence(Path(report_path).parent) or not report.get("evidence")
            or not recorded_attempts(report, report_path)):
        failures.append("Evidence files are absent or differ")
    if (baseline.get("schema"), baseline.get("platform"), baseline.get("profile"), baseline.get("clean")) != (
            SCHEMA, "mac", "release", True):
        failures.append("Invalid accepted baseline")
    if (not baseline.get("candidate", {}).get("archives")
            or baseline.get("evidence") != evidence(Path(baseline_path).parent)
            or not recorded_attempts(baseline, baseline_path)):
        failures.append("Accepted baseline is missing package or evidence digests")
    if report.get("candidate", {}).get("settings") != baseline.get("candidate", {}).get("settings"):
        failures.append("Candidate and baseline environment settings differ")
    if report.get("candidate", {}).get("archives") == baseline.get("candidate", {}).get("archives"):
        failures.append("Candidate must be compared to the prior accepted build")
    for name, rule in policy["checks"].items():
        observed = report.get("checks", {}).get(name, {})
        previous = baseline.get("checks", {}).get(name, {})
        attempts = observed.get("attempts", [])
        state = summarize(attempts)
        if state != observed.get("status"):
            failures.append(f"{name}: inconsistent attempt statuses")
        if rule.get("required"):
            if state != "PASSED" or len(attempts) < rule.get("repeat", {}).get("release", 1):
                failures.append(f"{name}: required check is {state}")
        elif state in {"FAILED", "FLAKY"}:
            signatures = Counter(a.get("signature") for a in attempts if a["status"] == "FAILED")
            accepted = Counter(a.get("signature") for a in previous.get("attempts", [])
                               if a["status"] == "FAILED")
            if rule.get("critical", True) or signatures - accepted or state != previous.get("status"):
                failures.append(f"{name}: new or worsened {state.lower()} result")
        if "max_regression" in rule:
            old, new = durations(previous), durations(observed)
            required_n = rule.get("repeat", {}).get("release", 1)
            if (len(old) < required_n or len(new) < required_n
                    or any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in old + new)):
                failures.append(f"{name}: missing valid performance samples")
            elif statistics.median(new) > statistics.median(old) * (1 + rule["max_regression"]):
                failures.append(f"{name}: rebuild time regressed beyond {rule['max_regression']:.0%}")
    required_features = [name for name, definition in policy.get("features", {}).items()
                         if definition.get("release_required")]
    if required_features:
        try:
            features = coverage([report], policy)
        except (KeyError, TypeError, ValueError):
            failures.append("Cannot validate required feature coverage")
        else:
            for name in required_features:
                state = features[name]["status"]
                if state != "PASSED":
                    failures.append(f"{name}: required feature is {state}")
    return failures
