import logging
import unittest

import watchdog


class StreakTest(unittest.TestCase):
    def test_restarts_after_five_minutes_of_failures(self):
        s = watchdog.Streak(streak_seconds=300, gap_seconds=60, min_fails=20)
        fired = [s.fail(float(t)) for t in range(0, 301, 2)]
        self.assertFalse(any(fired[:-1]))
        self.assertTrue(fired[-1])

    def test_gap_resets_streak(self):
        s = watchdog.Streak(streak_seconds=300, gap_seconds=60, min_fails=20)
        for t in range(0, 250, 2):
            self.assertFalse(s.fail(float(t)))
        # 2 quiet minutes = polls worked again
        for t in range(370, 600, 2):
            self.assertFalse(s.fail(float(t)))

    def test_few_failures_never_restart(self):
        s = watchdog.Streak(streak_seconds=300, gap_seconds=60, min_fails=20)
        self.assertFalse(any(s.fail(float(t)) for t in range(0, 1000, 55)[:10]))


class HandlerTest(unittest.TestCase):
    def test_handler_only_counts_mailbox_failures(self):
        calls = []
        h = watchdog._Handler(watchdog.Streak(streak_seconds=0, gap_seconds=60, min_fails=2), lambda: calls.append(1))
        log = logging.getLogger("job-elf-watchdog-test")
        log.addHandler(h)
        log.propagate = False
        try:
            log.warning("something else")
            log.warning("Failed to connect to mailbox server: boom")
            self.assertEqual(calls, [])
            log.warning("Failed to connect to mailbox server: boom")
            self.assertEqual(calls, [1])
        finally:
            log.removeHandler(h)

    def test_switch_off(self):
        import os
        os.environ["JOB_ELF_WATCHDOG"] = "off"
        try:
            self.assertIsNone(watchdog.install("x"))
        finally:
            del os.environ["JOB_ELF_WATCHDOG"]


if __name__ == "__main__":
    unittest.main()
