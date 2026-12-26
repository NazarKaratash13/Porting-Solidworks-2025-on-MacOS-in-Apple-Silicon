"""The SOLIDWORKS COM API for the engine, through SwBridge.exe (com-bridge/sw_bridge.c).

SwBridge is a small Windows console program. It reads one JSON request per line on stdin, makes the COM call
and answers one JSON line on stdout. It quits when SOLIDWORKS exits or when its stdin closes.
"""
import itertools
import json
import queue
import subprocess as sp
from threading import Lock, Thread
import time


class ComError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    @property
    def gone(self):
        """SOLIDWORKS or the bridge is no longer there."""
        return self.code in ("disconnected", "bridge_exited", "not_running", "invalid_handle")


class Typed:
    """An argument whose Windows type must be stated, such as Typed("bstr[]", names)."""

    def __init__(self, kind, value):
        self.kind, self.value = kind, value


def texts(values):
    return Typed("bstr[]", [str(value) for value in values])


class Object:
    """A COM object. Methods: part.call("GetTitle"); properties: part.get("Visible"), part.put("Name", "x")."""

    def __init__(self, bridge, handle):
        self.bridge, self.handle = bridge, handle

    def call(self, name, *arguments, timeout=600):
        return self.bridge.invoke(self.handle, name, arguments, None, timeout)

    def get(self, name, *arguments):
        return self.bridge.invoke(self.handle, name, arguments, "get")

    def put(self, name, value):
        return self.bridge.invoke(self.handle, name, (value,), "put")


class Bridge:
    """One SwBridge process. Not for several threads at once."""

    def __init__(self, command, env, cwd):
        self.process = sp.Popen(command, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, env=env, cwd=cwd)
        self.identifiers = itertools.count(1)
        self.answers = queue.Queue()
        self.handles, self.lock = set(), Lock()
        self.wanted = lambda: True  # asked while an answer is awaited; when false, the wait ends as "gone"
        Thread(target=self.read, daemon=True, name="SwBridge").start()
        self.application = Object(self, 1)

    def ready(self):
        """Connected to a SOLIDWORKS that is neither busy, nor asking the user something, nor closing.

        Nothing else may be called before this, nor while it is false."""
        state = self.request("ready", 30)
        if state["ready"] and not state["connected"]:
            self.request("connect", 90, timeout_ms=8000)
        return state["ready"]

    def read(self):
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("event") == "solidworks_exited":
                break
            if "id" in message:
                self.answers.put(message)
        self.answers.put(None)

    def request(self, operation, timeout, **fields):
        identifier = next(self.identifiers)
        line = json.dumps({"id": identifier, "op": operation, **fields}, ensure_ascii=False) + "\n"
        try:
            self.process.stdin.write(line.encode())
            self.process.stdin.flush()
            until = time.monotonic() + timeout
            while True:
                try:
                    message = self.answers.get(timeout=max(0.01, min(0.5, until - time.monotonic())))
                except queue.Empty:
                    if not self.wanted():
                        raise ComError("bridge_exited", "The session has ended") from None
                    if time.monotonic() >= until:
                        raise
                    continue
                if message is None:
                    self.answers.put(None)
                    raise ComError("bridge_exited", "SOLIDWORKS has closed")
                if message["id"] == identifier:
                    break  # an earlier request that timed out may still be answered before it
        except queue.Empty:
            raise ComError("timeout", f"SOLIDWORKS did not answer within {timeout} s") from None
        except (OSError, ValueError):
            raise ComError("bridge_exited", "SOLIDWORKS has closed") from None
        if message.get("ok"):
            return message.get("result")
        error = message.get("error") or {}
        raise ComError(error.get("code", "error"), error.get("detail") or error.get("message", operation))

    def invoke(self, handle, name, arguments, kind, timeout=120):
        fields = {"kind": kind} if kind else {}
        result = self.request("invoke", timeout, h=handle, name=name,
                              args=[self.argument(item) for item in arguments], **fields)
        value = self.value(result.get("value"))
        out = result.get("out")
        return (value, *(self.value(item.get("value")) for item in out)) if out else value

    @staticmethod
    def argument(value):
        if isinstance(value, Object):
            return {"$h": value.handle}
        return {"$t": value.kind, "v": value.value} if isinstance(value, Typed) else value

    def value(self, value):
        if isinstance(value, dict) and isinstance(value.get("$h"), int):
            self.handles.add(value["$h"])
            return Object(self, value["$h"])
        return [self.value(item) for item in value] if isinstance(value, list) else value

    def release(self):
        """Let go of every object but the application. After a timeout the bridge is still busy with the call."""
        handles = sorted(self.handles - {self.application.handle})
        self.handles.clear()
        if handles:
            self.request("release", 30, handles=handles)

    def let_go(self):
        """Hold nothing of SOLIDWORKS until the next `ready`, which connects again."""
        self.handles.clear()
        self.request("disconnect", 30)

    def close(self):
        try:
            # The bridge lets go of SOLIDWORKS and quits at the end of its input, even in the middle of a call.
            # Killing it instead would leave SOLIDWORKS with references that nobody releases.
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(8)
        except sp.TimeoutExpired:
            self.process.kill()
            self.process.wait(5)
