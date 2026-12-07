"""API-key pool: several keys per provider, used in slot order (1 first).

  * a rate-limited / quota-exhausted key (HTTP 429) pauses for a while (65 s, then 650 s, then ~1.8 h, capped), then is tried again;
  * a rejected key (401/403: invalid or revoked) is switched off for 24 h and is not retried until the key text changes;
  * outages, timeouts and bad requests are NOT key problems: nothing is paused for them;
  * the state is kept in a small file because every engine call is a new process; without a writable path it lives in memory only.

Only slot numbers and a short one-way fingerprint of each key are stored or reported - never the key.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

DISABLED_S = 24 * 3600


@dataclass(frozen=True)
class Slot:
    provider: str
    index: int      # 1-based slot number as configured (…_API_KEY_<index>)
    key: str        # the secret: used only to build the request header

    def __repr__(self) -> str:   # never print the secret by accident
        return f"Slot({self.provider}#{self.index})"


def fingerprint(key: str) -> str:
    return hashlib.sha256(("hqm-keypool:" + key).encode("utf-8")).hexdigest()[:12]


class KeyPool:
    def __init__(self, state_path: str = "", cooldown_s: float = 65.0, max_cooldown_s: float = 21600.0, clock: Callable[[], float] = time.time):
        self.path, self.base, self.cap, self.clock = state_path, cooldown_s, max_cooldown_s, clock
        self._mem: Dict[str, dict] = {}

    # ---- storage (best effort) ------------------------------------------------------------------
    def _read(self) -> Dict[str, dict]:
        if self.path:
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    doc = json.load(fh)
                if isinstance(doc, dict) and isinstance(doc.get("slots"), dict):
                    return {k: v for k, v in doc["slots"].items() if isinstance(v, dict)}
            except (OSError, ValueError):
                pass
        return dict(self._mem)

    def _update(self, name: str, entry: Optional[dict]) -> None:
        slots = self._read()          # re-read just before writing: another engine process may have changed other slots
        if entry is None:
            slots.pop(name, None)
        else:
            slots[name] = entry
        self._mem = dict(slots)
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = f"{self.path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"v": 1, "slots": slots}, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass                       # state is an optimisation; failing to save must never fail a job

    @staticmethod
    def _name(provider: str, index: int) -> str:
        return f"{provider}:{index}"

    def _entry(self, slot_name: str, key: str, state: Dict[str, dict]) -> dict:
        e = state.get(slot_name)
        if not e or e.get("fp") != fingerprint(key):     # a replaced key starts clean
            return {"fp": fingerprint(key), "fails": 0, "until": 0.0, "disabled": False}
        return e

    # ---- queries ----------------------------------------------------------------------------------
    def available(self, provider: str, keys: Sequence[Tuple[int, str]]) -> List[Slot]:
        state, now = self._read(), self.clock()
        out = []
        for idx, key in keys:
            e = self._entry(self._name(provider, idx), key, state)
            if float(e.get("until", 0)) <= now:
                out.append(Slot(provider, idx, key))
        return out

    def status(self, provider: str, keys: Sequence[Tuple[int, str]]) -> List[dict]:
        state, now = self._read(), self.clock()
        rows = []
        for idx, key in keys:
            e = self._entry(self._name(provider, idx), key, state)
            wait = max(0.0, float(e.get("until", 0)) - now)
            rows.append({"slot": idx, "state": "disabled" if e.get("disabled") and wait > 0 else "cooldown" if wait > 0 else "ready", "retry_in_s": round(wait)})
        return rows

    def next_retry_s(self, provider: str, keys: Sequence[Tuple[int, str]]) -> Optional[int]:
        waits = [r["retry_in_s"] for r in self.status(provider, keys) if r["state"] != "disabled"]
        return min(waits) if waits else None

    # ---- reports ----------------------------------------------------------------------------------
    def ok(self, slot: Slot) -> None:
        name, state = self._name(slot.provider, slot.index), self._read()
        e = state.get(name)
        if e and (e.get("fails") or e.get("until")):
            self._update(name, {"fp": fingerprint(slot.key), "fails": 0, "until": 0.0, "disabled": False})

    def rate_limited(self, slot: Slot) -> float:
        name = self._name(slot.provider, slot.index)
        e = dict(self._entry(name, slot.key, self._read()))
        fails = int(e.get("fails", 0)) + 1
        wait = min(self.cap, self.base * (10 ** min(fails - 1, 6)))
        self._update(name, {"fp": fingerprint(slot.key), "fails": fails, "until": self.clock() + wait, "disabled": False})
        return wait

    def auth_failed(self, slot: Slot) -> None:
        name = self._name(slot.provider, slot.index)
        e = dict(self._entry(name, slot.key, self._read()))
        self._update(name, {"fp": fingerprint(slot.key), "fails": int(e.get("fails", 0)) + 1, "until": self.clock() + DISABLED_S, "disabled": True})
