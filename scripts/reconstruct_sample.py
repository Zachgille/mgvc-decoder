#!/usr/bin/env python3
"""Reconstruct and validate a short decoded MGVC sample frame by frame.

This is the evidence-building implementation, not the eventual high-throughput
full-film pipe.  It records every arithmetic choice and shift source so an
unverified hypothesis cannot be confused with a confirmed Panasonic decode.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Sequence

from mgvc_core import (
    read_yuv420p8_frame,
    reconstruct_component,
    sha256_file,
    write_yuv420p12_frame,
)


PLANE_NAMES = ("y", "u", "v")


def load_shift_map(path: Path | None, scalar: int | None) -> tuple[dict[int, tuple[int, int, int]], dict]:
    if path is None:
        if scalar is None:
            raise ValueError("provide --shift-map or --shift")
        return {}, {"schema": "scalar-diagnostic", "default": [scalar, scalar, scalar], "status": "diagnostic_only"}

    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("shift map must be a JSON object")
    default_value = data.get("default")
    if isinstance(default_value, int):
        default = (default_value,) * 3
    elif isinstance(default_value, list) and len(default_value) == 3:
        default = tuple(int(v) for v in default_value)
    else:
        default = None
    mapping: dict[int, tuple[int, int, int]] = {}
    for item in data.get("frames", []):
        if not isinstance(item, dict) or "frame" not in item:
            raise ValueError("each shift-map frame entry needs a frame index")
        frame = int(item["frame"])
        if "shift" in item:
            values = (int(item["shift"]),) * 3
        else:
            values = tuple(int(item[name]) for name in PLANE_NAMES)
        mapping[frame] = values
    meta = {
        "path": str(path.resolve()),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "schema": data.get("schema", "unspecified"),
        "metadata_status": data.get("metadata_status", "unverified"),
        "provenance": data.get("provenance"),
        "default": list(default) if default else None,
    }
    return mapping, meta


def resolve_shifts(frame: int, mapping: dict[int, tuple[int, int, int]], meta: dict, scalar: int | None) -> tuple[int, int, int]:
    if frame in mapping:
        return mapping[frame]
    default = meta.get("default")
    if default is not None:
        return tuple(int(v) for v in default)
    if scalar is not None:
        return (scalar,) * 3
    raise ValueError(f"shift map has no value for frame {frame} and no default")


def sha256_values_u16(values: Sequence[int]) -> str:
    digest = hashlib.sha256()
    block = bytearray()
    for value in values:
        block.extend(struct.pack("<H", value))
        if len(block) >= 1 << 20:
            digest.update(block)
            block.clear()
    digest.update(block)
    return digest.hexdigest()


def difference_stats(base8: Sequence[int], reconstructed: Sequence[int]) -> dict:
    count = len(base8)
    if count != len(reconstructed):
        raise ValueError("difference plane length mismatch")
    if not count:
        return {"count": 0}
    min_diff = 1 << 30
    max_diff = -(1 << 30)
    total = total_abs = total_sq = nonzero = low_nibble_nonzero = 0
    low_nibbles = set()
    for base, recon in zip(base8, reconstructed):
        diff = recon - (base << 4)
        min_diff = min(min_diff, diff)
        max_diff = max(max_diff, diff)
        total += diff
        total_abs += abs(diff)
        total_sq += diff * diff
        nonzero += diff != 0
        low = recon & 0xF
        low_nibbles.add(low)
        low_nibble_nonzero += low != 0
    return {
        "count": count,
        "min": min_diff,
        "max": max_diff,
        "mean": total / count,
        "mean_abs": total_abs / count,
        "rms": math.sqrt(total_sq / count),
        "nonzero": nonzero,
        "nonzero_fraction": nonzero / count,
        "low_nibble_values": sorted(low_nibbles),
        "low_nibble_nonzero_fraction": low_nibble_nonzero / count,
    }


def gradient_stats(values: Sequence[int], width: int, height: int) -> dict:
    pairs = zero = sub_step = 0
    total_abs = 0
    deltas = set()
    longest_plateau = 1 if values else 0
    for row in range(height):
        start = row * width
        run = 1
        for x in range(1, width):
            delta = values[start + x] - values[start + x - 1]
            pairs += 1
            zero += delta == 0
            sub_step += delta % 16 != 0
            total_abs += abs(delta)
            if len(deltas) < 65536:
                deltas.add(delta)
            if delta == 0:
                run += 1
                longest_plateau = max(longest_plateau, run)
            else:
                run = 1
    return {
        "horizontal_pairs": pairs,
        "zero_delta_fraction": zero / pairs if pairs else 0.0,
        "mean_abs_delta": total_abs / pairs if pairs else 0.0,
        "unique_signed_deltas_capped": len(deltas),
        "non_base_step_delta_fraction": sub_step / pairs if pairs else 0.0,
        "longest_horizontal_plateau": longest_plateau,
    }


def write_pgm8(path: Path, width: int, height: int, values: Sequence[int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = bytes(max(0, min(255, int(v))) for v in values)
    path.write_bytes(f"P5\n{width} {height}\n255\n".encode("ascii") + payload)


def frame_visuals(directory: Path, frame: int, width: int, height: int, base_y: Sequence[int], recon_y: Sequence[int], gain: float) -> list[str]:
    base_path = directory / f"frame-{frame:06d}-base.pgm"
    recon_path = directory / f"frame-{frame:06d}-mgvc.pgm"
    diff_path = directory / f"frame-{frame:06d}-difference-x{gain:g}.pgm"
    write_pgm8(base_path, width, height, base_y)
    write_pgm8(recon_path, width, height, [(v + 8) >> 4 for v in recon_y])
    write_pgm8(diff_path, width, height, [128 + (v - (b << 4)) * gain for b, v in zip(base_y, recon_y)])
    return [str(p.resolve()) for p in (base_path, recon_path, diff_path)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--enhancement", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--report", required=True)
    parser.add_argument("--width", required=True, type=int)
    parser.add_argument("--height", required=True, type=int)
    parser.add_argument("--frames", type=int, default=0, help="0 means until EOF")
    parser.add_argument("--shift-map")
    parser.add_argument("--shift", type=int)
    parser.add_argument("--mode", choices=("target", "count", "raw_low"), default="target")
    parser.add_argument("--signed-mode", choices=("centered", "raw"), default="centered")
    parser.add_argument("--offset", type=int, default=127)
    parser.add_argument("--visual-dir")
    parser.add_argument("--visual-frames", default="0")
    parser.add_argument("--difference-gain", type=float, default=8.0)
    args = parser.parse_args()

    base_path = Path(args.base).resolve()
    enhancement_path = Path(args.enhancement).resolve()
    output_path = Path(args.output).resolve()
    report_path = Path(args.report).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    mapping, shift_meta = load_shift_map(Path(args.shift_map).resolve() if args.shift_map else None, args.shift)
    visual_frames = {int(v) for v in args.visual_frames.split(",") if v.strip()}
    visual_dir = Path(args.visual_dir).resolve() if args.visual_dir else None

    frame_reports = []
    visual_paths: list[str] = []
    output_digest = hashlib.sha256()
    frames = 0
    with base_path.open("rb") as base_fh, enhancement_path.open("rb") as enhancement_fh, output_path.open("wb") as out_fh:
        while args.frames == 0 or frames < args.frames:
            base_frame = read_yuv420p8_frame(base_fh, args.width, args.height)
            enhancement_frame = read_yuv420p8_frame(enhancement_fh, args.width, args.height)
            if base_frame is None or enhancement_frame is None:
                if base_frame is None and enhancement_frame is None:
                    break
                raise EOFError("base and enhancement decoded frame counts differ")
            shifts = resolve_shifts(frames, mapping, shift_meta, args.shift)
            reconstructed = []
            plane_reports = []
            for name, base_plane, enhancement_plane, shift in zip(PLANE_NAMES, base_frame, enhancement_frame, shifts):
                plane, arithmetic = reconstruct_component(
                    base_plane,
                    enhancement_plane,
                    shift,
                    nbits=12,
                    mode=args.mode,
                    signed_mode=args.signed_mode,
                    offset=args.offset,
                )
                reconstructed.append(plane)
                plane_reports.append({
                    "plane": name,
                    "shift": shift,
                    "arithmetic": arithmetic,
                    "difference_from_base_promoted": difference_stats(base_plane, plane),
                    "sha256_u16le": sha256_values_u16(plane),
                })
            # Add luma-only banding/gradient evidence; chroma has half dimensions.
            plane_reports[0]["base_gradient"] = gradient_stats([v << 4 for v in base_frame[0]], args.width, args.height)
            plane_reports[0]["reconstructed_gradient"] = gradient_stats(reconstructed[0], args.width, args.height)

            packed = bytearray()
            for plane in reconstructed:
                for value in plane:
                    packed.extend(struct.pack("<H", value))
            out_fh.write(packed)
            output_digest.update(packed)
            frame_reports.append({"frame": frames, "shifts": list(shifts), "planes": plane_reports})
            if visual_dir and frames in visual_frames:
                visual_paths.extend(frame_visuals(visual_dir, frames, args.width, args.height, base_frame[0], reconstructed[0], args.difference_gain))
            frames += 1

        # Any trailing full bytes prove mismatched dimensions/frame counts.
        if args.frames == 0:
            if base_fh.read(1) or enhancement_fh.read(1):
                raise EOFError("trailing partial frame or stream length mismatch")

    report = {
        "schema": "mgvc-sample-validation-v1",
        "metadata_status": shift_meta.get("metadata_status", shift_meta.get("status", "unverified")),
        "claim": "confirmed MGVC reconstruction" if shift_meta.get("metadata_status") == "verified" else "diagnostic reconstruction hypothesis",
        "inputs": {
            "base": str(base_path),
            "enhancement": str(enhancement_path),
            "base_sha256": sha256_file(base_path),
            "enhancement_sha256": sha256_file(enhancement_path),
        },
        "output": {"path": str(output_path), "sha256": output_digest.hexdigest(), "pixel_format": "yuv420p12le"},
        "width": args.width,
        "height": args.height,
        "frames": frames,
        "arithmetic": {"mode": args.mode, "signed_mode": args.signed_mode, "offset": args.offset, "nbits": 12},
        "shift_source": shift_meta,
        "visual_artifacts": visual_paths,
        "frame_reports": frame_reports,
    }
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "frame_reports"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
