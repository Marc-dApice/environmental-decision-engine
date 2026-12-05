# Proposed Home Assistant standards follow-up from EDE alpha.2

This is a separate handoff for the canonical Home Assistant development skill. It is not an EDE
release requirement, and this repository does not modify or publish the standards repository.

Verified EDE browser work suggests a general guideline: integrations with a complex, multi-step
system workflow should provide concise contextual in-product guidance at setup, in empty states
and at the point where the next action is required. Guidance should state the purpose, use plain
language, link directly to the next supported surface where practical and include a navigation
fallback. It should not turn every integration into a custom tutorial or duplicate ordinary
Home Assistant conventions.

For configurable dashboard cards, documentation should provide valid copy-ready YAML. Inline
`#` comments should identify tunable options, defaults, valid values or units and clearly marked
placeholder entities. This is documentation guidance, not a requirement to implement a visual
editor.
