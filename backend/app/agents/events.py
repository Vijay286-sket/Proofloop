"""Thread-safe, ordered, finalize-once trace event collector."""

import threading
from datetime import UTC, datetime
from typing import Any

from app.agents.contracts import AdapterEvent, EventType, freeze_payload_value
from app.agents.redaction import sanitize_trace_payload


class EventCollector:
    """Thread-safe collector guaranteeing unique sequence numbers and post-finalize safety."""

    def __init__(self, *, source_framework: str, max_payload_bytes: int = 32768) -> None:
        self._source_framework = source_framework
        self._max_payload_bytes = max_payload_bytes
        self._lock = threading.Lock()
        self._events: list[AdapterEvent] = []
        self._sequence_no = 0
        self._finalized = False
        self._late_events_dropped = 0

    def record(
        self,
        event_type: EventType,
        payload: dict[str, Any] | None = None,
        *,
        actor: str | None = None,
    ) -> bool:
        """Record an event if not finalized; otherwise count and drop as a late event."""
        sanitized = sanitize_trace_payload(payload or {}, max_bytes=self._max_payload_bytes)
        observed_at = datetime.now(UTC)

        with self._lock:
            if self._finalized:
                self._late_events_dropped += 1
                return False

            self._sequence_no += 1
            self._events.append(
                AdapterEvent(
                    sequence_no=self._sequence_no,
                    event_type=event_type,
                    source_framework=self._source_framework,
                    payload=sanitized,
                    actor=actor[:100] if actor else None,
                    observed_at=observed_at,
                )
            )
            return True

    def finalize(self) -> tuple[list[AdapterEvent], int]:
        """Freeze the collector and return isolated, deeply immutable event snapshots."""
        with self._lock:
            self._finalized = True
            snapshot = [
                event.model_copy(update={"payload": freeze_payload_value(event.payload)})
                for event in self._events
            ]
            return snapshot, self._late_events_dropped

    @property
    def max_payload_bytes(self) -> int:
        """Return the serialized size above which a payload is replaced by a preview."""
        return self._max_payload_bytes

    @property
    def late_events_dropped(self) -> int:
        """Return the number of late events rejected after finalization."""
        with self._lock:
            return self._late_events_dropped
