import unittest
from decimal import Decimal

from normalizer.units import (
    InvalidQuantityError,
    UnitError,
    parse_cpu,
    parse_memory,
)


class UnitConversionTest(unittest.TestCase):
    def test_cpu_cores_and_millicores(self):
        self.assertEqual(parse_cpu("2"), 2000)
        self.assertEqual(parse_cpu("1500m"), 1500)
        self.assertEqual(parse_cpu("0.25"), 250)
        self.assertEqual(parse_cpu(2), 2000)

    def test_memory_mixed_units(self):
        self.assertEqual(parse_memory("2Gi"), 2048)
        self.assertEqual(parse_memory("512Mi"), 512)
        self.assertEqual(parse_memory("1.5G"), 1431)   # 1.5e9/1048576 -> 1430.51 -> 1431
        self.assertEqual(parse_memory("250M"), 238)    # 250e6/1048576 -> 238.42 -> 238
        self.assertEqual(parse_memory("1Gi"), 1024)

    def test_half_up_rounding_no_float_error(self):
        # 512000000 bytes / 1048576 = 488.28125 -> 488
        self.assertEqual(parse_memory("512M"), 488)
        self.assertEqual(parse_cpu("0.0005"), 1)
        self.assertIsInstance(Decimal("1.5") / Decimal("1"), Decimal)

    def test_unknown_unit(self):
        with self.assertRaises(UnitError):
            parse_cpu("500u")
        with self.assertRaises(UnitError):
            parse_memory("8XYZ")

    def test_invalid_quantity(self):
        with self.assertRaises(InvalidQuantityError):
            parse_memory("not-a-size")
        with self.assertRaises(InvalidQuantityError):
            parse_cpu("-1")
        with self.assertRaises(InvalidQuantityError):
            parse_cpu("")


if __name__ == "__main__":
    unittest.main()
