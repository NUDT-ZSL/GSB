import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from payclear_inspect.crc32c import crc32c, crc32c_file


class CRC32CTest(unittest.TestCase):
    def test_rfc3720_check_value(self):
        # RFC 3720 B.4：CRC32C("123456789") == 0xE3069283
        self.assertEqual(crc32c(b"123456789"), 0xE3069283)

    def test_empty_and_zero(self):
        self.assertEqual(crc32c(b""), 0)
        self.assertEqual(crc32c(b"\x00"), 0x527D5351)

    def test_segmented_equals_whole(self):
        data = bytes(range(256)) * 4
        whole = crc32c(data)
        chained = crc32c(data[:100])
        chained = crc32c(data[100:700], chained)
        chained = crc32c(data[700:], chained)
        self.assertEqual(chained, whole)

    def test_file_streaming(self):
        import tempfile

        data = bytes((index * 37) % 256 for index in range(10000))
        with tempfile.NamedTemporaryFile(delete=False) as handle:
            handle.write(data)
            path = handle.name
        try:
            self.assertEqual(crc32c_file(path), crc32c(data))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
