#!/usr/bin/env python3
import json
import tempfile
import unittest
from pathlib import Path

from mgvc_core import parse_edl, reconstruct_component, selftest


class MgvcCoreTests(unittest.TestCase):
    def test_selftest(self):
        self.assertTrue(selftest()["ok"])

    def test_centered_and_target(self):
        out, meta = reconstruct_component([128, 128, 128], [127, 126, 128], 4, mode="target", signed_mode="centered")
        self.assertEqual(out, [2048, 2047, 2049])
        self.assertEqual(meta["clipped_low"], 0)

    def test_target_shift_only_moves_enhancement_left_above_eight(self):
        out, _ = reconstruct_component([128], [128], 10, mode="target", signed_mode="centered")
        self.assertEqual(out, [2052])

    def test_parse_xml_edl(self):
        xml = """<edl><data id=\"9\" target=\"KDM/ST_EXT/00001_m2ts.ext\" size=\"259823616\"/><virtual target=\"KDM/ST_EXT/EXTIF/00001.extif\" size=\"1347164160\"/></edl>"""
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "EDL.bin"
            p.write_text(xml, encoding="utf-8")
            result = parse_edl(p)
        self.assertTrue(result["xml_parsed"])
        self.assertIn("KDM/ST_EXT/00001_m2ts.ext", " ".join(result["enhancement_streams"]))
        self.assertIn("KDM/ST_EXT/EXTIF/00001.extif", " ".join(result["virtual_streams"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
