from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Ticket:
    number: int
    label: str
    event_id: int | None = None
    registered: float = field(default_factory=time.monotonic)
    blocked: bool = False
    acquired: bool = False
    released: bool = False


class FairWriteGate:
    """A ticket-based writer lock so blocked write recovery order is deterministic."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._issued = 0
        self._next = 0
        self._held = False
        self._active_ticket: Ticket | None = None
        self._registered: dict[int, Ticket] = {}

    def register(self, label: str, event_id: int | None = None) -> Ticket:
        with self._condition:
            ticket = Ticket(number=self._issued, label=label, event_id=event_id)
            self._issued += 1
            self._registered[ticket.number] = ticket
            self._condition.notify_all()
            return ticket

    def acquire(self, ticket: Ticket) -> Ticket:
        with self._condition:
            while self._held or ticket.number != self._next:
                ticket.blocked = True
                self._condition.wait()
            ticket.blocked = False
            ticket.acquired = True
            self._held = True
            self._active_ticket = ticket
            return ticket

    def acquire_new(self, label: str, event_id: int | None = None) -> Ticket:
        ticket = self.register(label, event_id)
        return self.acquire(ticket)

    def release(self, ticket: Ticket) -> None:
        with self._condition:
            if not ticket.acquired:
                raise RuntimeError("cannot release a ticket that was not acquired")
            if self._active_ticket is not ticket:
                raise RuntimeError("ticket is not the active gate owner")
            ticket.acquired = False
            ticket.released = True
            self._held = False
            self._active_ticket = None
            self._next += 1
            self._registered.pop(ticket.number, None)
            self._condition.notify_all()

    def waiting_tickets(self) -> list[Ticket]:
        with self._condition:
            return [
                ticket
                for ticket in self._registered.values()
                if ticket.blocked and not ticket.acquired and not ticket.released
            ]

    def wait_until_blocked(self, tickets: list[Ticket], timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        with self._condition:
            while not all(ticket.blocked for ticket in tickets):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    blocked = [ticket.number for ticket in tickets if ticket.blocked]
                    raise TimeoutError(f"tickets did not block before timeout: blocked={blocked}")
                self._condition.wait(remaining)

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            return {
                "issued": self._issued,
                "next": self._next,
                "held": self._held,
                "active_ticket": self._active_ticket.number if self._active_ticket else None,
                "blocked": [
                    {
                        "ticket": ticket.number,
                        "label": ticket.label,
                        "event_id": ticket.event_id,
                    }
                    for ticket in self._registered.values()
                    if ticket.blocked
                ],
            }
