"""Thread-safe admission and shutdown state for a single backend."""
from __future__ import annotations

import secrets
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from threading import Condition, Event, RLock
from time import monotonic

from desktop.contracts import ContractError, Failure, LifecycleState, OperationSummary


class _Operation:
    def __init__(self, owner: _Lifecycle, summary: OperationSummary) -> None:
        self._owner = owner
        self._summary = summary
        self._cancel = Event()
        self._closed = False

    @property
    def operation_id(self) -> str:
        return self._summary.operation_id

    @property
    def cancel_event(self) -> Event:
        return self._cancel

    def enter_publication(self) -> None:
        with self._owner._condition:
            if self._closed:
                raise RuntimeError("operation already closed")
            if self._cancel.is_set() or self._owner._state not in ("starting", "ready"):
                raise InterruptedError("operation cancelled before publication")
            self._summary = replace(self._summary, phase="publishing")
            self._owner._condition.notify_all()

    def set_progress(self, progress: str) -> None:
        with self._owner._condition:
            if self._closed:
                raise RuntimeError("operation already closed")
            self._summary = replace(self._summary, progress=progress)

    def close(self) -> None:
        with self._owner._condition:
            if not self._closed:
                self._closed = True
                del self._owner._operations[self.operation_id]
                self._owner._condition.notify_all()

    def __enter__(self) -> _Operation:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()


class _Lifecycle:
    def __init__(self) -> None:
        self._condition = Condition(RLock())
        self._state: LifecycleState = "starting"
        self._failure: Failure | None = None
        self._cancel = Event()
        self._operations: dict[str, _Operation] = {}
        self._revision = 0
        self._writes = 0

    @property
    def cancel_event(self) -> Event:
        return self._cancel

    def state(self) -> LifecycleState:
        with self._condition:
            return self._state

    def failure(self) -> Failure | None:
        with self._condition:
            return self._failure

    def snapshot(self) -> tuple[LifecycleState, Failure | None, tuple[OperationSummary, ...]]:
        with self._condition:
            return self._state, self._failure, tuple(op._summary for op in self._operations.values())

    def admit(self, kind: str, detail: str = "", *, run_id: str | None = None) -> _Operation:
        with self._condition:
            if self._state not in ("starting", "ready"):
                raise ContractError("stopping", "Backend is stopping or has stopped")
            summary = OperationSummary(secrets.token_hex(16), kind, "staging", detail, run_id,
                                       datetime.now(UTC).isoformat(), "")
            operation = _Operation(self, summary)
            self._operations[summary.operation_id] = operation
            return operation

    def revision(self) -> int:
        with self._condition:
            return self._revision

    def changed(self) -> int:
        """Receipt for a completed HTTP mutation, scoped to this process instance."""
        with self._condition:
            self._revision += 1
            return self._revision

    @contextmanager
    def write_request(self, writing: bool):
        """Keep handoff from racing a browser write, including streamed uploads."""
        if not writing:
            yield
            return
        with self._condition:
            if self._state not in ("starting", "ready"):
                raise ContractError("stopping", "Backend is stopping or has stopped")
            self._writes += 1
        try:
            yield
        finally:
            with self._condition:
                self._writes -= 1
                self._condition.notify_all()

    @contextmanager
    def guard_revision(self, expected: object):
        """Serialize the final save check and handoff against write admission.

        The caller may prepare an updater while holding this guard, then request
        stop. A failed preparation releases the guard and leaves writes available.
        """
        with self._condition:
            if not isinstance(expected, int) or isinstance(expected, bool) or expected != self._revision:
                raise ContractError("invalid_request", "Saved work changed in another window. Refresh FSNE before continuing.")
            if self._writes:
                raise ContractError("active_work", "A save or upload is still in progress. Wait for it to finish before continuing.")
            yield

    def operations(self) -> tuple[OperationSummary, ...]:
        with self._condition:
            return tuple(op._summary for op in self._operations.values())

    def ready(self) -> None:
        with self._condition:
            if self._state != "starting":
                raise ContractError("stopping", "Backend cannot become ready after stopping")
            self._state = "ready"

    def cancel_staging(self, *, kind: str, run_id: str | None = None) -> None:
        with self._condition:
            for op in self._operations.values():
                if (
                    op._summary.kind == kind
                    and op._summary.phase == "staging"
                    and (run_id is None or op._summary.run_id == run_id)
                ):
                    op._cancel.set()

    def wait_staging_drained(self, *, kind: str, run_id: str | None = None, timeout: float = 5.0) -> bool:
        """Wait until matching staging operations leave the staging phase or exit."""
        deadline = monotonic() + timeout
        with self._condition:
            while True:
                active = any(
                    op._summary.kind == kind
                    and op._summary.phase == "staging"
                    and (run_id is None or op._summary.run_id == run_id)
                    for op in self._operations.values()
                )
                if not active:
                    return True
                remaining = deadline - monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)

    def request_stop(self, *, confirm_active: bool = False) -> bool:
        with self._condition:
            if self._state not in ("starting", "ready"):
                return False
            if self._operations and not confirm_active:
                raise ContractError("active_work", "Active work requires confirmation")
            self._state = "stopping"
            self._cancel.set()
            for op in self._operations.values():
                if op._summary.phase == "staging":
                    op._cancel.set()
            self._condition.notify_all()
            return True

    def fail_startup(self, failure: Failure) -> None:
        with self._condition:
            if self._state == "starting":
                self._failure = failure
                self._state = "failed"
                self._cancel.set()
                for op in self._operations.values():
                    if op._summary.phase == "staging":
                        op._cancel.set()
                self._condition.notify_all()

    def stopped(self) -> None:
        with self._condition:
            if self._state != "stopping" or self._operations:
                raise RuntimeError("stopped requires stopping and drained operations")
            self._state = "stopped"
            self._condition.notify_all()

    def wait_drained(self, timeout: float | None) -> bool:
        deadline = None if timeout is None else monotonic() + max(timeout, 0)
        with self._condition:
            while self._operations:
                remaining = None if deadline is None else deadline - monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._condition.wait(remaining)
            return True


def create_lifecycle() -> _Lifecycle:
    return _Lifecycle()
