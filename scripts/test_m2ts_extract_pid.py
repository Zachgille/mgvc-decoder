import unittest

from m2ts_extract_pid import feed_psi


class PsiAssemblyTests(unittest.TestCase):
    def test_section_spanning_packets(self):
        # table_id + section_length(13) + 13 bytes = one 16-byte section
        section = bytes([0x02, 0xB0, 0x0D]) + bytes(range(13))
        buffers = {}
        self.assertEqual(feed_psi(buffers, 0x100, bytes([0]) + section[:7], True), [])
        self.assertEqual(feed_psi(buffers, 0x100, section[7:], False), [section])

    def test_pointer_skips_prefix_at_new_section(self):
        section = bytes([0x00, 0xB0, 0x09]) + bytes(range(9))
        self.assertEqual(feed_psi({}, 0, bytes([2, 0xAA, 0xBB]) + section, True), [section])


if __name__ == "__main__":
    unittest.main()
