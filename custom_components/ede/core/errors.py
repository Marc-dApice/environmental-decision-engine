"""Portable EDE exceptions."""


class EDEError(Exception):
    """Base class for portable EDE errors."""


class ContractError(EDEError, ValueError):
    """A typed public contract is internally inconsistent."""


class ConfigurationError(EDEError, ValueError):
    """Configuration failed structural or semantic validation."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


class DuplicateRegistrationError(EDEError, ValueError):
    """A stable identifier was registered more than once."""
