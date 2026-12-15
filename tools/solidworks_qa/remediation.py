"""Isolate a repeatable defect and check the evidence supplied with a fix."""
import hashlib
from pathlib import Path
import subprocess as sp

from .engine import ROOT, evidence, git, load, recorded_attempts, summarize, write


def intact(path):
    report = load(path)
    if (report.get("evidence") != evidence(path.parent) or not report.get("evidence")
            or not recorded_attempts(report, path)):
        raise ValueError(f"{path}: evidence files are missing or changed")
    return report


def prepare(report_path, check, output):
    report = intact(report_path)
    attempts = report["checks"].get(check, {}).get("attempts", [])
    if len(attempts) < 2 or summarize(attempts) != "FAILED":
        raise ValueError("A repair branch requires two reproductions of the same failure")
    revision = report["commit"]
    if git("rev-parse", "--verify", revision + "^{commit}") != revision:
        raise ValueError("The affected revision must be present in this repository")
    signature = attempts[0]["signature"]
    key = hashlib.sha256(f"{revision}:{check}:{signature}".encode()).hexdigest()[:12]
    path = Path.home() / ".codex/worktrees" / f"qa-fix-{key}" / ROOT.name
    branch = f"qa/fix-{key}"
    if not path.exists():
        sp.run(["git", "-C", ROOT, "worktree", "add", "-b", branch, path, revision],
               check=True, timeout=30)
    confirm = sp.check_output(["git", "-C", path, "branch", "--show-current"], text=True).strip()
    if confirm != branch:
        raise RuntimeError("The repair location belongs to another branch")
    write(output, {"worktree": str(path), "branch": branch, "bad_commit": revision, "check": check,
                   "signature": signature, "failure_report": str(report_path.resolve()),
                   "stage": "AWAITING_PATCH", "review": "PENDING"})
    return path


def verify(before_path, after_path, check, review_path, signature, allowed_reviewers):
    before, after, review = intact(before_path), intact(after_path), load(review_path)
    if not before["clean"] or not after["clean"]:
        raise ValueError("Repair verification requires a clean checkout for each result")
    if (before["policy"], before["platform"], before["candidate"].get("settings")) != (
            after["policy"], after["platform"], after["candidate"].get("settings")):
        raise ValueError("Repair proof requires comparable environment and policy")
    original, fixed = before["checks"][check], after["checks"][check]
    if summarize(original["attempts"]) != "FAILED" or len(original["attempts"]) < 2:
        raise ValueError("The old build must reproduce the defect")
    if summarize(fixed["attempts"]) != "PASSED" or len(fixed["attempts"]) < 2:
        raise ValueError("The exact fix must pass at least two attempts")
    policy = load(Path(__file__).with_name("policy.json"))
    for name in set(before["checks"]) | {name for name, cfg in policy["checks"].items() if cfg.get("required")}:
        if after["checks"].get(name, {}).get("status") != "PASSED":
            raise ValueError(f"Regression evidence is missing or failed: {name}")
    old, new = before["commit"], after["commit"]
    if old == new or sp.run(["git", "-C", ROOT, "merge-base", "--is-ancestor", old, new]).returncode != 0:
        raise ValueError("The fix must descend from the failing commit")
    if git("diff", "--diff-filter=DMRT", "--name-only", old, new, "--", "tools/solidworks_qa/",
           "tools/test_solidworks_qa.py", "experiments/native-arm64-fex/tests/"):
        raise ValueError("The proposed repair changes existing QA checks or test criteria")
    if review.get("decision") != "APPROVED" or review.get("commit") != new or not review.get("reviewer"):
        raise ValueError("A separate reviewer must approve the exact fix commit")
    if review["reviewer"].casefold() == git("show", "-s", "--format=%ae", new).casefold():
        raise ValueError("The patch author cannot provide the independent review")
    verify_review = sp.run(["ssh-keygen", "-Y", "verify", "-f", allowed_reviewers, "-I", review["reviewer"],
                            "-n", "solidworks-qa-review", "-s", signature], input=review_path.read_bytes(),
                           capture_output=True, timeout=15)
    if verify_review.returncode:
        raise ValueError("The review signature does not match an authorized independent reviewer")
    return {"fix": new, "check": check, "reviewer": review["reviewer"], "status": "READY_FOR_INTEGRATION"}
