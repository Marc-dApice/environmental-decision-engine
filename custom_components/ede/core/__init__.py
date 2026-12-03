"""Portable, Home Assistant-independent Environmental Decision Engine core."""

from .configuration import DomainConfiguration, EDEConfiguration, load_configuration
from .contracts import (
    ConflictPolicy,
    Criticality,
    DataType,
    EligibilityProfile,
    ExpectedUpdateBehavior,
    LogicalInputContract,
    MeasurementKind,
    MissingDataPolicy,
    NumericBounds,
    PublicationOptions,
    SourceMapping,
    SourceSelectionPolicy,
)
from .normalization import ReportIssue, SourceReport
from .observation import (
    Observation,
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)
from .source_manager import EligibilityReason, ResolvedInput, SelectionReason, SourceManager
from .version import CONFIGURATION_SCHEMA_VERSION, CORE_CONTRACT_VERSION, EDE_VERSION

__all__ = [
    "CONFIGURATION_SCHEMA_VERSION",
    "CORE_CONTRACT_VERSION",
    "EDE_VERSION",
    "ConflictPolicy",
    "Criticality",
    "DataType",
    "DomainConfiguration",
    "EDEConfiguration",
    "EligibilityProfile",
    "EligibilityReason",
    "ExpectedUpdateBehavior",
    "LogicalInputContract",
    "MeasurementKind",
    "MissingDataPolicy",
    "NumericBounds",
    "Observation",
    "ObservationProvenance",
    "ObservationStatus",
    "PublicationOptions",
    "QualityClassification",
    "ReportIssue",
    "ResolvedInput",
    "SelectionReason",
    "SourceManager",
    "SourceMapping",
    "SourceReport",
    "SourceSelectionPolicy",
    "load_configuration",
]
