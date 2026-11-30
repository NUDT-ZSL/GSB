from __future__ import annotations

import unittest

from rtfilter.errors import KeyNormalizationError
from rtfilter.keycodec import KeySpec


class KeyCodecTest(unittest.TestCase):
    def test_integer_normalization(self) -> None:
        spec = KeySpec("merchant_id", "int")
        self.assertEqual(spec.normalize(123), "123")
        self.assertEqual(spec.normalize("000123"), "123")
        self.assertEqual(spec.normalize(123.0), "123")
        self.assertEqual(spec.normalize(-0), "0")
        self.assertIsNone(spec.normalize(None))
        self.assertIsNone(spec.normalize(""))
        with self.assertRaises(KeyNormalizationError):
            spec.normalize("12.5")
        with self.assertRaises(KeyNormalizationError):
            spec.normalize(1.5)

    def test_fixed_string_normalization(self) -> None:
        spec = KeySpec("merchant_code", "fixedstr", length=8)
        self.assertEqual(spec.normalize("M0000001"), "M0000001")
        self.assertEqual(spec.normalize("M000000 "), "M000000 ")
        self.assertIsNone(spec.normalize(None))
        self.assertIsNone(spec.normalize(""))
        with self.assertRaises(KeyNormalizationError):
            spec.normalize("M00000010")

    def test_type_families(self) -> None:
        self.assertEqual(KeySpec("k", "int").family, "int")
        self.assertEqual(KeySpec("k", "fixedstr", length=8).family, "string")
        self.assertEqual(KeySpec("k", "text").family, "string")

    def test_plan_declared_type_inference(self) -> None:
        spec = KeySpec.from_plan(
            {"column": "k", "type": "char", "length": 8}
        )
        self.assertEqual(spec.kind, "fixedstr")
        spec = KeySpec.from_plan(
            {"column": "k"}, sql_declared_type="INTEGER"
        )
        self.assertEqual(spec.kind, "int")


if __name__ == "__main__":
    unittest.main()
