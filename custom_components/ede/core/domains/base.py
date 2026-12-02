"""Domain extension protocol and validation issue contract."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from ..contracts import LogicalInputContract


class ValidationSeverity(StrEnum):
    """Severity for domain configuration validation."""

    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """Stable validation result suitable for configuration previews."""

    code: str
    path: str
    message: str
    severity: ValidationSeverity = ValidationSeverity.ERROR


class DomainModule(Protocol):
    """Portable extension point for independently testable decision domains."""

    @property
    def domain(self) -> str:
        """Return the stable lower-case domain identifier."""

    @property
    def version(self) -> int:
        """Return the domain contract version."""

    def default_contracts(self) -> tuple[LogicalInputContract, ...]:
        """Return optional inert logical-input templates."""

    def validate_settings(self, settings: object) -> tuple[ValidationIssue, ...]:
        """Validate domain settings without activating them."""
