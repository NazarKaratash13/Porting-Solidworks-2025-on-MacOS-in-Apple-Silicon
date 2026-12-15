"""Find a shorter replay that preserves a confirmed failure signature."""
import json
from pathlib import Path
import subprocess as sp

from .engine import load, write


def minimize(initial, reproduces, budget):
    """Delta debugging. The predicate must recreate state for every call."""
    current, grain, count = list(initial), 2, 0
    if budget < 1 or not current:
        raise ValueError("A replay needs steps and a positive trial budget")
    count += 1
    if not reproduces(current):
        raise ValueError("The original sequence did not reproduce the target failure")
    while len(current) > 1 and count < budget:
        chunk = (len(current) + grain - 1) // grain
        for start in range(0, len(current), chunk):
            subset = current[:start] + current[start + chunk:]
            if not subset:
                continue
            count += 1
            if reproduces(subset):
                current, grain = subset, max(2, grain - 1)
                break
            if count == budget:
                return current, count, False
        else:
            if grain >= len(current):
                return current, count, True
            grain = min(grain * 2, len(current))
    return current, count, len(current) == 1


def replay_sequence(source, runner, signature, output, budget):
    sequence = load(source)
    if not isinstance(sequence, list) or not sequence:
        raise ValueError("The sequence file must contain a nonempty JSON list")
    trials = []
    def reproduces(steps):
        observations = []
        # A temporary state or a different crash must never justify dropping a step.
        for _ in range(2):
            try:
                cp = sp.run([runner], input=json.dumps({"steps": steps, "signature": signature}),
                            text=True, capture_output=True, timeout=180, check=True)
                reply = json.loads(cp.stdout)
                outcome = (reply.get("status"), reply.get("signature"))
            except (OSError, ValueError, sp.SubprocessError):
                outcome = ("UNRESOLVED", None)
            observations.append(outcome)
        trials.append({"steps": steps, "observed": observations})
        return all(outcome == ("FAILED", signature) for outcome in observations)
    result, count, complete = minimize(sequence, reproduces, budget)
    write(Path(output), {"steps": result, "signature": signature, "attempted_reductions": count,
                         "single_removals_checked": complete, "trials": trials})
