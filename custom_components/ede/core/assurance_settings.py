"""Configuration of portable assurance and optional publication."""

from dataclasses import dataclass
from datetime import timedelta


@dataclass(frozen=True, slots=True)
class AssuranceSettings:
    retention_days: int = 90
    max_records: int = 500_000
    maximum_gap: timedelta = timedelta(minutes=5)
    failure_threshold: int = 3
    published_sources: frozenset[str] = frozenset()
    published_inputs: frozenset[str] = frozenset()
    publish_incidents: bool = True
