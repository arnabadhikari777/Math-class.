"""API key slots with automatic rotation - one independent pool per provider.

A provider's keys come from ``<PREFIX>_API_KEY`` and ``<PREFIX>_API_KEY_<n>`` (``GEMINI_``, ``OPENAI_``, ``GROQ_``). ANY number ``n``
is a slot (the cap is ``AI_MAX_KEY_SLOTS``, default 100, so a typo cannot create thousands). The same key value in two variables is
ONE slot. The slot number is the number in the variable name (0 for the plain ``<PREFIX>_API_KEY``).

A key can leave the rotation for three different reasons, and the pool remembers which one, because the right reaction differs:

  rate_limited      HTTP 429: parked for a while (Retry-After or a default), then used again automatically
  permission_denied HTTP 403 (billing / project / region): parked for a long cool-down, not retried in a loop
  auth_failed       HTTP 401 / "API key not valid": disabled for the life of the process

Key values never leave this module: callers get a slot NUMBER and the key only for the moment of building one request. Nothing
here is ever logged or returned in a response; ``summary()`` returns counts only.
"""
from __future__ import annotations

import math
import re
import time
from typing import Callable, Dict, List, Mapping, Optional, Tuple

DEFAULT_MAX_SLOTS = 100
HARD_MAX_SLOTS = 1000

RATE_LIMITED = "rate_limited"
PERMISSION_DENIED = "permission_denied"
AUTH_FAILED = "auth_failed"


def discover(prefix: str, env: Mapping[str, str], max_slots: int = DEFAULT_MAX_SLOTS) -> List[Tuple[int, str]]:
    """-> [(slot number, key)] in slot order, de-duplicated by key value, at most ``max_slots``."""
    max_slots = max(1, min(HARD_MAX_SLOTS, int(max_slots)))
    found: List[Tuple[int, str]] = []
    base = (env.get(f"{prefix}_API_KEY") or "").strip()
    if base:
        found.append((0, base))
    rx = re.compile(rf"^{re.escape(prefix)}_API_KEY_(\d{{1,4}})$")
    numbered = []
    for name in env:
        m = rx.match(name)
        if m:
            numbered.append((int(m.group(1)), name))
    for n, name in sorted(numbered):
        v = (env.get(name) or "").strip()
        if v:
            found.append((n, v))
    out: List[Tuple[int, str]] = []
    seen = set()
    for n, v in found:
        if v in seen:  # the same key in two variables is one slot (never two attempts with one key)
            continue
        seen.add(v)
        out.append((n, v))
        if len(out) >= max_slots:
            break
    return out


class KeyPool:
    def __init__(self, prefix: str = "GEMINI", env: Mapping[str, str] | None = None, clock: Callable[[], float] = time.monotonic,
                 max_slots: int = DEFAULT_MAX_SLOTS):
        import os
        env = os.environ if env is None else env
        self.prefix = prefix
        self._clock = clock
        self._slots: List[Tuple[int, str]] = discover(prefix, env, max_slots)
        self._parked: Dict[int, Tuple[float, str]] = {}   # slot -> (until, reason)
        self._disabled: Dict[int, str] = {}                # slot -> reason
        self._next = 0

    def __len__(self) -> int:
        return len(self._slots)

    def _available(self, slot: int, now: float) -> bool:
        if slot in self._disabled:
            return False
        p = self._parked.get(slot)
        return p is None or p[0] <= now

    def usable_count(self) -> int:
        now = self._clock()
        return sum(1 for s, _ in self._slots if self._available(s, now))

    def pick(self) -> Optional[Tuple[int, str]]:
        """-> (slot number, key) of the next usable slot (round-robin, a working key stays in use), or None when none is usable."""
        now = self._clock()
        n = len(self._slots)
        for i in range(n):
            idx = (self._next + i) % n
            slot, key = self._slots[idx]
            if self._available(slot, now):
                self._next = idx
                return slot, key
        return None

    def _advance(self) -> None:
        self._next = (self._next + 1) % max(1, len(self._slots))

    def park(self, slot: int, seconds: float, reason: str = RATE_LIMITED) -> None:
        self._parked[slot] = (self._clock() + max(1.0, float(seconds)), reason)
        self._advance()

    def rotate(self) -> None:
        """Move on to the next slot without marking anything (used after repeated server-side failures)."""
        self._advance()

    def disable(self, slot: int, reason: str = AUTH_FAILED) -> None:
        self._disabled[slot] = reason
        self._advance()

    def retry_after(self) -> int:
        """Seconds until the earliest parked slot is usable again (0 when none is parked)."""
        now = self._clock()
        waits = [u - now for s, (u, _r) in self._parked.items() if s not in self._disabled and u > now]
        return max(1, math.ceil(min(waits))) if waits else 0

    def _count(self, reason: str) -> int:
        now = self._clock()
        return sum(1 for s, (u, r) in self._parked.items() if r == reason and u > now and s not in self._disabled)

    def exhaustion(self) -> Tuple[str, int]:
        """Why pick() returned None -> (reason, retry_after_s). reason: not_configured | rate_limited | permission_denied | auth_failed."""
        if not self._slots:
            return "not_configured", 0
        if self._count(RATE_LIMITED):
            return RATE_LIMITED, self.retry_after()
        if self._count(PERMISSION_DENIED):
            return PERMISSION_DENIED, self.retry_after()
        return AUTH_FAILED, 0

    def summary(self) -> dict:
        """Counts only - never a key."""
        return {
            "slots": len(self._slots),
            "usable": self.usable_count(),
            "rate_limited": self._count(RATE_LIMITED),
            "permission_denied": self._count(PERMISSION_DENIED),
            "disabled": len(self._disabled),
        }
