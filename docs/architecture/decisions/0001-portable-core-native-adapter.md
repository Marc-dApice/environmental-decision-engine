# ADR 0001: Portable core with a native Home Assistant adapter

- Status: Accepted
- Date: 2026-12-02

## Context

EDE must be installable as one HACS/Marketplace custom integration while its decision logic
remains independently testable and reusable outside Home Assistant.

## Decision

Package the portable core inside `custom_components/ede/core/`. It may use the Python standard
library but must not import Home Assistant. The surrounding `custom_components/ede/` package is
the adapter and may depend on supported Home Assistant APIs. A static boundary test checks every
core import.

## Consequences

HACS can eventually install one self-contained integration. Core tests remain fast and synthetic.
Platform lifecycle and storage contracts cannot leak into domain logic. A separately deployed
service remains possible later without restructuring the core, but is not a runtime requirement.

