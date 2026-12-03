"""Regression tests for bandwidth_limiter.py covering past production bugs."""

import errno
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import bandwidth_limiter as bl


class TestTokenBucketConcurrency(unittest.TestCase):
    def test_high_concurrency_no_starvation(self):
        """Regression: 100+ competing threads must not starve throughput (fixed 68 KB/s bug)."""
        target_bps = 2 * 1024 * 1024  # 2 MB/s
        bucket = bl.TokenBucket(target_bps)
        stop = threading.Event()
        total_bytes = [0]
        lock = threading.Lock()

        def worker():
            while not stop.is_set():
                bucket.consume(32768, stop)
                if stop.is_set():
                    break
                with lock:
                    total_bytes[0] += 32768

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(100)]
        t0 = time.monotonic()
        for t in threads:
            t.start()
        time.sleep(0.8)
        stop.set()
        for t in threads:
            t.join(timeout=1.5)
        elapsed = max(0.1, time.monotonic() - t0)
        achieved = total_bytes[0] / elapsed
        # Must achieve at least 70% of target rate (no starvation) and stay bounded
        self.assertGreater(achieved, target_bps * 0.70, f"Starved: {achieved/1024:.1f} KB/s")
        self.assertLess(achieved, target_bps * 1.60, f"Unthrottled: {achieved/1024:.1f} KB/s")

    def test_250_threads_cannot_overshoot_rate_cap(self):
        """Regression: 250 threads + repeated set_rate(same) must NOT overshoot cap (fixed 4.5 vs 1.98 MB/s bug)."""
        target_bps = 1.5 * 1024 * 1024  # 1.5 MB/s
        bucket = bl.TokenBucket(target_bps)
        stop = threading.Event()
        total_bytes = [0]
        lock = threading.Lock()

        def worker():
            while not stop.is_set():
                bucket.consume(8192, stop)
                if stop.is_set():
                    break
                with lock:
                    total_bytes[0] += 8192

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(250)]
        t0 = time.monotonic()
        for t in threads:
            t.start()
        for _ in range(5):
            time.sleep(0.2)
            bucket.set_rate(target_bps)  # repeated same-rate call must not reset queue
        stop.set()
        for t in threads:
            t.join(timeout=1.5)
        elapsed = max(0.1, time.monotonic() - t0)
        achieved = total_bytes[0] / elapsed
        self.assertGreater(achieved, target_bps * 0.70, f"Too slow: {achieved/1024:.1f} KB/s")
        self.assertLess(achieved, target_bps * 1.25, f"Overshot cap: {achieved/1024:.1f} KB/s")

    def test_unlimited_zero_rate_is_immediate(self):
        bucket = bl.TokenBucket(0.0)
        t0 = time.monotonic()
        for _ in range(100):
            bucket.consume(65536)
        self.assertLess(time.monotonic() - t0, 0.1)


class TestFakeIPAndAcceptLoopResilience(unittest.TestCase):
    def test_fake_ip_detection(self):
        """Regression: Clash TUN Fake-IP (198.18.0.0/15) must be detected and bypassed."""
        self.assertTrue(bl.LocalThrottleProxy._is_fake_ip("198.18.0.38"))
        self.assertTrue(bl.LocalThrottleProxy._is_fake_ip("198.19.255.1"))
        self.assertFalse(bl.LocalThrottleProxy._is_fake_ip("113.200.2.51"))
        self.assertFalse(bl.LocalThrottleProxy._is_fake_ip("192.168.31.1"))
        self.assertFalse(bl.LocalThrottleProxy._is_fake_ip("not-an-ip"))

    def test_accept_loop_survives_emfile(self):
        """Regression: transient EMFILE (Too many open files) must not kill _accept_loop."""
        proxy = bl.LocalThrottleProxy(preferred_port=0)
        calls = [0]

        class FakeSock:
            def accept(self):
                calls[0] += 1
                if calls[0] <= 2:
                    raise OSError(errno.EMFILE, "Too many open files")
                proxy._stop.set()
                raise OSError(errno.EBADF, "Bad file descriptor")

        proxy._sock = FakeSock()
        proxy._accept_loop()
        self.assertGreaterEqual(calls[0], 3, "_accept_loop exited on first EMFILE instead of retrying")


class TestAdaptiveTarget(unittest.TestCase):
    def test_severe_congestion_steps_down_to_10pct_floor(self):
        """Regression: congested 2.4GHz Wi-Fi with media playing can step down to 10% / 0.5 MB/s."""
        pct = 70
        for _ in range(6):
            res = bl.compute_adaptive_target(
                mode="auto",
                base_max_mbs=9.9,
                manual_limit_mbs=10.0,
                media_active=True,
                gateway_rtt_ms=150.0,
                gateway_lost=False,
                prev_pct=pct,
                band="2.4GHz",
            )
            pct = res["pct"]
        self.assertEqual(pct, 10)
        self.assertAlmostEqual(res["limit_mbs"], 0.99, places=2)


if __name__ == "__main__":
    unittest.main()
