"""Domain extension registry."""

from collections.abc import Iterator

from ..errors import ContractError, DuplicateRegistrationError
from ..identifiers import validate_domain
from .base import DomainModule


class DomainRegistry:
    """Register domain modules by stable identifier."""

    def __init__(self) -> None:
        self._modules: dict[str, DomainModule] = {}

    def register(self, module: DomainModule) -> None:
        """Register a module once after validating its public identity."""
        domain = validate_domain(module.domain)
        if module.version < 1:
            raise ContractError("domain module version must be at least one")
        if domain in self._modules:
            raise DuplicateRegistrationError(f"domain already registered: {domain}")
        self._modules[domain] = module

    def get(self, domain: str) -> DomainModule:
        """Return a registered module or raise a stable lookup error."""
        validate_domain(domain)
        try:
            return self._modules[domain]
        except KeyError as err:
            raise KeyError(f"unknown EDE domain: {domain}") from err

    def __contains__(self, domain: object) -> bool:
        return isinstance(domain, str) and domain in self._modules

    def __iter__(self) -> Iterator[DomainModule]:
        for domain in sorted(self._modules):
            yield self._modules[domain]
