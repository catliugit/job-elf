"""Mailbox watchdog: restart Job Elf when it is running but cut off from Agentverse.

On 14 Dec the agent stayed alive for hours while every mailbox poll failed, so
ASI:One could not reach it. A crash-restart (systemd) does not catch that case.

This watches the uAgents mailbox log line "Failed to connect to mailbox server".
Polls run about once a second, so a successful poll shows up as a gap between
failures. When failures have run without a gap for STREAK_SECONDS, the process
restarts itself in place (same command, same AGENT_SEED, same address).
"""

from __future__ import annotations

import logging
import os
import sys
import time

FAIL_TEXT = "Failed to connect to mailbox server"
STREAK_SECONDS = float(os.getenv("JOB_ELF_WATCHDOG_SECONDS", "300"))  # 5 min of failures
GAP_SECONDS = 60.0  # a quiet minute means polls are working again
MIN_FAILS = 20


class Streak:
    """Tracks one unbroken run of mailbox failures."""

    def __init__(self, streak_seconds: float = STREAK_SECONDS, gap_seconds: float = GAP_SECONDS,
                 min_fails: int = MIN_FAILS) -> None:
        self.streak_seconds = streak_seconds
        self.gap_seconds = gap_seconds
        self.min_fails = min_fails
        self.start = None
        self.last = None
        self.count = 0

    def fail(self, now: float) -> bool:
        """Record a failure; return True when the agent should restart."""
        if self.last is None or now - self.last > self.gap_seconds:
            self.start, self.count = now, 0
        self.last = now
        self.count += 1
        return self.count >= self.min_fails and now - self.start >= self.streak_seconds


def restart_in_place() -> None:
    logging.getLogger("job_elf.watchdog").warning("watchdog: mailbox unreachable for %.0fs, restarting", STREAK_SECONDS)
    for h in logging.getLogger().handlers:
        try:
            h.flush()
        except Exception:
            pass
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable] + sys.argv)


class _Handler(logging.Handler):
    def __init__(self, streak: Streak, on_restart) -> None:
        super().__init__(level=logging.WARNING)
        self.streak = streak
        self.on_restart = on_restart

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if FAIL_TEXT in record.getMessage() and self.streak.fail(time.monotonic()):
                self.on_restart()
        except Exception:
            pass


def install(logger_name: str, on_restart=restart_in_place) -> logging.Handler | None:
    """Attach the watchdog to the agent's logger. Off with JOB_ELF_WATCHDOG=off."""
    if os.getenv("JOB_ELF_WATCHDOG", "on").lower() == "off":
        return None
    h = _Handler(Streak(), on_restart)
    logging.getLogger(logger_name).addHandler(h)
    return h
