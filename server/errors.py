"""User-correctable errors shared by the HTTP and run lifecycle boundaries."""

from __future__ import annotations


class RunError(Exception):
    """Shown verbatim in the application, with optional structured remediation guidance."""

    def __init__(self, message: str, *, guidance: dict | None = None) -> None:
        super().__init__(message)
        self.guidance = guidance
