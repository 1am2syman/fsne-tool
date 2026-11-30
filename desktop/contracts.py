"""Shared stdlib-only interface types; implementations live in the owning modules.

See docs/app-wrapper/implementation/contract.md for wire encoding, ordering,
lifetimes and failure semantics. Importing this module performs no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import BinaryIO, Literal, Protocol, TypedDict

LifecycleState = Literal["starting", "ready", "stopping", "stopped", "failed"]
OperationPhase = Literal["staging", "publishing"]
LaunchMode = Literal["desktop", "server"]
ControlAction = Literal["status", "quit", "force_quit"]
StreamMode = Literal["inherit", "capture", "discard", "file"]
ErrorCode = Literal[
    "incompatible_protocol", "foreign_instance", "stale_instance", "stopping",
    "startup_failed", "active_work", "maintenance_locked", "bind_conflict",
    "lease_conflict", "provisioning_failed", "timeout", "invalid_request",
    "browser_unavailable", "force_refused", "unsupported_root", "internal_error",
]


class ContractError(Exception):
    """Expected boundary failure with an actionable, stable error code."""

    def __init__(self, code: ErrorCode, message: str, log_path: Path | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.log_path = log_path


@dataclass(frozen=True)
class RuntimeConfig:
    product_id: str
    install_id: str
    checkout: Path
    python: Path
    pythonw: Path
    state_dir: Path
    log_path: Path
    mode: LaunchMode
    host: str = "127.0.0.1"
    port: int = 8770
    app_path: str = "/fsne/"


@dataclass(frozen=True)
class DataRoots:
    runs: Path
    history: Path


RootSource = Literal["env", "settings", "default"]


@dataclass(frozen=True)
class ResolvedRoots:
    roots: DataRoots
    runs_source: RootSource
    history_source: RootSource
    seed_default_history: bool


@dataclass(frozen=True)
class OperationSummary:
    operation_id: str
    kind: str
    phase: OperationPhase
    detail: str
    run_id: str | None
    started_at: str
    progress: str


@dataclass(frozen=True)
class Failure:
    code: ErrorCode
    message: str
    log_path: Path | None = None


class Operation(Protocol):
    @property
    def operation_id(self) -> str: ...
    @property
    def cancel_event(self) -> Event: ...
    def enter_publication(self) -> None: ...
    def set_progress(self, progress: str) -> None: ...
    def close(self) -> None: ...
    def __enter__(self) -> Operation: ...
    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None: ...


class Lifecycle(Protocol):
    @property
    def cancel_event(self) -> Event: ...
    def state(self) -> LifecycleState: ...
    def failure(self) -> Failure | None: ...
    def snapshot(self) -> tuple[LifecycleState, Failure | None, tuple[OperationSummary, ...]]: ...
    def admit(self, kind: str, detail: str = "", *, run_id: str | None = None) -> Operation: ...
    def operations(self) -> tuple[OperationSummary, ...]: ...
    def ready(self) -> None: ...
    def request_stop(self, *, confirm_active: bool = False) -> bool: ...
    def fail_startup(self, failure: Failure) -> None: ...
    def stopped(self) -> None: ...
    def wait_drained(self, timeout: float | None) -> bool: ...


@dataclass(frozen=True)
class ChildSpec:
    argv: Sequence[str]
    cwd: Path
    env: Mapping[str, str]
    stdin: StreamMode = "discard"
    stdout: StreamMode = "discard"
    stderr: StreamMode = "discard"
    stdin_file: BinaryIO | None = None
    stdout_file: BinaryIO | None = None
    stderr_file: BinaryIO | None = None


@dataclass(frozen=True)
class ChildResult:
    returncode: int
    stdout: bytes | None = None
    stderr: bytes | None = None


class OwnedChild(Protocol):
    @property
    def pid(self) -> int: ...
    def wait(self, timeout: float | None = None) -> ChildResult: ...
    def cancel(self) -> None: ...
    def close(self) -> None: ...


class ChildOwner(Protocol):
    def start(self, spec: ChildSpec) -> OwnedChild: ...
    def run(self, spec: ChildSpec, *, timeout: float | None = None,
            cancel_event: Event | None = None) -> ChildResult: ...
    def cancel_all(self) -> None: ...
    def close(self) -> None: ...


class LeaseSet(Protocol):
    @property
    def roots(self) -> DataRoots: ...
    def prepare_replacement(self, roots: DataRoots) -> LeaseReplacement: ...
    def verify_roots(self) -> None: ...
    def close(self) -> None: ...


class LeaseReplacement(Protocol):
    def verify_roots(self) -> None: ...
    def commit(self) -> LeaseSet: ...
    def close(self) -> None: ...
    def __enter__(self) -> LeaseReplacement: ...
    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None: ...


class LockHandle(Protocol):
    def close(self) -> None: ...
    def __enter__(self) -> LockHandle: ...
    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None: ...


class InstanceLocks(Protocol):
    def maintenance_shared(self, timeout: float | None) -> LockHandle: ...
    def maintenance_exclusive(self, timeout: float | None) -> LockHandle: ...
    def startup(self, timeout: float | None) -> LockHandle: ...
    def provisioning(self, timeout: float | None) -> LockHandle: ...


class WireFailure(TypedDict):
    code: ErrorCode
    message: str
    log_path: str | None


class WireOperation(TypedDict):
    operation_id: str
    kind: str
    phase: OperationPhase
    detail: str
    run_id: str | None
    started_at: str
    progress: str


class ControlRequest(TypedDict):
    protocol: Literal[1]
    request_id: str
    product_id: str
    install_id: str
    instance_nonce: str
    action: ControlAction
    confirm_active: bool


class ControlResponse(TypedDict):
    protocol: Literal[1]
    request_id: str
    product_id: str
    install_id: str
    instance_nonce: str
    accepted: bool
    pid: int
    process_created: str
    state: LifecycleState
    endpoint: str | None
    operations: list[WireOperation]
    progress: str
    error: WireFailure | None


class ControlClient(Protocol):
    def request(self, request: ControlRequest, *, timeout: float) -> ControlResponse: ...


class ControlServer(Protocol):
    def start(self) -> None: ...
    def set_endpoint(self, endpoint: str) -> None: ...
    def set_progress(self, progress: str) -> None: ...
    def close(self) -> None: ...


class ForceTarget(Protocol):
    @property
    def pid(self) -> int: ...
    @property
    def process_created(self) -> str: ...
    @property
    def executable(self) -> Path: ...
    def terminate(self) -> None: ...
    def wait(self, timeout: float | None) -> bool: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class BrowserIdentity:
    executable: Path
    profile: str
    app_id: str


@dataclass(frozen=True)
class ShortcutSpec:
    target: Path
    arguments: tuple[str, ...]
    working_dir: Path
    icon: Path
    app_id: str


@dataclass(frozen=True)
class LiveInstance:
    pid: int
    process_created: str
    nonce: str
    endpoint: str | None


class BrowserAdapter(Protocol):
    def activate(self, instance: LiveInstance, identity: BrowserIdentity) -> bool: ...
    def open(self, url: str) -> BrowserIdentity: ...
    def shortcut_spec(self, config: RuntimeConfig, identity: BrowserIdentity) -> ShortcutSpec: ...
