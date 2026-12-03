# ADR 0004: Publish resolved logical inputs

Accepted for Milestone B, 2026-12-03.

The portable source manager resolves each logical input against a named eligibility profile.
Rules and publication use that same interface. Publication defaults to enabled for compatible
scalar inputs, independent of decision rules and domain activation. The `custom` namespace
supports standalone inputs without any decision domain configured.

An adapter-side descriptor translates the logical contract into a read-only Home Assistant
sensor or binary sensor. It holds the suggested identifier and metadata. The future adapter
supplies a stable configuration-instance ID and uses the registry to retain user renames.
Source selection, normalisation and expiry belong to the core.

The adapter schedules the manager's next expiry and cancels scheduled work on unload. Only
fresh upstream reports or independently verified timestamps provide observation evidence.
Cached startup state and replay of the same provider timestamp cannot refresh that evidence.

Cumulative, resettable and session values can be displayed as raw resolved levels. They have
no state class and must not feed accumulated-energy statistics until a continuity mechanism
can verify counter boundaries, resets and replacement baselines.

Milestone E implements registry and timer wiring. Milestone F adds editing and previews.
Milestone G validates dashboards, automation selectors, Recorder and statistics in isolation.
