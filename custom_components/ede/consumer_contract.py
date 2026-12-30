"""Versioned portable public contract for separate application policy modules."""

from .core.consumer import CONSUMER_API_VERSION, ConsumerContract, ConsumerReading, ConsumerSnapshot
from .core.contracts import DataType, ScalarValue
from .core.errors import ConfigurationError
from .core.identifiers import validate_domain
from .core.rules import Arbitration, Outcome, ShadowDecision, arbitrate

__all__ = [
    "CONSUMER_API_VERSION",
    "Arbitration",
    "ConfigurationError",
    "ConsumerContract",
    "ConsumerReading",
    "ConsumerSnapshot",
    "DataType",
    "Outcome",
    "ScalarValue",
    "ShadowDecision",
    "arbitrate",
    "validate_domain",
]
