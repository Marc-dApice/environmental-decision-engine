"""Environmental Decision Engine Home Assistant adapter package.

The native adapter is intentionally not implemented during Milestone A. The portable engine is
available from :mod:`custom_components.ede.core` and does not import Home Assistant.
"""

from .core.version import CORE_CONTRACT_VERSION, EDE_VERSION

__all__ = ["CORE_CONTRACT_VERSION", "EDE_VERSION"]
