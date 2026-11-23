import unittest

from generate_chapters import timestamp


class ChapterTimestampTests(unittest.TestCase):
    def test_nanosecond_timestamp(self):
        self.assertEqual(timestamp(0.026), "00:00:00.026000000")
        self.assertEqual(timestamp(3661.123456789), "01:01:01.123456789")

    def test_negative_timestamp_clamps_to_zero(self):
        self.assertEqual(timestamp(-1.0), "00:00:00.000000000")


if __name__ == "__main__":
    unittest.main()
