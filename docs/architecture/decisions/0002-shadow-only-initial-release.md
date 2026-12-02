# ADR 0002: Shadow-only initial release

- Status: Accepted
- Date: 2026-12-02

## Context

EDE must earn trust through observation, simulation, and explainable recommendations before any
physical execution is designed or authorised.

## Decision

The initial release may publish desired states, permissions, reasons, expiry, and synthetic
execution results. It must not include a production command dispatcher. Future execution is an
interface outside decision evaluation, with synthetic adapters used for tests.

## Consequences

A recommendation can never be presented as a confirmed device outcome. Attempted production
adapter registration will require a later architecture decision, explicit scope, separate tests,
owner approval, and per-capability physical validation.

