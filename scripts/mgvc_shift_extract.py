#!/usr/bin/env python3
"""Extract Panasonic MGVC GOP shift sequences from an MVC Annex-B stream.

Observed VWBS-1531 format:
  outer SEI payload_type 37 (MVC scalable nesting), byte-aligned wrapper 0x40
  nested SEI payload_type 5 (user_data_unregistered)
  UUID 7e55bfa0e9614d0a9552d669ba0da721
  signature "12MD", flags 0x80, count, reserved 0x00, then count bytes

Each shift byte has bit 7 set and carries the patent shift amount in bits 0..6.
The sequences are concatenated in GOP order; values inside each sequence are in
presentation order, as specified by US9392246B2 paragraph 0260.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from h264_sei_scan import iter_annexb, parse_sei_payloads
from mgvc_core import sha256_file


MGVC_UUID = bytes.fromhex("7e55bfa0e9614d0a9552d669ba0da721")
MGVC_SIGNATURE = b"12MD"


def parse_mgvc_outer(payload: bytes) -> dict | None:
    # For all observed random-access messages, 0x40 is the one-byte
    # mvc_scalable_nesting header for all_view_components_in_au_flag=1.
    if len(payload) < 26 or payload[0] != 0x40:
        return None
    if payload[1] != 5:  # nested user_data_unregistered
        return None
    nested_size = payload[2]
    if nested_size != len(payload) - 3:
        return None
    user = payload[3:]
    if user[:16] != MGVC_UUID or user[16:20] != MGVC_SIGNATURE:
        return None
    flags, count, reserved = user[20], user[21], user[22]
    raw_shifts = user[23:]
    if count != len(raw_shifts):
        raise ValueError(f"12MD count {count} does not match {len(raw_shifts)} shift bytes")
    if reserved != 0:
        raise ValueError(f"unexpected 12MD reserved byte 0x{reserved:02x}")
    if any((value & 0x80) == 0 for value in raw_shifts):
        raise ValueError("observed MGVC shift byte without required high marker bit")
    shifts = [value & 0x7F for value in raw_shifts]
    if any(value > 12 for value in shifts):
        raise ValueError(f"shift value outside 12-bit target range: {shifts}")
    return {
        "flags": flags,
        "count": count,
        "reserved": reserved,
        "raw_shift_bytes_hex": raw_shifts.hex(),
        "shifts": shifts,
    }


def extract(path: Path, frame_limit: int = 0) -> dict:
    sequences = []
    flat: list[int] = []
    nal_index = 0
    with path.open("rb") as fh:
        for offset, nal in iter_annexb(fh):
            nal_index += 1
            if not nal or (nal[0] & 0x1F) != 6:
                continue
            for sei_type, payload, warning in parse_sei_payloads(nal):
                if warning or sei_type != 37:
                    continue
                parsed = parse_mgvc_outer(payload)
                if parsed is None:
                    continue
                parsed["sequence_index"] = len(sequences)
                parsed["nal_index"] = nal_index
                parsed["byte_offset"] = offset
                parsed["first_presentation_frame"] = len(flat)
                sequences.append(parsed)
                flat.extend(parsed["shifts"])
    if not sequences:
        raise ValueError("no Panasonic 12MD shift sequence found")
    all_count = len(flat)
    if frame_limit:
        if all_count < frame_limit:
            raise ValueError(f"only {all_count} shifts for requested {frame_limit} frames")
        used = flat[:frame_limit]
    else:
        used = flat
    return {
        "schema": "panasonic-mgvc-shifts-v1",
        "source": str(path.resolve()),
        "source_size": path.stat().st_size,
        "source_sha256": sha256_file(path),
        "outer_sei_payload_type": 37,
        "nested_sei_payload_type": 5,
        "uuid": MGVC_UUID.hex(),
        "signature": MGVC_SIGNATURE.decode("ascii"),
        "raw_shift_encoding": "bit7 marker; bits0..6 patent shift b",
        "presentation_order": "concatenated GOP sequences; values within each sequence are presentation order",
        "metadata_status": "observed_candidate",
        "sequence_count": len(sequences),
        "available_shift_count": all_count,
        "used_frame_count": len(used),
        "unused_trailing_shift_count": all_count - len(used),
        "unique_shifts": sorted(set(used)),
        "sequences": sequences,
        "frames": [{"frame": i, "shift": value} for i, value in enumerate(used)],
    }


def write_tsv(path: Path, report: dict, status: str) -> None:
    lines = [
        "# mgvc-shift-map-v1",
        f"# metadata_status={status}",
        f"# source_sha256={report['source_sha256']}",
        f"# uuid={report['uuid']}",
        "# formula=(B<<4)+((E-127)<<max(b-8,0))",
    ]
    if report.get("verification_note"):
        lines.append(f"# verification_note={report['verification_note'].replace(chr(10), ' ')}")
    lines.extend(f"{item['frame']} {item['shift']}" for item in report["frames"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input")
    ap.add_argument("--json", required=True)
    ap.add_argument("--tsv", required=True)
    ap.add_argument("--frames", type=int, default=0, help="truncate to the decoded sample frame count")
    ap.add_argument("--status", choices=("observed_candidate", "verified"), default="observed_candidate")
    ap.add_argument("--verification-note", default="")
    args = ap.parse_args()
    if args.status == "verified" and not args.verification_note.strip():
        ap.error("--status verified requires --verification-note")
    report = extract(Path(args.input), args.frames)
    report["metadata_status"] = args.status
    report["verification_note"] = args.verification_note.strip() or None
    json_path = Path(args.json).resolve()
    tsv_path = Path(args.tsv).resolve()
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    write_tsv(tsv_path, report, args.status)
    print(json.dumps({
        "sequences": report["sequence_count"],
        "available_shifts": report["available_shift_count"],
        "used_frames": report["used_frame_count"],
        "unused_trailing": report["unused_trailing_shift_count"],
        "unique_shifts": report["unique_shifts"],
        "status": args.status,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
