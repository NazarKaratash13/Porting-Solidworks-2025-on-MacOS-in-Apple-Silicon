"""Drive one disposable gear-shaped part through the SOLIDWORKS COM and Win32 bridges."""
import math
import random
import struct
import time

from .engine import Violation, close, require, sha, write
from .geometry import (CHANGED_THICKNESS, CUT, RADIUS, TEETH, THICKNESS, verify_pattern,
                       verify_volume)


def bitmap(path):
    """Measure colors in the inner viewport, away from the border and overlay icons."""
    raw = path.read_bytes()
    require(raw[:2] == b"BM" and len(raw) >= 54, "visual.invalid", "Expected an uncompressed viewport bitmap")
    offset, = struct.unpack_from("<I", raw, 10)
    width, signed_height, planes, bits, compression = struct.unpack_from("<iiHHI", raw, 18)
    height = abs(signed_height)
    step = bits // 8
    stride = (width * step + 3) & ~3
    require(planes == 1 and bits in (24, 32) and compression == 0 and 64 <= width <= 8192
            and 64 <= height <= 8192 and 54 <= offset and offset + stride * height <= len(raw),
            "visual.invalid", "Unexpected bitmap layout")
    # Use sampled colors with five-bit channels to avoid counting antialias noise.
    colors = set()
    for y in range(height // 4, height * 3 // 4, 3):
        for x in range(width // 4, width * 3 // 4, 3):
            pixel = offset + y * stride + x * step
            colors.add(tuple(c >> 3 for c in raw[pixel:pixel + 3]))
    require(len(colors) >= 4, "visual.blank", f"Only {len(colors)} colors in the inner viewport")
    return {"size": [width, height], "colors": len(colors), "sha256": sha(path)}


class Gear:
    def __init__(self, bridge, host, guest, folder, typed, com_error):
        self.bridge, self.app, self.typed = bridge, bridge.application, typed
        self.host, self.guest, self.folder = host, guest, folder
        self.com_error = com_error
        self.doc = None
        self.phases = []

    def step(self, key, action):
        journal = self.folder / "steps.json"
        entry = {"step": key, "status": "RUNNING"}
        self.phases.append(entry)
        write(journal, self.phases)
        try:
            result = action()
        except (Violation, self.com_error) as error:
            entry.update(status="FAILED", detail=str(error))
            write(journal, self.phases)
            if isinstance(error, Violation):
                raise
            raise Violation(f"gear.{key}.{error.code}", str(error)) from error
        entry["status"] = "PASSED"
        write(journal, self.phases)
        return result

    def select(self, name, kind, append=False, mark=0):
        require(self.ext.call("SelectByID2", name, kind, 0, 0, 0, append, mark, None, 0),
                "gear.select", f"Cannot select {name} ({kind})")

    def start_sketch(self):
        self.doc.call("ClearSelection2", True)
        self.select(self.plane, "PLANE")
        self.sketch.call("InsertSketch", True)

    def feature_list(self):
        items = []
        feature = self.doc.call("FirstFeature")
        while feature and len(items) < 300:
            items.append((feature.get("Name"), feature.call("GetTypeName2"), feature))
            feature = feature.call("GetNextFeature")
        require(not feature, "gear.features.loop", "Unexpected feature count")
        return items

    def new(self, template):
        require(not self.app.call("GetDocuments") and self.app.get("ActiveDoc") is None, "gear.session-not-empty", "The QA CAD session must start empty")
        self.doc = self.app.call("NewDocument", template, 0, 0, 0)
        require(self.doc is not None, "gear.template", "NewDocument rejected the part template")
        self.ext, self.sketch, self.fm = (self.doc.get(name) for name in
                                          ("Extension", "SketchManager", "FeatureManager"))
        planes = [name for name, kind, _ in self.feature_list() if kind == "RefPlane"]
        require(len(planes) >= 3, "gear.planes", "Expected the three default reference planes")
        self.plane = planes[0]
        self.axis_planes = planes[1:3]
        self.equations = self.doc.call("GetEquationMgr")
        require(self.equations.call("Add2", -1, '"QA_Thickness" = 8mm', True) >= 0,
                "gear.equations.add", "Cannot add the global variable")

    @staticmethod
    def on_curve(segment, points):
        curve = segment.call("GetCurve")
        return curve is not None and all(
            math.dist(curve.call("GetClosestPointOn", *point)[:3], point) <= 2e-6 for point in points)

    def scratch(self):
        self.start_sketch()
        circle = self.sketch.call("CreateCircleByRadius", 0, 0, 0, RADIUS)
        require(circle is not None and close(circle.call("GetRadius"), RADIUS),
                "gear.construction.radius", "Construction circle radius")
        circle.put("ConstructionGeometry", True)
        require(circle.get("ConstructionGeometry") is True, "gear.construction", "Circle must be construction geometry")
        curve = self.sketch.call("CreateEquationSpline2", "0.03*cos(t)", "0.03*sin(t)", "",
                                 "0.1", "0.6", False, 0, 0, 0, True, True)
        require(curve is not None, "gear.parametric", "The parametrized spline could not be created")
        points = [0.010, 0.020, 0, 0.015, 0.023, 0, 0.020, 0.021, 0]
        spline = self.sketch.call("CreateSpline", self.typed("double[]", points))
        require(spline is not None, "gear.spline", "The spline through points could not be created")
        require(self.on_curve(spline, [points[:3], points[3:6], points[-3:]]),
                "gear.spline.points", "The spline does not interpolate the supplied points")
        require(self.on_curve(curve, [(0.03 * math.cos(t), 0.03 * math.sin(t), 0.0) for t in (0.1, 0.3, 0.6)]),
                "gear.parametric.points", "Samples differ from the parametric equations")
        # Selected entities are highlighted by SOLIDWORKS; this exercises Equation Driven Curve's GLU path.
        require(curve.call("Select4", False, None), "gear.parametric.select", "Cannot highlight the equation curve")
        self.doc.call("ViewZoomtofit2")
        self.doc.call("GraphicsRedraw2")
        self.capture("curve")
        self.doc.call("ClearSelection2", True)
        # Rotation and mirror are performed by the sketch tools on a deterministic line.
        self.sketch.put("AddToDB", True)
        try:
            line = self.sketch.call("CreateLine", .029, .011, 0, .034, .012, 0)
            axis = self.sketch.call("CreateCenterLine", 0, -.006, 0, 0, .006, 0)
        finally:
            self.sketch.put("AddToDB", False)
        require(line is not None and axis is not None, "gear.transform.inputs", "Cannot create line and mirror axis")
        require(line.call("Select4", False, None), "gear.rotate.select", "Cannot select the line")
        active = self.sketch.get("ActiveSketch")
        before = len(active.call("GetSketchSegments"))
        self.ext.call("RotateOrCopy", False, 1, False, 0, 0, 0, 0, 0, 1, math.pi / 2)
        rotated = active.call("GetSketchSegments")
        expected_rotation = [(-.011, .029, 0), (-.012, .034, 0)]
        matches = [segment for segment in rotated
                   if segment.call("GetType") == 0 and self.on_curve(segment, expected_rotation)]
        require(len(rotated) == before and len(matches) == 1, "gear.rotate.coordinate",
                "Expected one line at the coordinates after rotation by π/2")
        line = matches[0]
        require(line.call("Select4", False, None) and axis.call("Select4", True, None),
                "gear.mirror.selection", "Cannot select line and mirror axis")
        self.doc.call("SketchMirror")
        segments = active.call("GetSketchSegments")
        require(len(segments) == before + 1, "gear.mirror.count", "Mirror must create one segment")
        expected = [(0.011, 0.029, 0), (0.012, 0.034, 0)]
        require(any(segment.call("GetType") == 0 and self.on_curve(segment, expected) for segment in segments),
                "gear.mirror.coordinates", "Mirrored endpoints are missing")
        self.doc.call("ClearSelection2", True)
        self.sketch.call("InsertSketch", True)

    def sketch_pattern(self):
        self.start_sketch()
        radius = .025
        seed = self.sketch.call("CreateCircleByRadius", radius, 0, 0, .001)
        require(seed and seed.call("Select4", False, None),
                "gear.sketch-pattern.seed", "Cannot select the construction circle")
        seed.put("ConstructionGeometry", True)
        require(self.sketch.call("CreateCircularSketchStepAndRepeat", radius, 0.0, 4, math.pi / 2,
                                 True, "", False, False, False),
                "gear.sketch-pattern.create", "The sketch pattern did not return success")
        active = self.sketch.get("ActiveSketch")
        def circles():
            return [segment.call("GetCurve").get("CircleParams")
                    for segment in active.call("GetSketchSegments") if segment.call("GetType") == 1]
        repeated = circles()
        require(len(repeated) == 4 and all(close(circle[6], .001) for circle in repeated),
                "gear.sketch-pattern.count", "Expected four equal construction circles")
        # Use the observed center of rotation so the check is independent of the
        # sketch pattern's reference angle convention.
        mid = [sum(circle[i] for circle in repeated) / 4 for i in range(2)]
        points = [circle[:2] for circle in repeated]
        require(all(close(math.dist(point, mid), radius, absolute=2e-6) for point in points)
                and all(sum(close(math.dist(point, other), radius * math.sqrt(2), absolute=2e-6)
                            for other in points) == 2 for point in points),
                "gear.sketch-pattern.positions", f"Pattern circles do not form the expected quadrature: {points}")
        self.doc.call("ClearSelection2", True)
        self.sketch.call("InsertSketch", True)

    def solid(self):
        self.start_sketch()
        require(self.sketch.call("CreateCircleByRadius", 0, 0, 0, RADIUS) is not None,
                "gear.blank.sketch", "Cannot create blank profile")
        # The sketch is active. The boss consumes it in the positive normal direction.
        common = (True, False, False, 0, 0, THICKNESS, THICKNESS, False, False, False, False,
                  0.0, 0.0, False, False, False, False)
        boss = self.fm.call("FeatureExtrusion3", *common, True, False, True, 0, 0.0, False)
        require(boss is not None, "gear.blank.extrude", "Blank extrusion returned no feature")
        self.boss = boss.get("Name")
        require(close(self.volume(), math.pi * RADIUS**2 * THICKNESS, absolute=2e-10),
                "geometry.blank.volume", "Unexpected blank volume")
        require(self.equations.call("Add2", -1, f'"D1@{self.boss}" = "QA_Thickness"', True) >= 0,
                "gear.equations.link", "Cannot link the boss to the global variable")
        self.doc.call("ClearSelection2", True)
        for i, plane in enumerate(self.axis_planes):
            self.select(plane, "PLANE", append=bool(i))
        require(self.doc.call("InsertAxis2", True), "gear.axis", "Cannot create the Z-axis from two planes")
        axes = [name for name, kind, _ in self.feature_list() if kind == "RefAxis"]
        require(bool(axes), "gear.axis", "Missing reference axis")
        self.start_sketch()
        require(self.sketch.call("CreateCircleByRadius", RADIUS, 0, 0, CUT) is not None,
                "gear.cut.sketch", "Cannot create the seed cut profile")
        # From the same plane, reverse the cut into the boss and cut through all depths.
        cut_args = (True, False, True, 1, 0, THICKNESS, THICKNESS, *common[7:])
        cut = self.fm.call("FeatureCut4", *cut_args, False, False, True, False, False, False, 0, 0.0,
                           False, False)
        require(cut is not None, "gear.cut", "The seed cut returned no feature")
        self.cut = cut.get("Name")
        self.doc.call("ClearSelection2", True)
        self.select(axes[-1], "AXIS", mark=1)
        self.select(self.cut, "BODYFEATURE", append=True, mark=4)
        pattern = self.fm.call("FeatureCircularPattern4", TEETH, math.tau, False, "", False, True, False)
        require(pattern is not None, "gear.pattern", "Cannot create the circular cut pattern")
        self.pattern = pattern.get("Name")

    def volume(self):
        prop = self.ext.call("CreateMassProperty2")
        require(prop is not None, "geometry.mass-property", "Cannot query solid mass properties")
        return prop.get("Volume")

    def snapshot(self, thickness):
        bodies = self.doc.call("GetBodies2", 0, False)
        require(bodies and len(bodies) == 1, "geometry.body-count", "Expected one solid body")
        tree = self.feature_list()
        names = {name: (kind, feature) for name, kind, feature in tree}
        require({self.boss, self.cut, self.pattern} <= names.keys(), "gear.feature-tree", "Missing named features")
        pattern = names[self.pattern][1]
        definition = pattern.call("GetDefinition")
        require(definition.get("TotalInstances") == TEETH, "geometry.pattern.count", "Pattern count differs")
        parents = pattern.call("GetParents")
        require(parents and self.cut in [parent.get("Name") for parent in parents],
                "gear.pattern.dependency", "Pattern has lost its seed feature dependency")
        # Inspect actual cut surfaces. A standard pattern definition alone cannot show missing geometry.
        centers = []
        for face in bodies[0].call("GetFaces"):
            surface = face.call("GetSurface")
            if surface.call("IsCylinder"):
                params = surface.get("CylinderParams")
                if close(params[6], CUT):
                    centers.append(params[:2])
        verify_pattern(centers)
        volume = self.volume()
        verify_volume(volume, thickness)
        return {"volume": volume, "centers": sorted(centers), "bodies": len(bodies),
                "feature_types": [names[name][0] for name in (self.boss, self.cut, self.pattern)],
                "instances": definition.get("TotalInstances")}

    def capture(self, name):
        path = self.host / f"{name}.bmp"
        require(self.doc.call("SaveBMP", str(self.guest / path.name), 640, 480),
                "visual.capture", "SOLIDWORKS did not export its graphics viewport")
        return bitmap(path)

    def wait_window(self, hwnd, state):
        until = time.monotonic() + 8
        while time.monotonic() < until:
            current = self.bridge.request("windows", 10, children=True, hidden=True)
            window = next((w for w in current["windows"] if w["hwnd"] == hwnd), None)
            if window and current["frame"] == hwnd and state(window):
                return current
            time.sleep(0.25)
        raise Violation("ui.window-transition", "SOLIDWORKS frame did not reach the requested Win32 state")

    def ui(self):
        before = self.bridge.request("windows", 10, children=True, hidden=True)
        write(self.folder / "windows-before.json", before)
        frame = next((w for w in before["windows"] if w["hwnd"] == before["frame"]), None)
        require(frame and frame["visible"] and frame["enabled"], "ui.frame", "Missing or disabled main frame")
        require(any(c["visible"] and c["enabled"] for c in frame.get("controls", [])),
                "ui.controls", "The visible frame exposes no active child controls")
        # Class #32770 also covers modeless notification palettes. Blocking is detected
        # through the main frame being disabled and the transition failing to complete.
        hwnd = before["frame"]
        self.bridge.request("window_command", 10, hwnd=hwnd, action="minimize")
        minimized = self.wait_window(hwnd, lambda win: win["minimized"])
        write(self.folder / "windows-minimized.json", minimized)
        self.bridge.request("window_command", 10, hwnd=hwnd, action="restore")
        after = self.wait_window(hwnd, lambda win: win["visible"] and win["enabled"] and not win["minimized"])
        write(self.folder / "windows-after.json", after)
        view = self.capture("gear-before-redraw")
        self.doc.call("GraphicsRedraw2")
        redraw = self.capture("gear-after-redraw")
        require(view["sha256"] == redraw["sha256"], "visual.redraw", "The unchanged viewport differs after redraw")
        return redraw

    def save_reopen(self, name):
        host = self.host / name
        guest = str(self.guest / name)
        require(not host.exists(), "gear.save.exists", "Refusing to overwrite an existing CAD document")
        model, errors, warnings = self.ext.call("SaveAs", guest, 0, 1, None, None, None)
        require(model and errors == 0 and host.is_file() and host.stat().st_size > 0,
                "gear.save", f"SaveAs returned errors={errors}, warnings={warnings}")
        digest = sha(host)
        self.app.call("CloseDoc", self.doc.call("GetTitle"))
        require(self.app.call("GetOpenDocumentByName", guest) is None,
                "gear.close", "The saved document is still loaded before reopening")
        self.doc, errors, warnings = self.app.call("OpenDoc6", guest, 1, 1, "", None, None)
        require(self.doc is not None and errors == 0, "gear.reopen",
                f"OpenDoc6 returned errors={errors}, warnings={warnings}")
        require(self.doc.call("GetPathName").casefold() == guest.casefold(),
                "gear.reopen.path", "SOLIDWORKS reopened a different path")
        require(sha(host) == digest, "gear.document.modified", "Reading the saved model changed its bytes")
        self.ext = self.doc.get("Extension")
        self.equations = self.doc.call("GetEquationMgr")
        return digest

    def set_thickness(self, thickness):
        self.equations.bridge.invoke(self.equations.handle, "Equation",
                                     (0, f'"QA_Thickness" = {thickness * 1000:g}mm'), "put")

    def stateful(self):
        # Revisit a boundary value after changing direction and repeat the same setting.
        values = [0.002, 0.020, 0.020, 0.002, 0.008]
        rng = random.Random(20251214)
        values.extend(rng.choice((0.0025, 0.005, 0.012, 0.0195)) for _ in range(8))
        for index, value in enumerate(values):
            def exercise():
                self.set_thickness(value)
                self.equations.call("EvaluateAll")
                require(self.doc.call("ForceRebuild3", False), "gear.stateful.rebuild", "Rebuild failed")
                self.snapshot(value)
            self.step(f"stateful-{index + 1}", exercise)
        return values

    def rebuild(self):
        self.set_thickness(CHANGED_THICKNESS)
        self.equations.call("EvaluateAll")
        elapsed = []
        for _ in range(3):
            start = time.monotonic()
            require(self.doc.call("ForceRebuild3", False), "gear.rebuild", "ForceRebuild3 returned false")
            elapsed.append(time.monotonic() - start)
        return sorted(elapsed)[1]

    def run(self, template, extended=False):
        revision = self.app.call("RevisionNumber")
        self.step("document", lambda: self.new(template))
        self.step("sketch", self.scratch)
        self.step("sketch-pattern", self.sketch_pattern)
        self.step("features", self.solid)
        original = self.step("geometry", lambda: self.snapshot(THICKNESS))
        self.doc.call("ShowNamedView2", "*Isometric", 7)
        self.doc.call("ViewZoomtofit2")
        visual = self.step("ui", self.ui)
        self.step("initial-save-open", lambda: self.save_reopen("gear-original.SLDPRT"))
        self.step("original-reopened", lambda: self.snapshot(THICKNESS))
        elapsed = self.step("parameter-rebuild", self.rebuild)
        changed = self.step("changed-geometry", lambda: self.snapshot(CHANGED_THICKNESS))
        document = self.step("changed-save-open", lambda: self.save_reopen("gear-changed.SLDPRT"))
        reopened = self.step("changed-reopened", lambda: self.snapshot(CHANGED_THICKNESS))
        # Both coordinate sets were checked against the same analytical circle
        # pattern. Compare the remaining persisted properties explicitly.
        require(close(changed["volume"], reopened["volume"], absolute=2e-10)
                and all(changed[key] == reopened[key] for key in ("bodies", "instances", "feature_types")),
                "gear.persistence", "Reopened geometry differs from the saved model")
        states = self.stateful() if extended else []
        # Close only the test part. Nightly mutations were deliberately not persisted.
        self.app.call("CloseDoc", self.doc.call("GetTitle"))
        return {"states": states, "revision": revision, "original": original, "changed": changed, "reopened": reopened,
                "visual": visual, "document_sha256": document, "rebuild_seconds": elapsed}
