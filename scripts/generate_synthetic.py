#!/usr/bin/env python3
"""Generate a tiny deterministic MGVC arithmetic fixture for CI/smoke tests."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from mgvc_core import reconstruct_component, write_yuv420p12_frame


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default="samples/synthetic")
    ap.add_argument("--width", type=int, default=8)
    ap.add_argument("--height", type=int, default=4)
    args = ap.parse_args()
    if args.width % 2 or args.height % 2:
        raise SystemExit("width and height must be even")
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    y_count = args.width * args.height
    c_count = (args.width // 2) * (args.height // 2)
    # A deterministic low-bit gradient with a small centered correction.
    base = [(i * 17 + 19) % 256 for i in range(y_count)] + [(i * 29 + 41) % 256 for i in range(c_count * 2)]
    enhancement = [((i * 11 + 127) % 256) for i in range(len(base))]
    shifts = 4
    planes = []
    offset = 127
    cursor = 0
    metas = []
    for count in (y_count, c_count, c_count):
        rp, meta = reconstruct_component(base[cursor : cursor + count], enhancement[cursor : cursor + count], shifts, mode="target", signed_mode="centered", offset=offset)
        planes.append(rp)
        metas.append(meta)
        cursor += count
    (out / "base.yuv").write_bytes(bytes(base))
    (out / "enhancement.yuv").write_bytes(bytes(enhancement))
    with (out / "reconstructed.yuv12le").open("wb") as fh:
        write_yuv420p12_frame(fh, planes)
    report = {"width": args.width, "height": args.height, "frames": 1, "mode": "target", "signed_mode": "centered", "offset": offset, "planes": metas}
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
