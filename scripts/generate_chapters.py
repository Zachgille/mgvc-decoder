#!/usr/bin/env python3
"""Generate Matroska chapters for one clip within a Blu-ray playlist."""

from __future__ import annotations

import argparse
import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path

from analyze_bluray import parse_mpls


def timestamp(seconds: float) -> str:
    total_ns = max(0, round(seconds * 1_000_000_000))
    hours, rem = divmod(total_ns, 3_600_000_000_000)
    minutes, rem = divmod(rem, 60_000_000_000)
    secs, ns = divmod(rem, 1_000_000_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ns:09d}"


def build_chapters(mpls: Path, clip_id: str, sync_ms: float) -> tuple[ET.ElementTree, dict]:
    parsed = parse_mpls(mpls)
    matching_items = [item for item in parsed["playlist_items"] if item["clip_id"] == clip_id]
    if len(matching_items) != 1:
        raise ValueError(f"expected exactly one {clip_id} play item, found {len(matching_items)}")
    item = matching_items[0]
    item_index = item["index"]
    duration = item["duration_seconds"]
    offset = sync_ms / 1000.0
    selected = [
        mark
        for mark in parsed.get("playlist_marks", [])
        if mark["play_item_ref"] == item_index
        and mark["mark_type"] == 1
        and 0 <= mark.get("item_relative_seconds", -1) < duration
    ]
    selected.sort(key=lambda mark: mark["item_relative_seconds"])
    if not selected:
        raise ValueError(f"no entry marks found for clip {clip_id}")

    chapter_sources: list[dict] = []
    if selected[0]["item_relative_seconds"] > 0:
        chapter_sources.append(
            {
                "index": None,
                "mark_time_45000": item["in_time_45000"],
                "item_relative_seconds": 0.0,
                "synthetic_feature_start": True,
            }
        )
    chapter_sources.extend(selected)

    root = ET.Element("Chapters")
    edition = ET.SubElement(root, "EditionEntry")
    ET.SubElement(edition, "EditionFlagDefault").text = "1"
    ET.SubElement(edition, "EditionFlagHidden").text = "0"
    chapters = []
    for number, mark in enumerate(chapter_sources, start=1):
        feature_seconds = mark["item_relative_seconds"]
        mkv_seconds = feature_seconds + offset
        atom = ET.SubElement(edition, "ChapterAtom")
        ET.SubElement(atom, "ChapterTimeStart").text = timestamp(mkv_seconds)
        ET.SubElement(atom, "ChapterFlagHidden").text = "0"
        ET.SubElement(atom, "ChapterFlagEnabled").text = "1"
        display = ET.SubElement(atom, "ChapterDisplay")
        ET.SubElement(display, "ChapterString").text = f"Chapter {number:02d}"
        ET.SubElement(display, "ChapterLanguage").text = "eng"
        chapters.append(
            {
                "number": number,
                "source_mark_index": mark["index"],
                "source_time_45000": mark["mark_time_45000"],
                "synthetic_feature_start": mark.get("synthetic_feature_start", False),
                "feature_seconds": feature_seconds,
                "matroska_seconds": mkv_seconds,
                "matroska_timestamp": timestamp(mkv_seconds),
            }
        )
    ET.indent(root, space="  ")
    report = {
        "source_mpls": str(mpls.resolve()),
        "source_sha256": hashlib.sha256(mpls.read_bytes()).hexdigest(),
        "clip_id": clip_id,
        "play_item_index": item_index,
        "feature_duration_seconds": duration,
        "included_mark_type": 1,
        "excluded_mark_type": 2,
        "feature_start_chapter_synthesized": chapter_sources[0].get("synthetic_feature_start", False),
        "video_sync_offset_ms": sync_ms,
        "chapter_count": len(chapters),
        "chapters": chapters,
    }
    return ET.ElementTree(root), report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mpls", required=True)
    ap.add_argument("--clip-id", default="00002")
    ap.add_argument("--sync-ms", type=float, default=26.0)
    ap.add_argument("--xml", required=True)
    ap.add_argument("--report", required=True)
    args = ap.parse_args()

    tree, report = build_chapters(Path(args.mpls), args.clip_id, args.sync_ms)
    xml_path = Path(args.xml)
    report_path = Path(args.report)
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(xml_path, encoding="utf-8", xml_declaration=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"chapter_count": report["chapter_count"], "xml": str(xml_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
