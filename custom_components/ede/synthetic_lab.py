"""A deterministic two-source sandbox trial with no Home Assistant state or Recorder writes."""

from datetime import UTC, datetime, timedelta
from typing import Literal, TypedDict

from .core.configuration import load_configuration
from .core.normalization import SourceReport
from .core.observation import ObservationProvenance, ObservationStatus
from .core.source_manager import SourceManager

_INPUT = "custom.synthetic_lab_soc"
_SOURCES = ("primary", "backup")
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
_Mode = Literal["reporting", "frozen", "unavailable"]


class LabSource(TypedDict):
    source: str
    mode: _Mode
    reason: str
    observed_at: str


class LabStatus(TypedDict):
    logical_input: str
    at: str
    active_source: str | None
    available: bool
    value: object
    reason: str
    sources: list[LabSource]


class SyntheticLab:
    """Exercise the normal selector using only generated observations and virtual time."""

    def __init__(self) -> None:
        self._clock = _EPOCH
        self._modes: dict[str, _Mode] = dict.fromkeys(_SOURCES, "reporting")
        self._timestamps: dict[str, datetime] = {}
        self._selector = SourceManager(
            load_configuration(
                {
                    "schema_version": 1,
                    "revision": "synthetic-lab",
                    "logical_inputs": [
                        {
                            "identifier": _INPUT,
                            "display_name": "Synthetic lab SOC",
                            "domain": "custom",
                            "data_type": "number",
                            "unit": "%",
                            "measurement_semantics": "battery_soc",
                            "measurement_scope": "synthetic lab battery",
                            "freshness_seconds": 10,
                        }
                    ],
                    "source_mappings": [
                        {
                            "identifier": f"lab.{source}",
                            "logical_input_id": _INPUT,
                            "physical_source_id": f"lab.{source}",
                            "integration_domain": "sensor",
                            "entity_id": f"sensor.synthetic_lab_{source}",
                            "data_type": "number",
                            "source_unit": "%",
                            "measurement_boundary": "synthetic lab battery",
                            "semantically_verified": True,
                            "priority": rank,
                            "freshness_seconds": 10,
                            "recovery_observations": 1,
                        }
                        for rank, source in enumerate(_SOURCES)
                    ],
                }
            )
        )
        self._report()

    def _report(self) -> None:
        for source, mode in self._modes.items():
            if mode == "frozen":
                continue
            available = mode == "reporting"
            self._selector.ingest(
                f"lab.{source}",
                SourceReport(
                    64 if available else None,
                    "%",
                    self._clock,
                    observed_at=self._clock if available else None,
                    status=(
                        ObservationStatus.AVAILABLE if available else ObservationStatus.UNAVAILABLE
                    ),
                    provenance=ObservationProvenance.SYNTHETIC,
                ),
            )
            if available:
                self._timestamps[source] = self._clock

    def apply(self, action: str, source: str = "") -> LabStatus:
        if action != "status":
            if action == "restore_all":
                self._modes = dict.fromkeys(_SOURCES, "reporting")
            elif action in ("freeze", "unavailable", "restore") and source in self._modes:
                if action == "freeze" and self._modes[source] == "unavailable":
                    raise ValueError("Restore the source before freezing it")
                modes: dict[str, _Mode] = {
                    "freeze": "frozen",
                    "unavailable": "unavailable",
                    "restore": "reporting",
                }
                self._modes[source] = modes[action]
            elif action != "advance":
                raise ValueError("Unknown synthetic lab action or source")
            self._clock += timedelta(seconds=15 if action == "advance" else 1)
            self._report()
        result = self._selector.resolve(_INPUT, self._clock)
        return {
            "logical_input": _INPUT,
            "at": self._clock.isoformat(),
            "active_source": result.selected_source_id,
            "available": result.available,
            "value": result.value,
            "reason": result.reason.value,
            "sources": [
                {
                    "source": source,
                    "mode": self._modes[source],
                    "reason": eligibility.reason.value,
                    "observed_at": self._timestamps[source].isoformat(),
                }
                for source, eligibility in zip(_SOURCES, result.sources, strict=True)
            ],
        }
