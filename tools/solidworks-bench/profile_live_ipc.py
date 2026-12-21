#!/usr/bin/env python3
"""Measure local request, dispatch, and notification timings in a disposable session."""

import argparse
import json
import math
import os
from pathlib import Path
import select
import subprocess
import time


class Session:
    def __init__(self, child):
        self.child = child
        self.buffer = bytearray()
        self.events = []

    def receive(self, deadline):
        while time.monotonic() < deadline:
            if b"\n" in self.buffer:
                line, _, remaining = self.buffer.partition(b"\n")
                self.buffer[:] = remaining
                kind, _, body = line.partition(b"\t")
                if kind not in (b"SWV3-IPC/1", b"SWV3-EVENT/1"):
                    continue
                arrival = time.perf_counter_ns()
                payload = json.loads(body)
                return kind, payload, arrival, time.perf_counter_ns() - arrival
            if not select.select([self.child.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                break
            portion = os.read(self.child.stdout.fileno(), 65536)
            if not portion:
                raise EOFError("Probe closed its response pipe")
            self.buffer.extend(portion)
            if len(self.buffer) > 16_000_000:
                raise ValueError("Probe response exceeded the diagnostic limit")
        raise TimeoutError("Probe reply timed out; the command was not retried")

    def request(self, *fields):
        started = time.perf_counter_ns()
        data = ("\t".join(fields) + "\n").encode("utf-8")
        encoded = time.perf_counter_ns() - started
        sent = time.perf_counter_ns()
        self.child.stdin.write(data)
        deadline = time.monotonic() + 25
        while True:
            kind, payload, arrival, decoded = self.receive(deadline)
            if kind == b"SWV3-EVENT/1":
                self.events.append((payload, arrival))
            elif kind == b"SWV3-IPC/1":
                return payload, {"round_trip_ns": arrival - sent, "host_encode_ns": encoded,
                                 "host_json_decode_ns": decoded}, sent

    def active_document_event(self, sent):
        deadline = time.monotonic() + 15
        while True:
            while self.events:
                event, arrival = self.events.pop(0)
                if arrival >= sent and event.get("mask", 0) & 1:
                    return {"open_to_callback_receipt_ns": arrival - sent,
                            "callback_to_publish_ns": event["callback_to_publish_ns"]}
            kind, event, arrival, _ = self.receive(deadline)
            if kind == b"SWV3-EVENT/1":
                self.events.append((event, arrival))


def percentiles(values):
    ordered = sorted(values)
    return {f"p{percentile}_ms": ordered[math.ceil(len(ordered) * percentile / 100) - 1] / 1e6
            for percentile in (50, 95, 99)}


def windows_path(path):
    return "Z:" + str(path.resolve(strict=True)).replace("/", "\\")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--command-in-progress", action="store_true")
    parser.add_argument("--event-fixtures", type=Path, nargs=2)
    parser.add_argument("--event-samples", type=int, default=12)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("transport", nargs="+", help="ARM64 client, Wine runtime, prefix, and Probe.exe")
    args = parser.parse_args()
    if len(args.transport) != 4 or not 1 <= args.samples <= 500 or not 1 <= args.event_samples <= 50:
        parser.error("expected four transport fields and positive bounded sample counts")

    modes = ["ping", "visible", "visible-cached", "visibility"]
    if args.command_in_progress:
        modes.append("visibility-in-progress")
    runs = {mode: [] for mode in modes}
    event_runs = []
    with subprocess.Popen([*args.transport, "session"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, bufsize=0) as child:
        session = Session(child)
        try:
            kind, ready, _, _ = session.receive(time.monotonic() + 20)
            if kind != b"SWV3-EVENT/1" or ready["kind"] != "ready":
                raise RuntimeError(f"unexpected startup reply: {ready}")
            for mode in modes:
                response, _, _ = session.request("profile", mode)
                if response.get("ok") is not True:
                    raise RuntimeError((mode, response))
            for _ in range(args.samples):
                for mode in modes:
                    result, elapsed, _ = session.request("profile", mode)
                    if result.get("ok") is not True:
                        raise RuntimeError((mode, result))
                    runs[mode].append({**result, **elapsed})
            if args.event_fixtures:
                alternate = [windows_path(path) for path in args.event_fixtures]
                for index in range(args.event_samples):
                    reply, elapsed, sent = session.request("open", alternate[index % 2])
                    if reply.get("ok") is not True:
                        raise RuntimeError(reply)
                    event_runs.append({**elapsed, **session.active_document_event(sent)})
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()

    series = {**runs, "active-document-event": event_runs}
    summary = {key: {field: percentiles([sample[field] for sample in rows])
                     for field in rows[0] if field.endswith("_ns")}
               for key, rows in series.items() if rows}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump({"samples": series, "summary": summary}, stream, indent=2)
        stream.write("\n")
    for name, fields in summary.items():
        print(name, fields.get("round_trip_ns"))


if __name__ == "__main__":
    main()
