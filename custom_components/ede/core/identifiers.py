"""Validation helpers for stable, user-visible identifiers."""

import re

from .errors import ContractError

_DOMAIN_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_DOTTED_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$")
_ENTITY_ID_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


def validate_domain(value: str, *, field: str = "domain") -> str:
    """Return a valid lower-case integration or decision domain."""
    if not _DOMAIN_RE.fullmatch(value):
        raise ContractError(f"{field} must be a lower-case slug")
    return value


def validate_dotted_identifier(value: str, *, field: str = "identifier") -> str:
    """Return a stable lower-case dotted identifier."""
    if not _DOTTED_IDENTIFIER_RE.fullmatch(value):
        raise ContractError(f"{field} must be a lower-case dotted identifier")
    return value


def validate_logical_identifier(value: str, domain: str) -> str:
    """Validate that a logical input identifier is rooted in its declared domain."""
    validate_dotted_identifier(value, field="logical input identifier")
    validate_domain(domain)
    if value.split(".", 1)[0] != domain:
        raise ContractError("logical input identifier must start with its declared domain")
    return value


def validate_entity_id(value: str) -> str:
    """Validate a Home Assistant-shaped entity reference without importing Home Assistant."""
    if not _ENTITY_ID_RE.fullmatch(value):
        raise ContractError("entity_id must be a lower-case Home Assistant entity ID")
    return value
