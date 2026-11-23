#!/usr/bin/env python3
"""Small, dependency-free MGVC parsing, arithmetic, and raw-frame helpers.

The decoder deliberately keeps the arithmetic modes explicit. Panasonic's
patent describes the logical operation, but the vendor SEI payload convention
and offset mode must be verified against the actual enhancement stream before
claiming a bit-exact reconstruction.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator, Sequence


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            b = fh.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _xml_text(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1", errors="replace")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_edl(path: Path) -> dict:
    """Parse a vendor EDL.bin conservatively.

    EDL.bin variants seen in decrypted MGVC releases are XML-like, but the
    exact element names vary. The parser retains all attributes/text snippets
    that look like paths, extents, offsets, or sizes so a new variant is never
    silently discarded. The raw file remains the authoritative artifact.
    """
    raw = path.read_bytes()
    text = _xml_text(raw)
    record: dict = {
        "path": str(path),
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "encoding_text_length": len(text),
        "xml_parsed": False,
        "entries": [],
        "paths": [],
        "enhancement_streams": [],
        "virtual_streams": [],
        "warnings": [],
    }
    try:
        root = ET.fromstring(text)
        record["xml_parsed"] = True
        for elem in root.iter():
            attrs = {str(k): str(v) for k, v in elem.attrib.items()}
            body = "".join(elem.itertext()).strip()
            combined = " ".join([_local_name(str(elem.tag)), body, *attrs.values()])
            paths = sorted(set(re.findall(r"(?i)(?:/|\\)?KDM[^\s<>\"']+", combined)))
            paths += sorted(set(re.findall(r"(?i)[A-Za-z0-9_./\\-]+\.(?:bin|ext|extif|m2ts)", combined)))
            paths = sorted(set(paths))
            size_values = []
            for k, v in attrs.items():
                if re.search(r"size|length|bytes|count", k, re.I):
                    try:
                        size_values.append(int(v, 0))
                    except ValueError:
                        pass
            if body and body.isdigit():
                size_values.append(int(body))
            if attrs or body or paths:
                entry = {"tag": _local_name(str(elem.tag)), "attributes": attrs, "text": body}
                if paths:
                    entry["paths"] = paths
                if size_values:
                    entry["numeric_values"] = size_values
                record["entries"].append(entry)
                record["paths"].extend(paths)
    except ET.ParseError as exc:
        record["warnings"].append(f"XML parse failed: {exc}")

    # Keep a deterministic de-duplicated path list even when the XML parser
    # could not build a tree.
    record["paths"] = sorted(set(record["paths"]))
    if not record["paths"]:
        record["paths"] = sorted(set(re.findall(r"(?i)(?:/|\\)?KDM[^\s<>\"']+", text)))

    for p in record["paths"]:
        norm = p.replace("\\", "/")
        if ".extif" in norm.lower():
            record["virtual_streams"].append(norm)
        elif (".m2ts.ext" in norm.lower() or "_m2ts.ext" in norm.lower() or ".mvc" in norm.lower()):
            record["enhancement_streams"].append(norm)
    record["enhancement_streams"] = sorted(set(record["enhancement_streams"]))
    record["virtual_streams"] = sorted(set(record["virtual_streams"]))
    return record


def signed_value(value: int, *, offset: int = 127, mode: str = "centered") -> int:
    """Decode an 8-bit enhancement sample to a signed correction."""
    if not 0 <= value <= 255:
        raise ValueError(f"enhancement sample out of 8-bit range: {value}")
    if mode in ("raw", "unsigned"):
        return value
    if mode in ("centered", "offset"):
        return value - offset
    raise ValueError(f"unknown enhancement decode mode: {mode}")


def arithmetic_shift(value: int, amount: int) -> int:
    if amount >= 0:
        return value << amount
    return value >> (-amount)


def reconstruct_component(
    base: Sequence[int],
    enhancement: Sequence[int],
    shifts: Sequence[int] | int,
    *,
    nbits: int = 12,
    mode: str = "target",
    signed_mode: str = "centered",
    offset: int = 127,
    clamp: bool = True,
) -> tuple[list[int], dict]:
    """Reconstruct one plane from matching 8-bit samples.

    Modes:
      * ``target``: fixed base alignment (N-8) and enhancement left alignment
        ``max(b-8, 0)``. This is the fixed-N formulation in patent paragraphs
        0188-0192; for b<=8 the second shift circuit is explicitly bypassed.
      * ``count``: base alignment by the frame shift ``b`` and unshifted
        enhancement. This is the lower-bit-error formulation.
      * ``raw_low``: fixed base alignment plus an unsigned, unshifted
        enhancement. Useful for the patent's direct-positive-difference
        worked example and as a diagnostic hypothesis.
    """
    if len(base) != len(enhancement):
        raise ValueError(f"plane length mismatch: {len(base)} != {len(enhancement)}")
    if isinstance(shifts, int):
        shift_values = [shifts] * len(base)
    else:
        shift_values = list(shifts)
        if len(shift_values) != len(base):
            raise ValueError("per-sample shift list must match plane length")
    limit = (1 << nbits) - 1
    out: list[int] = []
    clipped_low = clipped_high = 0
    for b8, e8, shift in zip(base, enhancement, shift_values):
        if not 0 <= b8 <= 255 or not 0 <= e8 <= 255:
            raise ValueError("base/enhancement samples must be 8-bit")
        if mode == "target":
            base_ext = b8 << (nbits - 8)
            corr = signed_value(e8, offset=offset, mode=signed_mode)
            value = base_ext + (corr << max(int(shift) - 8, 0))
        elif mode == "count":
            base_ext = b8 << int(shift)
            corr = signed_value(e8, offset=offset, mode=signed_mode)
            value = base_ext + corr
        elif mode == "raw_low":
            base_ext = b8 << (nbits - 8)
            value = base_ext + e8
        else:
            raise ValueError(f"unknown reconstruction mode: {mode}")
        if value < 0:
            clipped_low += 1
            if clamp:
                value = 0
        elif value > limit:
            clipped_high += 1
            if clamp:
                value = limit
        out.append(value)
    return out, {
        "mode": mode,
        "signed_mode": signed_mode,
        "offset": offset,
        "nbits": nbits,
        "count": len(out),
        "clipped_low": clipped_low,
        "clipped_high": clipped_high,
        "min": min(out) if out else None,
        "max": max(out) if out else None,
    }


def _plane_sizes(width: int, height: int) -> tuple[int, int, int]:
    if width <= 0 or height <= 0 or width % 2 or height % 2:
        raise ValueError("4:2:0 dimensions must be positive and even")
    return width * height, (width // 2) * (height // 2), (width // 2) * (height // 2)


def read_yuv420p8_frame(fh: BinaryIO, width: int, height: int) -> tuple[list[int], list[int], list[int]] | None:
    sizes = _plane_sizes(width, height)
    chunks = []
    for size in sizes:
        b = fh.read(size)
        if not b:
            return None
        if len(b) != size:
            raise EOFError("truncated 8-bit 4:2:0 frame")
        chunks.append(list(b))
    return chunks[0], chunks[1], chunks[2]


def write_yuv420p12_frame(fh: BinaryIO, planes: Sequence[Sequence[int]]) -> None:
    for plane in planes:
        for value in plane:
            if not 0 <= value <= 4095:
                raise ValueError(f"12-bit sample out of range: {value}")
        fh.write(struct.pack("<" + "H" * len(plane), *plane))


def read_yuv420p12_frame(fh: BinaryIO, width: int, height: int) -> tuple[list[int], list[int], list[int]] | None:
    sizes = _plane_sizes(width, height)
    planes: list[list[int]] = []
    for count in sizes:
        b = fh.read(count * 2)
        if not b:
            return None
        if len(b) != count * 2:
            raise EOFError("truncated 12-bit 4:2:0 frame")
        planes.append(list(struct.unpack("<" + "H" * count, b)))
    return planes[0], planes[1], planes[2]


def plane_stats(plane: Sequence[int], *, nbits: int) -> dict:
    if not plane:
        return {"count": 0}
    maxv = (1 << nbits) - 1
    hist = [0] * min(1 << nbits, 4096)
    for value in plane:
        if 0 <= value < len(hist):
            hist[value] += 1
    nonzero = [i for i, c in enumerate(hist) if c]
    unique = len(nonzero)
    bit_counts = [0] * nbits
    for value in plane:
        for bit in range(nbits):
            bit_counts[bit] += (value >> bit) & 1
    return {
        "count": len(plane),
        "min": min(plane),
        "max": max(plane),
        "mean": sum(plane) / len(plane),
        "unique": unique,
        "nonzero_lowest": nonzero[0] if nonzero else None,
        "nonzero_highest": nonzero[-1] if nonzero else None,
        "bit_occupancy": [round(c / len(plane), 6) for c in bit_counts],
        "out_of_range": sum(1 for v in plane if v < 0 or v > maxv),
    }


def selftest() -> dict:
    # Patent US9392246B2, worked positive-difference example:
    # O=100111011100, decoded base=10010010, B<<4=100100100000,
    # difference=10111100 (188). The raw-low/count+offset-0 forms restore O.
    original = int("100111011100", 2)
    base = int("10010010", 2)
    diff = int("10111100", 2)
    raw, raw_meta = reconstruct_component([base], [diff], 4, mode="raw_low", signed_mode="raw")
    counted, count_meta = reconstruct_component([base], [diff], 4, mode="count", signed_mode="raw", offset=0)
    if raw[0] != original or counted[0] != original:
        raise AssertionError((original, raw, counted))
    # Centered signed correction vector: B<<4 + (E-127), intentionally no
    # clipping. This checks the signed path and negative correction handling.
    centered, centered_meta = reconstruct_component([128, 128, 128], [127, 126, 128], 4, mode="target", signed_mode="centered")
    if centered != [2048, 2047, 2049]:
        raise AssertionError(centered)
    return {"ok": True, "patent_positive_example": {"original": original, "raw": raw_meta, "count": count_meta}, "centered_vector": centered_meta}


def _cmd_selftest(_: argparse.Namespace) -> int:
    print(json.dumps(selftest(), indent=2, sort_keys=True))
    return 0


def _cmd_parse_edl(args: argparse.Namespace) -> int:
    print(json.dumps(parse_edl(Path(args.path)), indent=2, sort_keys=True))
    return 0


def _cmd_reconstruct_raw(args: argparse.Namespace) -> int:
    shifts = [int(x) for x in args.shifts.split(",") if x.strip()] if "," in args.shifts else int(args.shifts)
    frames = 0
    frame_reports = []
    with Path(args.base).open("rb") as base_fh, Path(args.enhancement).open("rb") as enh_fh, Path(args.output).open("wb") as out_fh:
        while args.frames == 0 or frames < args.frames:
            bframe = read_yuv420p8_frame(base_fh, args.width, args.height)
            eframe = read_yuv420p8_frame(enh_fh, args.width, args.height)
            if bframe is None or eframe is None:
                if bframe is None and eframe is None:
                    break
                raise EOFError("base/enhancement frame count mismatch")
            planes = []
            metas = []
            for bp, ep in zip(bframe, eframe):
                rp, meta = reconstruct_component(bp, ep, shifts, nbits=12, mode=args.mode, signed_mode=args.signed_mode, offset=args.offset)
                planes.append(rp)
                metas.append(meta)
            write_yuv420p12_frame(out_fh, planes)
            frame_reports.append({"frame": frames, "planes": metas})
            frames += 1
    report = {"frames": frames, "width": args.width, "height": args.height, "mode": args.mode, "signed_mode": args.signed_mode, "offset": args.offset, "frame_reports": frame_reports}
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "frame_reports"}, indent=2, sort_keys=True))
    return 0


def _cmd_validate_raw(args: argparse.Namespace) -> int:
    frames = 0
    planes_acc: list[list[int]] | None = None
    with Path(args.path).open("rb") as fh:
        while args.frames == 0 or frames < args.frames:
            frame = read_yuv420p12_frame(fh, args.width, args.height)
            if frame is None:
                break
            if planes_acc is None:
                planes_acc = [[], [], []]
            for i, p in enumerate(frame):
                planes_acc[i].extend(p)
            frames += 1
    report = {"path": str(Path(args.path)), "frames": frames, "width": args.width, "height": args.height, "planes": [plane_stats(p, nbits=12) for p in (planes_acc or [[], [], []])]}
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("selftest")
    p.set_defaults(func=_cmd_selftest)
    p = sub.add_parser("parse-edl")
    p.add_argument("path")
    p.set_defaults(func=_cmd_parse_edl)
    p = sub.add_parser("reconstruct-raw")
    p.add_argument("--base", required=True)
    p.add_argument("--enhancement", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--width", type=int, required=True)
    p.add_argument("--height", type=int, required=True)
    p.add_argument("--frames", type=int, default=0)
    p.add_argument("--shifts", default="4")
    p.add_argument("--mode", choices=("target", "count", "raw_low"), default="target")
    p.add_argument("--signed-mode", choices=("centered", "raw"), default="centered")
    p.add_argument("--offset", type=int, default=127)
    p.add_argument("--report")
    p.set_defaults(func=_cmd_reconstruct_raw)
    p = sub.add_parser("validate-raw")
    p.add_argument("path")
    p.add_argument("--width", type=int, required=True)
    p.add_argument("--height", type=int, required=True)
    p.add_argument("--frames", type=int, default=0)
    p.add_argument("--report")
    p.set_defaults(func=_cmd_validate_raw)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
