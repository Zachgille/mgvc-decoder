import unittest

from analyze_bluray import parse_playlist_marks, parse_stn_table


def stream_entry(pid: int, coding_type: int, attributes: bytes) -> bytes:
    entry = bytes([1]) + pid.to_bytes(2, "big") + bytes(6)
    attrs = bytes([coding_type]) + attributes
    return bytes([len(entry)]) + entry + bytes([len(attrs)]) + attrs


class StnTableTests(unittest.TestCase):
    def test_parses_real_disc_style_primary_streams(self):
        entries = b"".join(
            [
                stream_entry(0x1011, 0x1B, bytes([0x61, 0, 0, 0])),
                stream_entry(0x1100, 0x80, bytes([0x31]) + b"jpn"),
                stream_entry(0x1201, 0x90, b"eng"),
                stream_entry(0x1400, 0x91, b"jpn"),
            ]
        )
        counts = bytes([1, 1, 1, 1, 0, 0, 0, 0])
        body = bytes(2) + counts + bytes(4) + entries
        table = len(body).to_bytes(2, "big") + body

        parsed = parse_stn_table(table, 0)

        self.assertEqual(parsed["counts"]["primary_audio"], 1)
        self.assertEqual(
            [(s["pid_hex"], s["coding_type_hex"], s.get("language")) for s in parsed["streams"]],
            [
                ("0x1011", "0x1b", None),
                ("0x1100", "0x80", "jpn"),
                ("0x1201", "0x90", "eng"),
                ("0x1400", "0x91", "jpn"),
            ],
        )


class PlaylistMarkTests(unittest.TestCase):
    def test_parses_mark_records(self):
        record = (
            bytes([0, 1])
            + (2).to_bytes(2, "big")
            + (90000).to_bytes(4, "big")
            + (0x1011).to_bytes(2, "big")
            + (45000).to_bytes(4, "big")
        )
        body = (1).to_bytes(2, "big") + record
        section = len(body).to_bytes(4, "big") + body

        marks, warnings = parse_playlist_marks(section, 0)

        self.assertEqual(warnings, [])
        self.assertEqual(
            marks,
            [
                {
                    "index": 0,
                    "mark_type": 1,
                    "play_item_ref": 2,
                    "mark_time_45000": 90000,
                    "entry_es_pid": 0x1011,
                    "entry_es_pid_hex": "0x1011",
                    "duration_45000": 45000,
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
