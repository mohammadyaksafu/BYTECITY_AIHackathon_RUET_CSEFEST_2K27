"""Per-session state.

One session_id == one night. Nothing carries over between nights, and several
nights run concurrently, so every session owns its own state and its own lock.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class Account:
    """One A- account of the night."""

    account_id: str
    customer_id: str
    balance: int
    frozen: bool = False

    #: Amounts reserved by HOLDs that are still open (not yet resolved).
    reserved: int = 0

    @property
    def available(self) -> int:
        """What the customer could still spend.

        The available balance is what is left after every approved debit, every
        reserved hold and every credit so far (Problem Statement 10.1).
        """
        return self.balance - self.reserved


@dataclass
class Hold:
    """A HOLD that is waiting for an analyst."""

    seq: int
    account_id: str
    amount: int
    hour: int
    ts: datetime
    open: bool = True
    #: Set once an analyst resolves it (FRAUD -> released, LEGIT -> captured).
    verdict: str | None = None
    #: The event payload, needed to credit an INTERNAL receiver on LEGIT.
    event: dict[str, Any] = field(default_factory=dict)


@dataclass
class HistoryEvent:
    """One processed event, kept so features can read the night.

    Rule Language 1.6 item 1: history is every valid, non-duplicate event
    already processed in this night, in seq order, whatever decision it got.
    """

    seq: int
    type: str
    ts: datetime
    event: dict[str, Any]
    decision: str | None = None


@dataclass
class Session:
    """All state for one night."""

    session_id: str

    #: Set by SESSION_START.
    started: bool = False
    config: dict[str, Any] = field(default_factory=dict)
    accounts: dict[str, Account] = field(default_factory=dict)
    hold_capacity_per_hour: int = 0
    gap_timeout_ms: int = 1500

    #: The ruleset currently in force (None until SESSION_START succeeds).
    ruleset: dict[str, Any] | None = None
    #: Compiled form of `ruleset`: list of compiled rules, sorted by (priority, id).
    compiled_rules: list[dict[str, Any]] = field(default_factory=list)

    #: Processed events, in seq order.
    history: list[HistoryEvent] = field(default_factory=list)
    history_by_seq: dict[int, HistoryEvent] = field(default_factory=dict)

    #: The response we gave for each seq, replayed verbatim for duplicates.
    responses: dict[int, dict[str, Any]] = field(default_factory=dict)
    #: The raw payload we stored for each seq, to detect PAYLOAD_MISMATCH.
    payloads: dict[int, str] = field(default_factory=dict)

    #: The next seq we expect to process.
    next_seq: int = 1
    #: Out-of-order arrivals waiting for their turn.
    buffer: dict[int, dict[str, Any]] = field(default_factory=dict)

    #: Open holds, keyed by the seq of the held event.
    holds: dict[int, Hold] = field(default_factory=dict)
    #: Final HOLDs per Dhaka hour -> count. Capacity never comes back in the hour.
    holds_by_hour: dict[int, int] = field(default_factory=dict)

    #: Payee account_ids confirmed as fraudsters by an analyst.
    fraud_payees: set[str] = field(default_factory=set)

    #: Serialises everything inside one night.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def account(self, account_id: str) -> Account | None:
        return self.accounts.get(account_id)

    def balance_of(self, account_id: str) -> int:
        acc = self.accounts.get(account_id)
        return acc.available if acc else 0

    def is_frozen(self, account_id: str) -> bool:
        acc = self.accounts.get(account_id)
        return bool(acc and acc.frozen)

    def hold_capacity_used(self, hour: int) -> int:
        return self.holds_by_hour.get(hour, 0)

    def reserve_capacity(self, hour: int) -> None:
        """Only *final* HOLDs use capacity (Problem Statement 10.3)."""
        self.holds_by_hour[hour] = self.holds_by_hour.get(hour, 0) + 1


class SessionStore:
    """All sessions of the service, keyed by session_id.

    Isolation is structural: a session's state is only ever reachable through
    its own Session object, and all of its mutations happen under its own lock.
    """

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._global_lock = asyncio.Lock()

    async def get(self, session_id: str) -> Session | None:
        async with self._global_lock:
            return self._sessions.get(session_id)

    async def get_or_create(self, session_id: str) -> Session:
        async with self._global_lock:
            session = self._sessions.get(session_id)
            if session is None:
                session = Session(session_id=session_id)
                self._sessions[session_id] = session
            return session

    async def remove(self, session_id: str) -> None:
        async with self._global_lock:
            self._sessions.pop(session_id, None)

    def count(self) -> int:
        return len(self._sessions)
