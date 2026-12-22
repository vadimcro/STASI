# Project: STASI
# Date: 2026-12-22
# Author: Vadim K.Riez

"""Bounded active test for compatibility with existing staging configurations."""
BLOCK_PERIOD = 2 * 60
ACTIVE_TEST_LIMIT = 30 * 60


class ActiveTest:
    """Bound a service test even if the parent panel closes or the child goes AFK."""

    def __init__(self, elapsed):
        self.expires = elapsed + ACTIVE_TEST_LIMIT
        self.restore_at = None

    def blocked(self, elapsed):
        if self.restore_at is None:
            self.restore_at = min(self.expires, elapsed + BLOCK_PERIOD)

    def finish(self, elapsed):
        if self.restore_at is not None and elapsed >= self.restore_at:
            return "complete"
        return "expired" if elapsed >= self.expires else None
