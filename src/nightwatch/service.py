"""The Night Watch service: sessions, ordering, duplicates, errors.

The grader does not deliver a night in order (Problem Statement 6, 8.4):

* every event is placed by seq; an event ahead of the night waits for the
  missing earlier ones, up to config.gap_timeout_ms (and never past the
  8-second request budget), then the night gives up the gap and moves on;
* a duplicate (same seq, same payload) gets exactly the first answer, even
  if the rules changed since; a concurrent duplicate waits for that answer;
* the same seq with a different payload is 409 PAYLOAD_MISMATCH;
* an event whose seq the night already gave up is 409 STALE_SEQ;
* a 400 changes nothing and does not take its seq's turn; a 422 does.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from .features import MONEY_OUT
from .night import ApiError, Night
from .validation import validate

MAX_WAIT_S = 7.0  # the grader allows 8 s per request


class _Slot:
    """Ordering state of one night."""

    def __init__(self, night: Night, first_seq: int) -> None:
        self.night = night
        self.cond = threading.Condition()
        self.next_seq = first_seq
        self.done: dict[int, tuple[str, int, dict]] = {}
        self.pending: dict[int, str] = {}


class NightWatchService:
    """Keeps the state of every night and decides every event."""

    def __init__(self) -> None:
        self._slots: dict[str, _Slot] = {}
        self._lock = threading.Lock()

    @property
    def _nights(self) -> dict[str, Night]:
        """session_id -> Night (for tests and debugging)."""
        return {sid: slot.night for sid, slot in self._slots.items()}

    @property
    def session_count(self) -> int:
        return len(self._slots)

    def decide(self, raw_event: Any) -> tuple[int, dict]:
        """Handle one event and return (http status, body)."""
        try:
            event = validate(raw_event)
        except ApiError as error:
            return error.status, {"error": error.code}

        session_id, seq, etype = event["session_id"], event["seq"], event["type"]
        with self._lock:
            slot = self._slots.get(session_id)
            if slot is None:
                if etype != "SESSION_START":
                    return 400, {"error": "UNKNOWN_SESSION"}
                slot = _Slot(Night(session_id), seq)
                self._slots[session_id] = slot

        try:
            return self._ordered(slot, event, seq)
        except ApiError as error:
            return error.status, {"error": error.code}

    # ------------------------------------------------------------------

    def _ordered(self, slot: _Slot, event: dict, seq: int) -> tuple[int, dict]:
        canonical = json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        night = slot.night
        arrived = time.monotonic()
        with slot.cond:
            # Duplicates, mismatches and stale seqs.
            while True:
                if seq in slot.done:
                    first, status, body = slot.done[seq]
                    if first != canonical:
                        raise ApiError(409, "PAYLOAD_MISMATCH")
                    return status, body
                if seq in slot.pending:
                    if slot.pending[seq] != canonical:
                        raise ApiError(409, "PAYLOAD_MISMATCH")
                    # A concurrent duplicate: wait for the first answer.
                    if not slot.cond.wait(timeout=MAX_WAIT_S):
                        raise ApiError(409, "STALE_SEQ")
                    continue
                if seq < slot.next_seq:
                    raise ApiError(409, "STALE_SEQ")
                break

            if night.started:
                self._check_account(night, event)

            # Wait for the earlier seqs, up to the gap timeout.
            slot.pending[seq] = canonical
            try:
                deadline = arrived + min(night.gap_timeout_s, MAX_WAIT_S)
                while slot.next_seq < seq:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        # Give the gap up: jump to the lowest seq that is here.
                        lowest = min(p for p in slot.pending if p >= slot.next_seq)
                        if lowest > slot.next_seq:
                            slot.next_seq = lowest
                            slot.cond.notify_all()
                        if slot.next_seq < seq:
                            slot.cond.wait(timeout=0.05)
                        continue
                    slot.cond.wait(timeout=remaining)

                if not night.started and event["type"] != "SESSION_START":
                    raise ApiError(400, "UNKNOWN_SESSION")
                self._check_account(night, event)
                status, body = night.process(event)
            finally:
                slot.pending.pop(seq, None)
                slot.cond.notify_all()

            slot.done[seq] = (canonical, status, body)
            slot.next_seq = max(slot.next_seq, seq + 1)
            slot.cond.notify_all()
            return status, body

    @staticmethod
    def _check_account(night: Night, event: dict) -> None:
        """UNKNOWN_ACCOUNT: the account is not one of the night's accounts."""
        if event["type"] not in MONEY_OUT and event["type"] not in ("SALARY_CREDIT", "REMITTANCE_IN"):
            return
        if event.get("account_id") not in night.accounts:
            raise ApiError(400, "UNKNOWN_ACCOUNT")
        if event["type"] == "TRANSFER" and event.get("rail") == "INTERNAL":
            target = (event.get("counterparty") or {}).get("account_id")
            if target not in night.accounts:
                raise ApiError(400, "UNKNOWN_ACCOUNT")


def parse_body(raw: bytes) -> Any:
    """Parse the request body. Malformed JSON is a 400 MALFORMED_JSON."""
    if not raw:
        raise ApiError(400, "MALFORMED_JSON")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "MALFORMED_JSON") from None
