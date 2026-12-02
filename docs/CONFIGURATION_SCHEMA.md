# Configuration schema

The runtime schema is [config-v1.schema.json](../custom_components/ede/schemas/config-v1.schema.json).
The Python loader performs the same structural checks plus cross-reference and safety validation.

## Activation model

1. Parse untrusted JSON-compatible input.
2. Reject unknown fields, unsupported versions, non-finite numbers, invalid identifiers, and
   type violations.
3. Freeze nested settings to prevent post-validation mutation.
4. Validate duplicate IDs, domain/input references, source data types, semantic-verification
   gates, and EDE output feedback loops.
5. Return an immutable candidate snapshot. Milestone E persistence will atomically activate and
   retain revisions only after preview acceptance.

The loader performs no I/O and no activation. The synthetic example at
`examples/configuration.synthetic.json` is inert and demonstrates one input-number mapping. It is
not an active household policy.

## Current limits

- Rules must be empty until Milestone D defines the safe declarative condition grammar.
- Unit strings are preserved but dimensional conversion validation is not yet implemented.
- Entity existence and metadata checks belong to the future isolated Home Assistant adapter.
- Revision rollback storage and migrations belong to Milestone E.

