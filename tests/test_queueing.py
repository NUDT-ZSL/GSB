import unittest

from labflow.queueing import QueueNode


class QueueNodeTest(unittest.TestCase):
    def test_buffer_overflow_rejects_deterministically(self):
        node = QueueNode("GW", "GATEWAY", buffer_cap=10, service_rate=4)
        account, rejected, _served = node.step(
            0, [("INS-B", 8), ("INS-A", 8)], health=100)
        self.assertEqual(account["arrival"], 16)
        self.assertEqual(account["accepted"], 10)
        self.assertEqual(account["rejected"], 6)
        # 仪器标识升序：INS-A 先进缓冲，INS-B 被拒。
        self.assertEqual(rejected, [("INS-B", 6)])
        self.assertEqual(account["occupancy"], 6)

    def test_health_scales_effective_rate_with_integer_math(self):
        node = QueueNode("GW", "GATEWAY", buffer_cap=100, service_rate=10)
        account, _r, _s = node.step(0, [("INS-A", 100)], health=35)
        self.assertEqual(account["effective_rate"], 3)
        self.assertEqual(account["served"], 3)

    def test_fifo_and_backlog_tracking(self):
        node = QueueNode("GW", "GATEWAY", buffer_cap=100, service_rate=5)
        node.step(0, [("INS-A", 10)], health=100)
        account, _r, _s = node.step(1, [], health=100)
        self.assertEqual(account["occupancy"], 0)
        self.assertFalse(account["backlog"])
        self.assertIsNone(account["backlog_since"])


if __name__ == "__main__":
    unittest.main()

