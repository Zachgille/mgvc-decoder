import unittest

from mgvc_shift_extract import MGVC_SIGNATURE, MGVC_UUID, parse_mgvc_outer


class MgvcShiftExtractTests(unittest.TestCase):
    def test_observed_12md_message(self):
        shifts = bytes([0x84, 0x8A, 0x84])
        user = MGVC_UUID + MGVC_SIGNATURE + bytes([0x80, len(shifts), 0]) + shifts
        outer = bytes([0x40, 5, len(user)]) + user
        parsed = parse_mgvc_outer(outer)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["shifts"], [4, 10, 4])
        self.assertEqual(parsed["flags"], 0x80)

    def test_rejects_wrong_uuid(self):
        user = bytes(16) + MGVC_SIGNATURE + bytes([0x80, 1, 0, 0x84])
        self.assertIsNone(parse_mgvc_outer(bytes([0x40, 5, len(user)]) + user))


if __name__ == "__main__":
    unittest.main()
