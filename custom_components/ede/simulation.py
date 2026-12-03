"""Bounded in-memory fault trials. This module cannot emit HA events or entity states."""

from dataclasses import replace
from datetime import datetime, timedelta
from enum import StrEnum

from .core.assurance import Assurance
from .core.configuration import EDEConfiguration
from .core.contracts import DataType
from .core.normalization import ReportIssue, SourceReport
from .core.observation import ObservationProvenance, ObservationStatus
from .core.reliability import Evidence


class Fault(StrEnum):
    UNAVAILABLE = "unavailable"
    STOPPED = "delivery_stopped"
    STALE = "stale"
    INVALID = "invalid_measurement"
    CATEGORY = "unexpected_category"
    CONFLICT = "contradictory_sources"


class Trial:
    """Isolate simulated selection, incidents and coverage from genuine measurements."""

    def __init__(
        self,
        document: EDEConfiguration,
        target: str,
        fault: Fault,
        started: datetime,
        seconds: int,
        recent: dict[str, tuple[SourceReport, Evidence]],
    ) -> None:
        mapping = next(
            (item for item in document.source_mappings if item.identifier == target), None
        )
        if mapping is None or not mapping.enabled or not 1 <= seconds <= 900:
            raise ValueError("Select an enabled source and an interval between 1 and 900 seconds")
        contract = next(
            item for item in document.logical_inputs if item.identifier == mapping.logical_input_id
        )
        if fault is Fault.CATEGORY and contract.data_type is not DataType.CATEGORICAL:
            raise ValueError("Unexpected-category simulation requires a categorical source")
        if fault is Fault.CONFLICT and (
            contract.data_type is not DataType.NUMBER
            or not any(
                item.enabled
                and item.logical_input_id == contract.identifier
                and item.identifier != target
                for item in document.source_mappings
            )
        ):
            raise ValueError("Conflict simulation requires alternative numeric sources")
        self.target = target
        self.fault = fault
        self.logical_id = contract.identifier
        self.started = started
        self.until = started + timedelta(seconds=seconds)
        self.events: list[dict[str, object]] = []
        self._unit = mapping.source_unit
        self._maximum_age = max(mapping.freshness, contract.freshness)
        self._conflict_offset = (contract.conflict_tolerance + 1.0) / abs(
            mapping.conversion_multiplier
        )
        self._monitor = Assurance.open(
            document,
            ":memory:",
            min((report.received_at for report, _ in recent.values()), default=started),
        )
        try:
            for key, (report, evidence) in sorted(
                recent.items(), key=lambda record: record[1][0].received_at
            ):
                self.observe(key, report, evidence)
            self._monitor.advance(started)
            if target not in recent and fault in (Fault.UNAVAILABLE, Fault.INVALID, Fault.CATEGORY):
                self.observe(
                    target, SourceReport(None, self._unit, started), Evidence.ENTITY_REPORT
                )
            self.advance(started)
        except Exception:
            self._monitor.close()
            raise

    def observe(self, key: str, report: SourceReport, evidence: Evidence) -> None:
        if key == self.target:
            if self.fault is Fault.STOPPED and report.received_at >= self.started:
                return
            report = self._transform(report)
        self._monitor.report(
            key, replace(report, provenance=ObservationProvenance.SYNTHETIC), evidence=evidence
        )

    def _transform(self, report: SourceReport) -> SourceReport:
        at = report.received_at
        match self.fault:
            case Fault.UNAVAILABLE:
                return SourceReport(None, self._unit, at, status=ObservationStatus.UNAVAILABLE)
            case Fault.STALE:
                return replace(report, observed_at=at - self._maximum_age - timedelta(seconds=1))
            case Fault.INVALID:
                return SourceReport(None, self._unit, at, boundary_issue=ReportIssue.INVALID_VALUE)
            case Fault.CATEGORY:
                return SourceReport("ede synthetic category", self._unit, at)
            case Fault.CONFLICT:
                try:
                    value = float(str(report.value)) + self._conflict_offset
                except ValueError:
                    return report
                return replace(report, value=value)
            case Fault.STOPPED:
                return report

    def advance(self, at: datetime) -> None:
        self._monitor.advance(at)
        for scope, event in self._monitor.incidents.pending(limit=64):
            self.events.append({**event.payload, "simulation": True})
            self._monitor.incidents.confirm_delivery(scope, event.event_id)
        self.events = self.events[-20:]

    def status(self) -> dict[str, object]:
        result = self._monitor.result(self.logical_id)
        return {
            "target": self.target,
            "fault": self.fault.value,
            "started": self.started.isoformat(),
            "until": self.until.isoformat(),
            "value": result.value,
            "preferred": result.preferred_source_id,
            "selected": result.selected_source_id,
            "reason": result.reason.value,
            "fallback": result.fallback_active,
            "events": list(self.events),
        }

    def close(self) -> None:
        self._monitor.close()
