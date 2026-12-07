import unittest

from gateway_router.models import (
    MALFORMED_EXTENSION_HEADER,
    MALFORMED_EXTENSION_LENGTH,
    MALFORMED_HEX,
    MALFORMED_NO_SNI,
)
from gateway_router.samples import build_sample_bundle
from gateway_router.tls import parse_client_hello, parse_client_hello_hex


class ParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = build_sample_bundle()
        cls.event_by_id = {
            event.connection_id: event for event in cls.bundle.scenario.events
        }

    def parse(self, connection_id):
        event = self.event_by_id[connection_id]
        return parse_client_hello_hex(event.client_hello_hex, connection_id, event.arrival_time)

    def test_parses_sni_alpn_and_supported_versions(self):
        parsed = self.parse(7001)
        self.assertTrue(parsed.ok)
        self.assertEqual(parsed.sni, "seedling.monitor.local")
        self.assertEqual(parsed.alpn, ("h2", "http/1.1"))
        self.assertEqual(parsed.supported_versions, (0x0304, 0x0303))

    def test_short_extension_header_is_structured_rejection(self):
        parsed = self.parse(7005)
        self.assertEqual(parsed.connection_id, 7005)
        self.assertEqual(parsed.rejection_code, MALFORMED_EXTENSION_HEADER)
        self.assertIsNotNone(parsed.error_offset)
        self.assertTrue(parsed.field_path.startswith("client_hello.extensions"))

    def test_extension_declared_length_overflow_is_structured_rejection(self):
        parsed = self.parse(7006)
        self.assertEqual(parsed.connection_id, 7006)
        self.assertEqual(parsed.rejection_code, MALFORMED_EXTENSION_LENGTH)
        self.assertIsNotNone(parsed.error_offset)
        self.assertIn(".length", parsed.field_path)

    def test_no_sni_is_structured_rejection(self):
        parsed = self.parse(7007)
        self.assertEqual(parsed.connection_id, 7007)
        self.assertEqual(parsed.rejection_code, MALFORMED_NO_SNI)
        self.assertEqual(parsed.field_path, "client_hello.extensions.sni")
        self.assertIsNotNone(parsed.error_offset)

    def test_invalid_hex_is_reported_with_offset(self):
        parsed = parse_client_hello_hex("xyz", connection_id=99)
        self.assertEqual(parsed.connection_id, 99)
        self.assertEqual(parsed.rejection_code, MALFORMED_HEX)
        self.assertEqual(parsed.error_offset, 0)

    def test_accepts_raw_client_hello_and_handshake_framing(self):
        event = self.event_by_id[7001]
        raw = bytes.fromhex(event.client_hello_hex)
        record_body = raw[5:]
        handshake_body = record_body[4:]
        for payload in (record_body, handshake_body):
            parsed = parse_client_hello(payload, connection_id=7001)
            self.assertTrue(parsed.ok)
            self.assertEqual(parsed.sni, "seedling.monitor.local")


if __name__ == "__main__":
    unittest.main()
