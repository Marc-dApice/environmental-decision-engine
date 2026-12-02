"""Portable EDE decision-domain extension points."""

from .base import DomainModule, ValidationIssue, ValidationSeverity
from .registry import DomainRegistry

__all__ = ["DomainModule", "DomainRegistry", "ValidationIssue", "ValidationSeverity"]
