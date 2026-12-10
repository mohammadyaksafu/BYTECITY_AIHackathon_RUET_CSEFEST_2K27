"""The delivery and ordering engine.

The grader does not deliver a night in order. It sends events out of order,
sends the same event twice, drops events, and sends a late copy of a dropped
event seconds later. This module turns that stream back into a night.

The rules (Problem Statement 6 and 8.4):

  * A duplicate is the same seq with the same payload. It gets *exactly* the
    response the first time gave, even if the rules have changed since.

  * The same seq with a different payload is 409 PAYLOAD_MISMATCH.

  * An event that arrives after the night has already moved past its seq
    without it is 409 STALE_SEQ. That is what happens to the late copy of a
    dropped event.

  * An event ahead of the night has to be answered within 8 seconds. The
    engine holds it for up to `config.gap_timeout_ms` waiting for the
    missing earlier event; if that event does not come, the gap is given up
    and the night moves on.

  * A 400 changes no state, is not stored, and does not take its seq's turn.
    A 422 *does* take its seq's turn.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from .compiler.facade import CompileError
from .compiler.parser import CompileError as RuleCompileError
from .keywords import MONEY_OUT_TYPES
from .pipeline import decide
from .store import Account, HistoryEvent, Session
from .validator import (
    ValidationError,
    check_account_known,
    validate_envelope,
)
from .verdicts import apply_verdict


# ---------------------------------------------------------------------------
# Errors the delivery engine raises
# ---------------------------------------------------------------------------


class DeliveryError(Exception):
    """An event that cannot be accepted. `code` is from Section 8.4."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------


class DeliveryEngine:
    """Turns a stream of deliveries into an ordered night.

    One engine serves every session; the state lives in the Session.
    """

    def __init__(self, compiler) -> None:
        #: The rule compiler (see compiler/facade.py).
        self.compiler = compiler
        #: The request deadline, in seconds. The grader gives 8 seconds.
        self.max_wait = 8.0
        #: How often to look at the buffer while waiting for a gap to fill.
        self.poll_interval = 0.02

    # -- the public entry point ------------------------------------------

    async def handle(
        self, session: Session, payload: Any
    ) -> tuple[int, dict[str, Any]]:
        """Handle one delivery.

        Returns (status, body). The body is the response JSON.
        """
        # A duplicate is answered before anything else is looked at, so a
        # duplicate of a rejected event is rejected the same way.
        async with session.lock:
            stored = self._check_duplicate(session, payload)
        if stored is not None:
            return stored

        # Validate. A 400 changes nothing and does not take the seq's turn.
        try:
            validated = validate_envelope(payload)
        except ValidationError as exc:
            raise DeliveryError(exc.code, exc.status) from exc

        if validated.session_id != session.session_id:
            raise DeliveryError("UNKNOWN_SESSION", 400)

        # A gap: the event is ahead of the night. Wait for the missing
        # earlier event - without holding the lock, so the missing event can
        # arrive and be processed while we wait.
        if validated.seq > session.next_seq:
            await self._wait_for_gap(session, validated.seq)

        # Now the night is ready to be advanced, under its lock.
        async with session.lock:
            # Between the first duplicate check and this lock another copy
            # of the same delivery may have been processed. Its answer is
            # the answer for this seq, so it is replayed here rather than
            # processed a second time.
            stored = self._check_duplicate(session, payload)
            if stored is not None:
                return stored

            # A seq the night has already moved past, without having
            # processed it, is stale.
            if validated.seq < session.next_seq:
                raise DeliveryError("STALE_SEQ", 409)

            return self._process(session, validated)

    # -- duplicates -------------------------------------------------------

    def _check_duplicate(
        self, session: Session, payload: Any
    ) -> tuple[int, dict[str, Any]] | None:
        """The stored answer for this seq, if it is a duplicate.

        Raises PAYLOAD_MISMATCH when the seq is known but the payload is not
        the one that was stored.
        """
        if not isinstance(payload, dict):
            return None
        seq = payload.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool):
            return None
        if seq not in session.responses:
            return None

        stored = session.payloads.get(seq)
        incoming = _canonical(payload)
        if stored is not None and stored != incoming:
            raise DeliveryError("PAYLOAD_MISMATCH", 409)

        return session.responses[seq]

    # -- the gap ----------------------------------------------------------

    async def _wait_for_gap(self, session: Session, target_seq: int) -> None:
        """Wait for a missing earlier event to turn up.

        The wait ends when the gap fills, when the session's gap timeout
        expires, or when the request deadline is close. A late copy of a
        dropped event arrives at least 4 s after the slot was given up, so
        once the gap is given up that copy is stale.
        """
        timeout_ms = session.gap_timeout_ms or 1500
        deadline = min(self.max_wait, timeout_ms / 1000.0)

        waited = 0.0
        while session.next_seq < target_seq and waited < deadline:
            await asyncio.sleep(self.poll_interval)
            waited += self.poll_interval

        # The gap is given up: the night moves past the missing seqs.
        if session.next_seq < target_seq:
            session.next_seq = target_seq

    # -- processing -------------------------------------------------------

    def _process(self, session: Session, validated) -> tuple[int, dict[str, Any]]:
        """Run one event through the night and store the answer."""
        payload = validated.payload
        seq = validated.seq
        ts = validated.ts
        event_type = validated.type

        if event_type == "SESSION_START":
            return self._handle_session_start(session, payload, seq, ts)

        # A money event for an account the night does not know.
        try:
            check_account_known(session, payload)
        except ValidationError as exc:
            raise DeliveryError(exc.code, exc.status) from exc

        if event_type == "RULES_UPDATE":
            return self._handle_rules_update(session, payload, seq, ts)

        if event_type == "ANALYST_VERDICT":
            response = apply_verdict(session, payload)
        else:
            response = decide(session, payload, ts)

        self._record(session, seq, payload, ts, response)
        return 200, response

    # -- SESSION_START ----------------------------------------------------

    def _handle_session_start(
        self, session: Session, payload: dict[str, Any], seq: int, ts: Any
    ) -> tuple[int, dict[str, Any]]:
        """Set the night up: config, accounts, and the first ruleset."""
        config = payload["config"]
        session.started = True
        session.config = config
        session.hold_capacity_per_hour = config.get("hold_capacity_per_hour", 0)
        session.gap_timeout_ms = config.get("gap_timeout_ms", 1500)

        session.accounts.clear()
        for account in config.get("accounts", []):
            session.accounts[account["account_id"]] = Account(
                account_id=account["account_id"],
                customer_id=account["customer_id"],
                balance=account["balance"],
            )

        # The first ruleset. If it cannot be compiled, the night exists with
        # its config and accounts but no rules (Rule Language 1.8).
        return self._install_ruleset(session, config.get("rules"), seq, ts, payload)

    # -- RULES_UPDATE -----------------------------------------------------

    def _handle_rules_update(
        self, session: Session, payload: dict[str, Any], seq: int, ts: Any
    ) -> tuple[int, dict[str, Any]]:
        """Replace the live ruleset.

        A ruleset that cannot be compiled leaves the previous one in force,
        but the event still takes its seq's turn (Rule Language 1.8).
        """
        return self._install_ruleset(session, payload.get("rules"), seq, ts, payload)

    def _install_ruleset(
        self,
        session: Session,
        ruleset: Any,
        seq: int,
        ts: Any,
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        """Compile and install a ruleset, or answer 422."""
        ack = {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        }

        try:
            compiled = self.compiler.compile_ruleset(ruleset)
        except (CompileError, RuleCompileError):
            # 422. The event still takes its seq's turn, and a duplicate of
            # it gets the same 422. The previous ruleset stays in force.
            body = {"error": "COMPILATION_FAILED"}
            session.responses[seq] = (422, body)
            session.payloads[seq] = _canonical(payload)
            if ts is not None:
                session.history.append(
                    HistoryEvent(
                        seq=seq,
                        type=payload["type"],
                        ts=ts,
                        event=payload,
                        decision=None,
                    )
                )
                session.history_by_seq[seq] = session.history[-1]
            session.next_seq = max(session.next_seq, seq + 1)
            return 422, body

        # The compiled rules carry the JSON parts of the rule: its priority
        # and whether it is enabled.
        by_id = {rule["id"]: rule for rule in ruleset.get("rules", [])}
        for rule in compiled:
            source = by_id.get(rule["id"], {})
            rule["priority"] = source.get("priority", 0)
            rule["enabled"] = source.get("enabled", True)

        session.ruleset = ruleset
        session.compiled_rules = compiled

        self._record_raw(session, seq, payload, ack, ts)
        return 200, ack

    # -- recording --------------------------------------------------------

    def _record(
        self,
        session: Session,
        seq: int,
        payload: dict[str, Any],
        ts: Any,
        response: dict[str, Any],
    ) -> None:
        """Store the answer and the event, and move the night on."""
        session.responses[seq] = (200, response)
        session.payloads[seq] = _canonical(payload)
        session.history.append(
            HistoryEvent(
                seq=seq,
                type=payload["type"],
                ts=ts,
                event=payload,
                decision=response.get("decision"),
            )
        )
        session.history_by_seq[seq] = session.history[-1]
        session.next_seq = max(session.next_seq, seq + 1)

    def _record_raw(
        self,
        session: Session,
        seq: int,
        payload: dict[str, Any],
        body: dict[str, Any],
        ts: Any = None,
    ) -> None:
        """Store an answer for an event that never reached the rule engine.

        SESSION_START and RULES_UPDATE are such events. They still belong to
        the night's history (Rule Language 1.6 item 1): history is every
        valid, non-duplicate event already processed in this night. No
        feature counts them - every feature filters on the event types of its
        own row - but the night is only whole if they are in it.
        """
        session.responses[seq] = (200, body)
        session.payloads[seq] = _canonical(payload)
        if ts is not None:
            session.history.append(
                HistoryEvent(
                    seq=seq,
                    type=payload["type"],
                    ts=ts,
                    event=payload,
                    decision=body.get("decision"),
                )
            )
            session.history_by_seq[seq] = session.history[-1]
        session.next_seq = max(session.next_seq, seq + 1)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _canonical(payload: Any) -> str:
    """A stable string for a payload, so two copies can be compared."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
