"""Portable, Home Assistant-independent Environmental Decision Engine core."""

from .configuration import DomainConfiguration, EDEConfiguration, load_configuration
from .contracts import (
    Criticality,
    DataType,
    ExpectedUpdateBehavior,
    LogicalInputContract,
    MissingDataPolicy,
    NumericBounds,
    SourceMapping,
    SourceSelectionPolicy,
)
from .observation import (
    Observation,
    ObservationProvenance,
    ObservationStatus,
    QualityClassification,
)
from .version import CONFIGURATION_SCHEMA_VERSION, CORE_CONTRACT_VERSION, EDE_VERSION

__all__ = [
    "CONFIGURATION_SCHEMA_VERSION",
    "CORE_CONTRACT_VERSION",
    "EDE_VERSION",
    "Criticality",
    "DataType",
    "DomainConfiguration",
    "EDEConfiguration",
    "ExpectedUpdateBehavior",
    "LogicalInputContract",
    "MissingDataPolicy",
    "NumericBounds",
    "Observation",
    "ObservationProvenance",
    "ObservationStatus",
    "QualityClassification",
    "SourceMapping",
    "SourceSelectionPolicy",
    "load_configuration",
]
