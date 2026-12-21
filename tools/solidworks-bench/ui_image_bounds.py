#!/usr/bin/env python3
"""Find candidate control bounds in a one-shot laboratory screenshot."""

import argparse
import json
from pathlib import Path

import cv2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    image = cv2.imread(str(args.image), cv2.IMREAD_GRAYSCALE)
    if image is None or image.size > 100_000_000:
        parser.error("expected a readable bounded image")
    height, width = image.shape
    edges = cv2.Canny(image, 55, 150)
    groups = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 3)))
    contours, _ = cv2.findContours(groups, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    boxes = set()
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if 10 <= w <= width and 10 <= h <= height and 100 <= w * h <= width * height * 0.55:
            boxes.add((x, y, w, h))
    data = {"kind": "opencv-bound-candidates", "image_size": [width, height],
            "rectangles_px": sorted(boxes, key=lambda rect: (rect[1], rect[0], *rect[2:]))}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    print(f"{len(boxes)} candidate rectangles")


if __name__ == "__main__":
    main()
