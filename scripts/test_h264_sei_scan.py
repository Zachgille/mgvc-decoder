import io
import unittest

from h264_sei_scan import ebsp_to_rbsp, iter_annexb, parse_sei_payloads


class H264SeiScanTests(unittest.TestCase):
    def test_annexb_split_across_small_chunks(self):
        stream = io.BytesIO(b"\x00\x00\x00\x01\x09\xf0\x00\x00\x01\x06\x05\x03abc\x80")
        nals = list(iter_annexb(stream, chunk_size=2))
        self.assertEqual([n[1] for n in nals], [b"\x09\xf0", b"\x06\x05\x03abc\x80"])

    def test_sei_payload(self):
        nal = b"\x06\x05\x03abc\x80"
        parsed = list(parse_sei_payloads(nal))
        self.assertEqual(parsed, [(5, b"abc", None)])

    def test_emulation_prevention_removal(self):
        self.assertEqual(ebsp_to_rbsp(b"\x00\x00\x03\x01"), b"\x00\x00\x01")


if __name__ == "__main__":
    unittest.main()
