#!/usr/bin/env python3
"""Analyze small Blu-ray metadata extracted from an ISO.

This parser intentionally reads only playlist/clip metadata. It never opens a
large .m2ts stream and never writes into the source ISO.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
from pathlib import Path

from mgvc_core import parse_edl


def u16(b: bytes, p: int) -> int:
    return struct.unpack_from(">H", b, p)[0]


def u32(b: bytes, p: int) -> int:
    return struct.unpack_from(">I", b, p)[0]


VIDEO_TYPES = {0x01, 0x02, 0x1B, 0x20, 0x24, 0xEA}
AUDIO_TYPES = {0x03, 0x04, 0x80, 0x81, 0x82, 0x83, 0x84, 0x85, 0x86, 0xA1, 0xA2}


def parse_stn_stream(data: bytes, pos: int, category: str) -> tuple[dict, int]:
    if pos >= len(data):
        raise ValueError("STN stream entry length missing")
    entry_len = data[pos]
    entry_start = pos + 1
    entry_end = entry_start + entry_len
    if entry_len < 3 or entry_end >= len(data):
        raise ValueError("STN stream entry truncated")
    stream_type = data[entry_start]
    pid = None
    subpath_id = subclip_id = None
    if stream_type == 1:
        pid = u16(data, entry_start + 1)
    elif stream_type in (2, 4) and entry_len >= 5:
        subpath_id = data[entry_start + 1]
        subclip_id = data[entry_start + 2]
        pid = u16(data, entry_start + 3)
    elif stream_type == 3 and entry_len >= 4:
        subpath_id = data[entry_start + 1]
        pid = u16(data, entry_start + 2)
    attr_len = data[entry_end]
    attr_start = entry_end + 1
    attr_end = attr_start + attr_len
    if attr_len < 1 or attr_end > len(data):
        raise ValueError("STN stream attributes truncated")
    coding_type = data[attr_start]
    attributes = data[attr_start + 1 : attr_end]
    result = {
        "category": category,
        "stream_entry_type": stream_type,
        "pid": pid,
        "pid_hex": f"0x{pid:04x}" if pid is not None else None,
        "subpath_id": subpath_id,
        "subclip_id": subclip_id,
        "coding_type": coding_type,
        "coding_type_hex": f"0x{coding_type:02x}",
        "attributes_hex": attributes.hex(),
    }
    if coding_type in VIDEO_TYPES and attributes:
        result["video_format_code"] = attributes[0] >> 4
        result["frame_rate_code"] = attributes[0] & 0x0F
    elif coding_type in AUDIO_TYPES and len(attributes) >= 4:
        result["audio_format_code"] = attributes[0] >> 4
        result["sample_rate_code"] = attributes[0] & 0x0F
        result["language"] = attributes[1:4].decode("ascii", errors="replace")
    elif coding_type in (0x90, 0x91) and len(attributes) >= 3:
        result["language"] = attributes[:3].decode("ascii", errors="replace")
    elif coding_type == 0x92 and len(attributes) >= 4:
        result["character_code"] = attributes[0]
        result["language"] = attributes[1:4].decode("ascii", errors="replace")
    return result, attr_end


def parse_stn_table(data: bytes, pos: int) -> dict:
    if pos + 16 > len(data):
        raise ValueError("STN table truncated")
    length = u16(data, pos)
    end = pos + 2 + length
    if end > len(data):
        raise ValueError("STN table extends past playitem")
    counts = {
        "primary_video": data[pos + 4],
        "primary_audio": data[pos + 5],
        "primary_pg": data[pos + 6],
        "primary_ig": data[pos + 7],
        "secondary_audio": data[pos + 8],
        "secondary_video": data[pos + 9],
    }
    # STN_table header: 2-byte length, 2 reserved bytes, eight one-byte
    # stream counts, then four reserved bytes. Stream entries begin at +16.
    cursor = pos + 16
    streams = []
    # The first four groups are sufficient to identify all feature tracks and
    # languages on this disc. Secondary stream entries, if present on another
    # disc, use additional dependent-reference arrays after their attributes.
    for category in ("primary_video", "primary_audio", "primary_pg", "primary_ig"):
        for _ in range(counts[category]):
            stream, cursor = parse_stn_stream(data, cursor, category)
            streams.append(stream)
    return {"length": length, "counts": counts, "streams": streams}


def parse_playlist_marks(data: bytes, pos: int) -> tuple[list[dict], list[str]]:
    """Parse the MPLS PlayListMark section.

    Each mark is a 14-byte record whose timestamp uses the Blu-ray 45 kHz
    clock. The timestamp is on the referenced play item's clip timeline, so a
    caller can subtract that item's IN_time to obtain a feature-relative
    chapter timestamp.
    """
    warnings: list[str] = []
    if pos + 6 > len(data):
        return [], ["playlist mark header truncated"]
    section_length = u32(data, pos)
    section_end = pos + 4 + section_length
    if section_end > len(data):
        warnings.append("playlist mark section extends past file")
        section_end = len(data)
    count = u16(data, pos + 4)
    cursor = pos + 6
    marks: list[dict] = []
    for index in range(count):
        if cursor + 14 > section_end:
            warnings.append(f"playlist mark {index} truncated")
            break
        mark_type = data[cursor + 1]
        play_item_ref = u16(data, cursor + 2)
        mark_time = u32(data, cursor + 4)
        entry_es_pid = u16(data, cursor + 8)
        duration = u32(data, cursor + 10)
        marks.append(
            {
                "index": index,
                "mark_type": mark_type,
                "play_item_ref": play_item_ref,
                "mark_time_45000": mark_time,
                "entry_es_pid": entry_es_pid,
                "entry_es_pid_hex": f"0x{entry_es_pid:04x}",
                "duration_45000": duration,
            }
        )
        cursor += 14
    return marks, warnings


def parse_7z_slt(path: Path) -> list[dict]:
    entries: list[dict] = []
    current: dict = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            if current.get("Path"):
                entries.append(current)
            current = {}
            continue
        if " = " in line:
            key, value = line.split(" = ", 1)
            current[key.strip()] = value
    if current.get("Path"):
        entries.append(current)
    result = []
    for e in entries:
        p = e.get("Path", "")
        if p in ("", "."):
            continue
        item = {"path": p, "folder": e.get("Folder") == "+", "attributes": e.get("Attributes")}
        try:
            item["size"] = int(e.get("Size", "0"))
        except ValueError:
            item["size"] = None
        result.append(item)
    return result


def parse_mpls(path: Path) -> dict:
    data = path.read_bytes()
    result: dict = {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "playlist_items": [], "warnings": []}
    if len(data) < 20 or data[:4] != b"MPLS":
        result["warnings"].append("not an MPLS header")
        return result
    result["version"] = data[4:8].decode("ascii", errors="replace")
    playlist_pos = u32(data, 8)
    mark_pos = u32(data, 12)
    result["playlist_start"] = playlist_pos
    result["mark_start"] = mark_pos
    if playlist_pos + 10 > len(data):
        result["warnings"].append("playlist address outside file")
        return result
    section_length = u32(data, playlist_pos)
    reserved = playlist_pos + 4
    item_count = u16(data, reserved + 2)
    subpath_count = u16(data, reserved + 4)
    result["section_length"] = section_length
    result["item_count"] = item_count
    result["subpath_count"] = subpath_count
    pos = reserved + 6
    for index in range(item_count):
        if pos + 2 > len(data):
            result["warnings"].append(f"playitem {index} length missing")
            break
        item_start = pos
        item_length = u16(data, pos)
        pos += 2
        item_end = item_start + 2 + item_length
        if item_end > len(data) or pos + 20 > len(data):
            result["warnings"].append(f"playitem {index} truncated")
            break
        clip_id = data[pos : pos + 5].decode("ascii", errors="replace")
        codec_id = data[pos + 5 : pos + 9].decode("ascii", errors="replace")
        flags = u16(data, pos + 9)
        in_time = u32(data, pos + 12)
        out_time = u32(data, pos + 16)
        item = {
            "index": index,
            "item_length": item_length,
            "clip_id": clip_id,
            "codec_id": codec_id,
            "flags": flags,
            "in_time_45000": in_time,
            "out_time_45000": out_time,
            "duration_seconds": max(0.0, (out_time - in_time) / 45000.0),
        }
        is_multi_angle = bool(flags & 0x10)
        item["is_multi_angle"] = is_multi_angle
        if not is_multi_angle:
            try:
                item["stn_table"] = parse_stn_table(data, pos + 32)
            except (ValueError, struct.error) as exc:
                item["stn_warning"] = str(exc)
        # Still-mode follows the in/out fields in the common MPLS layout. We
        # do not need to decode its optional angle/subpath data for title
        # selection; jump to the next item using its declared length.
        result["playlist_items"].append(item)
        pos = item_end
    result["duration_seconds"] = sum(x["duration_seconds"] for x in result["playlist_items"])
    marks, mark_warnings = parse_playlist_marks(data, mark_pos) if mark_pos else ([], [])
    for mark in marks:
        ref = mark["play_item_ref"]
        if 0 <= ref < len(result["playlist_items"]):
            item = result["playlist_items"][ref]
            relative = (mark["mark_time_45000"] - item["in_time_45000"]) / 45000.0
            mark["item_relative_seconds"] = relative
            mark["playlist_relative_seconds"] = (
                sum(x["duration_seconds"] for x in result["playlist_items"][:ref]) + relative
            )
        else:
            mark["warning"] = "play item reference out of range"
    result["playlist_marks"] = marks
    result["mark_count"] = len(marks)
    result["warnings"].extend(mark_warnings)
    return result


def analyze(listing: Path, metadata_root: Path, edl_path: Path | None = None) -> dict:
    entries = parse_7z_slt(listing)
    mpls_files = sorted(metadata_root.rglob("*.mpls"))
    playlists = [parse_mpls(p) for p in mpls_files]
    streams = {e["path"].replace("\\", "/"): e for e in entries if "/STREAM/" in e["path"].replace("\\", "/").upper() and e.get("path", "").lower().endswith(".m2ts")}
    titles = []
    for pl in playlists:
        clip_ids = [x["clip_id"] for x in pl["playlist_items"]]
        base_bytes = 0
        for clip in clip_ids:
            key = next((k for k in streams if k.upper().endswith(f"/STREAM/{clip}.M2TS")), None)
            if key:
                base_bytes += int(streams[key].get("size") or 0)
        titles.append({
            "playlist": Path(pl["path"]).name,
            "duration_seconds": pl.get("duration_seconds", 0.0),
            "playlist_items": pl.get("playlist_items", []),
            "clip_ids": clip_ids,
            "base_stream_bytes": base_bytes,
            "metadata": pl,
        })
    titles.sort(key=lambda x: (x["duration_seconds"], x["base_stream_bytes"]), reverse=True)
    result = {
        "listing": str(listing),
        "metadata_root": str(metadata_root),
        "entry_count": len(entries),
        "stream_entries": list(streams.values()),
        "playlists": playlists,
        "titles": titles,
        "main_title": titles[0] if titles else None,
        "edl": parse_edl(edl_path) if edl_path and edl_path.exists() else None,
        "warnings": [],
    }
    if not playlists:
        result["warnings"].append("no parseable MPLS files found")
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listing", required=True)
    ap.add_argument("--metadata-root", required=True)
    ap.add_argument("--edl")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    result = analyze(Path(args.listing), Path(args.metadata_root), Path(args.edl) if args.edl else None)
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps({"titles": len(result["titles"]), "main_title": result["main_title"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
