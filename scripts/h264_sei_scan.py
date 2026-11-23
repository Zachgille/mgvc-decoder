#!/usr/bin/env python3
"""Stream-scan an Annex-B H.264/MVC elementary stream and inventory SEI.

The scanner is intentionally syntax-conservative.  It exposes every SEI payload
without assuming that Panasonic used a standard payload type or byte layout.
That makes the first real MGVC sample useful evidence instead of baking a patent
interpretation into the parser prematurely.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import BinaryIO, Iterator


NAL_NAMES = {
    1: "non_idr_slice",
    5: "idr_slice",
    6: "sei",
    7: "sps",
    8: "pps",
    9: "access_unit_delimiter",
    14: "prefix",
    15: "subset_sps",
    20: "coded_slice_extension",
}

SEI_NAMES = {
    0: "buffering_period",
    1: "pic_timing",
    4: "user_data_registered_itu_t_t35",
    5: "user_data_unregistered",
    6: "recovery_point",
    19: "film_grain_characteristics",
    45: "frame_packing_arrangement",
}


def iter_annexb(fh: BinaryIO, chunk_size: int = 1 << 20) -> Iterator[tuple[int, bytes]]:
    """Yield (NAL-header file offset, NAL bytes) without loading the stream.

    Trailing zero bytes before a start code are excluded.  A single NAL is held
    in memory, which is bounded by the encoder's largest slice rather than the
    elementary-stream size.
    """

    current = bytearray()
    zero_run = 0
    absolute = 0
    nal_offset = 0
    seen_start = False

    while True:
        chunk = fh.read(chunk_size)
        if not chunk:
            break
        for value in chunk:
            if value == 0:
                zero_run += 1
                absolute += 1
                continue
            if value == 1 and zero_run >= 2:
                if seen_start and current:
                    yield nal_offset, bytes(current)
                current.clear()
                seen_start = True
                nal_offset = absolute + 1
                zero_run = 0
                absolute += 1
                continue
            if seen_start:
                if zero_run:
                    current.extend(b"\x00" * zero_run)
                current.append(value)
            zero_run = 0
            absolute += 1

    if seen_start and current:
        yield nal_offset, bytes(current)


def ebsp_to_rbsp(data: bytes) -> bytes:
    out = bytearray()
    zeros = 0
    for value in data:
        if zeros >= 2 and value == 3:
            zeros = 0
            continue
        out.append(value)
        zeros = zeros + 1 if value == 0 else 0
    return bytes(out)


def parse_sei_payloads(nal: bytes) -> Iterator[tuple[int, bytes, str | None]]:
    """Yield payload type, raw payload, and a parse warning if truncated."""

    if not nal or (nal[0] & 0x1F) != 6:
        return
    rbsp = ebsp_to_rbsp(nal[1:])
    pos = 0
    while pos < len(rbsp):
        # rbsp_trailing_bits is normally a final 0x80 byte.
        if rbsp[pos] == 0x80 and pos == len(rbsp) - 1:
            break
        payload_type = 0
        while pos < len(rbsp) and rbsp[pos] == 0xFF:
            payload_type += 255
            pos += 1
        if pos >= len(rbsp):
            yield payload_type, b"", "truncated payload_type"
            break
        payload_type += rbsp[pos]
        pos += 1

        payload_size = 0
        while pos < len(rbsp) and rbsp[pos] == 0xFF:
            payload_size += 255
            pos += 1
        if pos >= len(rbsp):
            yield payload_type, b"", "truncated payload_size"
            break
        payload_size += rbsp[pos]
        pos += 1

        end = pos + payload_size
        if end > len(rbsp):
            yield payload_type, rbsp[pos:], f"declared {payload_size} bytes, only {len(rbsp) - pos} remain"
            break
        yield payload_type, rbsp[pos:end], None
        pos = end


def printable(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


def scan(args: argparse.Namespace) -> dict:
    source = Path(args.input).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    dump_dir = Path(args.dump_dir).resolve() if args.dump_dir else None
    if dump_dir:
        dump_dir.mkdir(parents=True, exist_ok=True)

    nal_counts: Counter[int] = Counter()
    sei_counts: Counter[int] = Counter()
    payload_signatures: dict[int, Counter[str]] = defaultdict(Counter)
    samples: list[dict] = []
    warnings: list[str] = []
    access_unit = -1
    vcl_pictures = 0
    nal_index = 0
    payload_index = 0
    scanned_bytes = 0

    with source.open("rb") as fh:
        for offset, nal in iter_annexb(fh, args.chunk_size):
            if not nal:
                continue
            nal_type = nal[0] & 0x1F
            nal_counts[nal_type] += 1
            nal_index += 1
            scanned_bytes = max(scanned_bytes, offset + len(nal))
            if nal_type == 9:
                access_unit += 1
            elif nal_type in (1, 5, 20):
                vcl_pictures += 1

            if nal_type == 6:
                for sei_type, payload, warning in parse_sei_payloads(nal):
                    payload_index += 1
                    sei_counts[sei_type] += 1
                    digest = hashlib.sha256(payload).hexdigest()
                    payload_signatures[sei_type][digest] += 1
                    record = {
                        "payload_index": payload_index,
                        "nal_index": nal_index,
                        "byte_offset": offset,
                        "access_unit": access_unit,
                        "payload_type": sei_type,
                        "payload_name": SEI_NAMES.get(sei_type, "unknown_or_vendor_specific"),
                        "size": len(payload),
                        "sha256": digest,
                        "prefix_hex": payload[: args.payload_prefix].hex(),
                        "prefix_ascii": printable(payload[: args.payload_prefix]),
                    }
                    if sei_type == 5 and len(payload) >= 16:
                        record["uuid_hex"] = payload[:16].hex()
                    if sei_type == 4 and payload:
                        record["itu_t_t35_country_code"] = payload[0]
                    if warning:
                        record["warning"] = warning
                        warnings.append(f"NAL {nal_index}: {warning}")
                    if len(samples) < args.sample_limit:
                        samples.append(record)
                    if dump_dir and payload_index <= args.dump_limit:
                        name = f"au{max(access_unit, 0):06d}_nal{nal_index:09d}_sei{sei_type}_{payload_index:06d}.bin"
                        (dump_dir / name).write_bytes(payload)

            if args.max_nals and nal_index >= args.max_nals:
                break
            if args.max_access_units and access_unit + 1 >= args.max_access_units:
                break
            if args.max_bytes and scanned_bytes >= args.max_bytes:
                break

    signature_summary = {}
    for sei_type, counter in payload_signatures.items():
        signature_summary[str(sei_type)] = [
            {"sha256": digest, "count": count}
            for digest, count in counter.most_common(args.signature_limit)
        ]

    return {
        "schema": "mgvc-h264-sei-scan-v1",
        "source": str(source),
        "source_size": source.stat().st_size,
        "scanned_bytes": scanned_bytes,
        "nal_units": nal_index,
        "access_units_by_aud": max(access_unit + 1, 0),
        "vcl_nal_units": vcl_pictures,
        "nal_counts": {
            str(k): {"name": NAL_NAMES.get(k, "other"), "count": v}
            for k, v in sorted(nal_counts.items())
        },
        "sei_payload_counts": {
            str(k): {"name": SEI_NAMES.get(k, "unknown_or_vendor_specific"), "count": v}
            for k, v in sorted(sei_counts.items())
        },
        "sei_unique_payload_signatures": signature_summary,
        "sei_samples": samples,
        "warnings": warnings[:100],
        "limits": {
            "max_nals": args.max_nals,
            "max_access_units": args.max_access_units,
            "max_bytes": args.max_bytes,
            "sample_limit": args.sample_limit,
        },
        "interpretation": (
            "Inventory only. A Panasonic shift sequence must be identified by repetition/correlation "
            "across access units and verified against reconstruction ranges before it is treated as MGVC metadata."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Annex-B .264/.mvc elementary stream")
    parser.add_argument("--output", required=True, help="JSON report path")
    parser.add_argument("--dump-dir", help="optional folder for raw SEI payload samples")
    parser.add_argument("--dump-limit", type=int, default=500)
    parser.add_argument("--sample-limit", type=int, default=500)
    parser.add_argument("--signature-limit", type=int, default=100)
    parser.add_argument("--payload-prefix", type=int, default=96)
    parser.add_argument("--chunk-size", type=int, default=1 << 20)
    parser.add_argument("--max-nals", type=int, default=0)
    parser.add_argument("--max-access-units", type=int, default=0)
    parser.add_argument("--max-bytes", type=int, default=0)
    args = parser.parse_args()

    report = scan(args)
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "output": str(output),
        "nal_units": report["nal_units"],
        "access_units_by_aud": report["access_units_by_aud"],
        "sei_payload_counts": report["sei_payload_counts"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
