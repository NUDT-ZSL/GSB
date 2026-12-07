import unittest

import numpy as np

from tomato_edit._png import decode_png, encode_png


class PNGIOTest(unittest.TestCase):
    def test_roundtrip_and_deterministic_bytes(self):
        rng = np.random.default_rng(123)
        for shape in ((7, 11), (7, 11, 3), (6, 9, 4)):
            array = (rng.random(shape) * 255).astype(np.uint8)
            encoded = encode_png(array)
            decoded = decode_png(encoded)
            np.testing.assert_array_equal(array, decoded)
            self.assertEqual(encoded, encode_png(array))

    def test_constant_image_roundtrip(self):
        array = np.full((4, 6, 3), 42, dtype=np.uint8)
        self.assertEqual(decode_png(encode_png(array)).shape, array.shape)
        np.testing.assert_array_equal(decode_png(encode_png(array)), array)


if __name__ == "__main__":
    unittest.main()
