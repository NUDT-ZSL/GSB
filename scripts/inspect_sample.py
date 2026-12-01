#!/usr/bin/env python3
"""Render a fixed-seed sample and write visual inspection sheets.

Usage: python scripts/inspect_sample.py [--small] [--out artifacts/inspect]
"""
from __future__ import annotations

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from uvkernel.config import default_params
from uvkernel.generator import generate_sequence
from uvkernel.pngio import write_png
from uvkernel.visualize import (blend_labels, colorize_labels, contact_sheet,
                                flow_to_rgb, overlay_skeleton)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--small", action="store_true")
    parser.add_argument("--out", default=os.path.join("artifacts", "inspect"))
    parser.add_argument("--frames", type=int, default=12)
    args = parser.parse_args()

    params = default_params()
    if args.small:
        params.update({"width": 160, "height": 120, "num_frames": 24})
        params["camera"] = {"fx": 200.0, "fy": 200.0, "cx": 80.0, "cy": 60.0}
    os.makedirs(args.out, exist_ok=True)
    data = generate_sequence(params)
    n = data.frames.shape[0]
    pick = np.linspace(0, n - 1, min(args.frames, n)).astype(int)

    frame_tiles, label_tiles, overlay_tiles, flow_tiles = [], [], [], []
    for t in pick:
        frame_tiles.append(data.frames[t])
        label_tiles.append(colorize_labels(data.labels_true[t]))
        overlay_tiles.append(overlay_skeleton(
            data.frames[t], data.joints_true[t], data.joint_names))
        if t < n - 1:
            flow_tiles.append(flow_to_rgb(data.flow_true[t]))
        else:
            flow_tiles.append(flow_to_rgb(data.flow_true[t - 1]))

    cols = 4
    write_png(os.path.join(args.out, "frames_sheet.png"),
              contact_sheet(frame_tiles, cols=cols))
    write_png(os.path.join(args.out, "labels_truth_sheet.png"),
              contact_sheet(label_tiles, cols=cols))
    write_png(os.path.join(args.out, "skeleton_sheet.png"),
              contact_sheet(overlay_tiles, cols=cols))
    write_png(os.path.join(args.out, "flow_truth_sheet.png"),
              contact_sheet(flow_tiles, cols=cols))
    write_png(os.path.join(args.out, "labels_blend_sheet.png"),
              contact_sheet([blend_labels(data.frames[t], data.labels_true[t])
                             for t in pick], cols=cols))
    print("wrote inspection sheets to", os.path.abspath(args.out))
    print("picked frames:", pick.tolist())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
