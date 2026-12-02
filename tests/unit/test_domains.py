"""Domain extension registry tests."""

from dataclasses import dataclass

import pytest

from custom_components.ede.core.contracts import LogicalInputContract
from custom_components.ede.core.domains import DomainRegistry, ValidationIssue
from custom_components.ede.core.errors import ContractError, DuplicateRegistrationError


@dataclass(frozen=True)
class _Domain:
    domain: str = "energy"
    version: int = 1

    def default_contracts(self) -> tuple[LogicalInputContract, ...]:
        return ()

    def validate_settings(self, settings: object) -> tuple[ValidationIssue, ...]:
        return ()


def test_domain_registry_is_deterministic() -> None:
    registry = DomainRegistry()
    registry.register(_Domain(domain="weather"))
    registry.register(_Domain(domain="energy"))
    assert "energy" in registry
    assert [module.domain for module in registry] == ["energy", "weather"]
    assert registry.get("energy").version == 1


def test_duplicate_unknown_and_invalid_domains_are_explicit() -> None:
    registry = DomainRegistry()
    registry.register(_Domain())
    with pytest.raises(DuplicateRegistrationError, match="already registered"):
        registry.register(_Domain())
    with pytest.raises(KeyError, match="unknown EDE domain"):
        registry.get("weather")
    with pytest.raises(ContractError, match="lower-case slug"):
        registry.register(_Domain(domain="Energy"))
    with pytest.raises(ContractError, match="at least one"):
        registry.register(_Domain(domain="weather", version=0))
