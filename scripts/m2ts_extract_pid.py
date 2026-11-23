#!/usr/bin/env python3
"""Extract one PES elementary stream from a 192-byte Blu-ray M2TS file.

This handles the MVC-dependent stream type (0x20) that FFmpeg's MPEG-TS probe
does not reliably expose as a standalone stream. It reads the input only and
records PAT/PMT, PTS, continuity, byte counts, and SHA-256 for reproducibility.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path


def detect_layout(fh) -> tuple[int, int]:
    probe = fh.read(192 * 16)
    fh.seek(0)
    for packet_size, sync_offset in ((192, 4), (188, 0)):
        if len(probe) >= packet_size * 5 and all(
            probe[sync_offset + i * packet_size] == 0x47 for i in range(5)
        ):
            return packet_size, sync_offset
    raise ValueError("input is not aligned 192-byte M2TS or 188-byte MPEG-TS")


def payload_from_packet(packet: bytes, sync_offset: int):
    ts = packet[sync_offset : sync_offset + 188]
    if len(ts) != 188 or ts[0] != 0x47:
        return None
    pusi = bool(ts[1] & 0x40)
    pid = ((ts[1] & 0x1F) << 8) | ts[2]
    scrambling = (ts[3] >> 6) & 0x03
    adaptation = (ts[3] >> 4) & 0x03
    continuity = ts[3] & 0x0F
    pos = 4
    if adaptation in (2, 3):
        if pos >= len(ts):
            return None
        pos += 1 + ts[pos]
    has_payload = adaptation in (1, 3) and pos <= len(ts)
    return pid, pusi, continuity, scrambling, ts[pos:] if has_payload else b""


def feed_psi(buffers: dict[int, bytearray], pid: int, payload: bytes, pusi: bool) -> list[bytes]:
    """Reassemble complete PSI sections, including PMTs spanning TS packets."""
    if not payload:
        return []
    if pusi:
        pointer = payload[0]
        start = 1 + pointer
        if start > len(payload):
            buffers.pop(pid, None)
            return []
        buffers[pid] = bytearray(payload[start:])
    elif pid in buffers:
        buffers[pid].extend(payload)
    else:
        return []

    sections = []
    buf = buffers[pid]
    while len(buf) >= 3 and buf[0] != 0xFF:
        length = ((buf[1] & 0x0F) << 8) | buf[2]
        total = 3 + length
        if len(buf) < total:
            break
        sections.append(bytes(buf[:total]))
        del buf[:total]
    return sections


def parse_pat(section: bytes) -> dict[int, int]:
    if not section or section[0] != 0x00 or len(section) < 12:
        return {}
    programs = {}
    for pos in range(8, len(section) - 4, 4):
        program = (section[pos] << 8) | section[pos + 1]
        pid = ((section[pos + 2] & 0x1F) << 8) | section[pos + 3]
        if program:
            programs[program] = pid
    return programs


def parse_pmt(section: bytes) -> dict:
    if not section or section[0] != 0x02 or len(section) < 16:
        return {}
    program = (section[3] << 8) | section[4]
    pcr_pid = ((section[8] & 0x1F) << 8) | section[9]
    program_info_length = ((section[10] & 0x0F) << 8) | section[11]
    pos = 12 + program_info_length
    end = len(section) - 4
    streams = []
    while pos + 5 <= end:
        stream_type = section[pos]
        pid = ((section[pos + 1] & 0x1F) << 8) | section[pos + 2]
        info_len = ((section[pos + 3] & 0x0F) << 8) | section[pos + 4]
        descriptors = section[pos + 5 : pos + 5 + info_len]
        streams.append({
            "stream_type": stream_type,
            "stream_type_hex": f"0x{stream_type:02x}",
            "pid": pid,
            "pid_hex": f"0x{pid:04x}",
            "descriptors_hex": descriptors.hex(),
        })
        pos += 5 + info_len
    return {"program": program, "pcr_pid": pcr_pid, "pcr_pid_hex": f"0x{pcr_pid:04x}", "streams": streams}


def parse_pts(pes: bytes) -> int | None:
    if len(pes) < 14 or pes[:3] != b"\x00\x00\x01":
        return None
    flags = pes[7]
    if not (flags & 0x80):
        return None
    p = pes[9:14]
    return (((p[0] >> 1) & 7) << 30) | (p[1] << 22) | ((p[2] >> 1) << 15) | (p[3] << 7) | (p[4] >> 1)


def pes_payload(pes: bytes) -> tuple[bytes, int | None, int | None]:
    if len(pes) < 9 or pes[:3] != b"\x00\x00\x01":
        raise ValueError("selected PID payload does not begin with a PES header")
    stream_id = pes[3]
    header_end = 9 + pes[8]
    if header_end > len(pes):
        raise ValueError("truncated PES header")
    return pes[header_end:], parse_pts(pes), stream_id


def extract(args: argparse.Namespace) -> dict:
    source = Path(args.input).resolve()
    output = Path(args.output).resolve()
    report_path = Path(args.report).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    requested_pid = int(args.pid, 0) if args.pid else None
    requested_type = int(args.stream_type, 0) if args.stream_type else None

    pid_counts: Counter[int] = Counter()
    programs: dict[int, int] = {}
    pmts: dict[int, dict] = {}
    continuity_errors = 0
    last_cc: dict[int, int] = {}
    selected_pid = requested_pid
    first_pts = last_pts = None
    stream_id = None
    packets = selected_packets = 0
    bytes_written = 0
    digest = hashlib.sha256()
    stop_pending = False
    psi_buffers: dict[int, bytearray] = {}

    with source.open("rb") as fh, output.open("wb") as out:
        packet_size, sync_offset = detect_layout(fh)
        start_offset = 0
        if args.start_byte:
            start_offset = (args.start_byte // packet_size) * packet_size
        elif args.start_fraction:
            start_offset = int(source.stat().st_size * args.start_fraction)
            start_offset = (start_offset // packet_size) * packet_size
        if start_offset:
            fh.seek(start_offset)
        while True:
            packet = fh.read(packet_size)
            if not packet:
                break
            if len(packet) != packet_size:
                raise EOFError("truncated transport packet")
            parsed = payload_from_packet(packet, sync_offset)
            if parsed is None:
                raise ValueError(f"lost TS synchronization at packet {packets}")
            pid, pusi, cc, scrambling, payload = parsed
            packets += 1
            pid_counts[pid] += 1
            if scrambling:
                raise ValueError(f"PID 0x{pid:04x} is scrambled")
            if payload:
                if pid in last_cc and cc != ((last_cc[pid] + 1) & 0x0F):
                    continuity_errors += 1
                last_cc[pid] = cc

            if pid == 0:
                for section in feed_psi(psi_buffers, pid, payload, pusi):
                    programs.update(parse_pat(section))
            elif pid in programs.values():
                for section in feed_psi(psi_buffers, pid, payload, pusi):
                    parsed_pmt = parse_pmt(section)
                    if parsed_pmt:
                        pmts[pid] = parsed_pmt
                        if selected_pid is None and requested_type is not None:
                            matches = [s["pid"] for s in parsed_pmt["streams"] if s["stream_type"] == requested_type]
                            if len(matches) == 1:
                                selected_pid = matches[0]

            if selected_pid is None or pid != selected_pid or not payload:
                if args.max_packets and packets >= args.max_packets:
                    break
                continue
            selected_packets += 1
            if pusi:
                body, pts, this_stream_id = pes_payload(payload)
                stream_id = this_stream_id if stream_id is None else stream_id
                if pts is not None:
                    if first_pts is None:
                        first_pts = pts
                    last_pts = pts
                    if args.seconds and first_pts is not None and pts - first_pts >= round(args.seconds * 90000):
                        stop_pending = True
                if stop_pending:
                    break
            else:
                body = payload
            if body:
                out.write(body)
                digest.update(body)
                bytes_written += len(body)
            if args.max_output_bytes and bytes_written >= args.max_output_bytes:
                break
            if args.max_packets and packets >= args.max_packets:
                break

    if selected_pid is None:
        raise ValueError("no unique PID matched the requested stream type")
    report = {
        "schema": "m2ts-pid-extract-v1",
        "input": str(source),
        "input_size": source.stat().st_size,
        "packet_size": packet_size,
        "sync_offset": sync_offset,
        "start_offset": start_offset,
        "start_fraction": start_offset / source.stat().st_size,
        "programs": {str(k): {"pmt_pid": v, "pmt_pid_hex": f"0x{v:04x}"} for k, v in programs.items()},
        "pmts": {f"0x{k:04x}": v for k, v in pmts.items()},
        "selected_pid": selected_pid,
        "selected_pid_hex": f"0x{selected_pid:04x}",
        "pes_stream_id": stream_id,
        "pes_stream_id_hex": f"0x{stream_id:02x}" if stream_id is not None else None,
        "first_pts_90000": first_pts,
        "last_pts_90000": last_pts,
        "pts_span_seconds": (last_pts - first_pts) / 90000 if first_pts is not None and last_pts is not None else None,
        "packets_read": packets,
        "selected_packets": selected_packets,
        "continuity_errors_all_pids": continuity_errors,
        "pid_packet_counts": {f"0x{k:04x}": v for k, v in pid_counts.most_common()},
        "output": str(output),
        "output_bytes": bytes_written,
        "output_sha256": digest.hexdigest(),
    }
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input")
    ap.add_argument("--output", required=True)
    ap.add_argument("--report", required=True)
    select = ap.add_mutually_exclusive_group(required=True)
    select.add_argument("--pid", help="decimal or 0x-prefixed PID")
    select.add_argument("--stream-type", help="auto-select a unique PMT stream type, e.g. 0x20")
    ap.add_argument("--seconds", type=float, default=0.0, help="stop before the first PES at or beyond this PTS span")
    start = ap.add_mutually_exclusive_group()
    start.add_argument("--start-byte", type=int, default=0, help="seek to the preceding transport-packet boundary")
    start.add_argument("--start-fraction", type=float, default=0.0, help="seek to a 0..1 fraction of the input")
    ap.add_argument("--max-output-bytes", type=int, default=0)
    ap.add_argument("--max-packets", type=int, default=0)
    args = ap.parse_args()
    if not 0.0 <= args.start_fraction < 1.0:
        ap.error("--start-fraction must be in [0, 1)")
    report = extract(args)
    print(json.dumps({
        "selected_pid": report["selected_pid_hex"],
        "first_pts_90000": report["first_pts_90000"],
        "last_pts_90000": report["last_pts_90000"],
        "pts_span_seconds": report["pts_span_seconds"],
        "output_bytes": report["output_bytes"],
        "output_sha256": report["output_sha256"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
