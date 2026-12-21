"""Analytical invariants for the QA gear fixture. All dimensions use SI."""
import math
import random

from .engine import close, require

TEETH = 25
RADIUS = 0.06
CUT = 0.004
THICKNESS = 0.008
CHANGED_THICKNESS = 0.01
# Angle of the single cut; all other cuts are made by SOLIDWORKS.
SEED_ANGLE = 0.0


def centers(count=TEETH, radius=RADIUS, angle=SEED_ANGLE):
    return [(radius * math.cos(angle + math.tau*i/count),
             radius * math.sin(angle + math.tau*i/count)) for i in range(count)]


def area():
    # Intersection of the blank circle and one cut circle at distance RADIUS.
    major = 4 * math.asin(CUT / (2 * RADIUS))
    minor = 2 * math.acos(CUT / (2 * RADIUS))
    overlap = ((RADIUS**2 * (major - math.sin(major)))
               + (CUT**2 * (minor - math.sin(minor)))) / 2
    return math.pi * RADIUS**2 - TEETH * overlap


def verify_pattern(actual):
    require(len(actual) == TEETH, "geometry.pattern.count", f"Expected {TEETH} centers, got {len(actual)}")
    remaining = list(actual)
    for expected in centers():
        matches = [i for i, point in enumerate(remaining)
                   if len(point) == 2 and all(close(a, b, absolute=2e-6) for a, b in zip(point, expected))]
        require(len(matches) == 1, "geometry.pattern.coordinates", f"Missing or duplicate cut near {expected}")
        remaining.pop(matches[0])


def verify_volume(actual, thickness):
    require(close(actual, area() * thickness, absolute=2e-10, relative=2e-5), "geometry.volume",
            f"Volume {actual!r} m³, expected {area()*thickness:.12g} m³ at thickness {thickness:g} m")


def property_checks(_folder):
    rng = random.Random(20251214)
    for _ in range(128):
        count, radius, angle = rng.randint(2, 160), rng.uniform(0.001, 1), rng.uniform(-math.pi, math.pi)
        points = centers(count, radius, angle)
        chord = 2 * radius * math.sin(math.pi / count)
        require(all(close(math.hypot(*p), radius) for p in points), "oracle.radius", "Unequal radial distances")
        require(all(close(math.dist(points[i - 1], p), chord) for i, p in enumerate(points)),
                "oracle.angular_spacing", "Unequal angular steps")
        require(all(close(sum(axis), 0) for axis in zip(*points)), "oracle.centroid", "Noncentral pattern")
    # Independent quadrature for the circle-overlap expression. In the shared X
    # interval the shorter vertical chord bounds the intersection.
    width = CUT / 20_000
    overlap = 0.0
    for index in range(20_000):
        x = RADIUS - CUT + (index + 0.5) * width
        overlap += 2 * min(math.sqrt(RADIUS**2 - x**2), math.sqrt(CUT**2 - (x - RADIUS)**2)) * width
    require(close(area(), math.pi * RADIUS**2 - TEETH * overlap, absolute=5e-10),
            "oracle.overlap", "Analytical blank-minus-cut area disagrees with numerical integration")
    # Positive and negative controls for the same oracle used by SOLIDWORKS.
    verify_pattern(centers())
    verify_volume(area() * THICKNESS, THICKNESS)
    for run, signature in (
        (lambda: verify_pattern(centers()[:-1]), "geometry.pattern.count"),
        (lambda: verify_pattern([centers()[0]] * TEETH), "geometry.pattern.coordinates"),
        (lambda: verify_volume(area() * THICKNESS * 1.02, THICKNESS), "geometry.volume"),
    ):
        from .engine import Violation
        try:
            run()
        except Violation as error:
            require(error.check == signature, "oracle.mutation", str(error))
        else:
            require(False, "oracle.mutation", f"Missed {signature}")
    return {"seed": 20251214, "cases": 128, "mutations": 3}
