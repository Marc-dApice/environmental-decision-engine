# Supported versions baseline

## Development and acceptance targets

| Component | Baseline | Evidence status |
| --- | --- | --- |
| Home Assistant Core | **2026.12.0** primary, **2026.11.3** secondary | Core 2026.12.0 isolated D0 package fixture. Secondary tagged source reviewed |
| Python | Minimum **3.14.2** in both tagged `pyproject.toml` files, upstream development pin **3.14.10** | Portable suite ran on Windows Python 3.14.2 |
| Frontend | **20261125.4** for 2026.12.0, **20261028.8** for 2026.11.3 | Manifest pins verified and D0 panel rendered against the primary version |
| Supervisor / HA OS | **2026.11.0 / 18.5** | Household deployment context supplied by the owner. Neither is a dependency |
| HACS / Marketplace | `hacs.json` minimum **2026.12.0** | Local ZIP check. Managed download and listing validation are pending |

Reviewed tags were `7574142344f54a1d052918c7ecb7c5172f2a7dcb` and
`92da9f154079459b9e547126f9bd9fce726de16a`, respectively. Frontend source for the primary
picker was inspected at `088640642c8c27ea762641867c4ce07c1d01d5bd`. Core constrains
`aiohttp==3.14.5`, `orjson==3.13.0` and `probatio==0.13.0` at both tags. SQLAlchemy
changes from `2.0.54` to `2.1.9`. EDE has no runtime package dependency on any of these.

| Area | Source review and effect on EDE |
| --- | --- |
| Sensor and binary sensor platforms | The existing portable sensor/binary sensor type and metadata model still applies. Core sensor changes include sentinel use. EDE imports no native platform API until E. Timestamp metrics use aware datetimes in the projection. |
| Names and registry | Core/frontend use registry-based contextual names. The 2026.12 tag revises optional sentinel handling in entity and registry helpers. EDE supplies an owner-qualified default name and creation suggestion as separate fields. Registry unique ID is authoritative across renames. Avoid building names from `friendly_name` or repeating the device or integration name. |
| Visual picker | The tagged entity picker renders contextual entity names, has optional ID display and uses recognised filters such as device class. The code does not establish rendered ordering, registry rename behaviour or component search results. Exercise a dashboard, automation and rule picker with identically labelled Source and Rule outputs in E–G. |
| Config entries | Use a single config-flow reload path. Core 2026.12 enforces the incompatibility between reload-on-update flow helpers and config-entry update listeners. Check the runtime setup and unload return contracts for custom integrations on both targets. |
| Storage | Core `Store` resets delayed-write state when cleaning up a timer in 2026.12. EDE history uses stdlib SQLite. E should use supported HA storage for lightweight config/registry metadata and run dedicated history operations on one owned worker outside the event loop. |
| Reports and events | Both tags expose `async_track_state_report_event` for unchanged state and `async_track_state_change_event` for updates/removals. Use their per-entity keyed listeners and unload callbacks. Preserve `last_reported` and provider observation time as separate evidence, and handle restored states explicitly. The 2026.12 event bus adjusts sentinel handling for legacy direct listener arguments. |
| Diagnostics | Both tags provide the integration diagnostic boundary. Use the portable redacted export for EDE payloads. Cover registry metadata and native download separately. |
| Recorder and statistics | 2026.12 changes Recorder history/statistics and adds database usage features. Rolling EDE reliability and incident counts do not use native long-term statistics. Resolved cumulative levels remain ineligible for EDE totals. Isolated tests must still inspect writes, timestamps, native statistics and Energy selector behaviour. |
| Notification actions | `notify.send_message` remains the entity action. The 2026.12 tag changes notify schema keys to action argument enums. EDE emits a local event contract in E and leaves destination routing to explicit integration/automation configuration. |
| Custom frontend | 2026.12 removes the remaining Material Web Components list elements. The Marketplace also adds ZIP packaging for dashboard plugins. EDE is a single integration and ships no frontend asset here. Prefer supported selector, panel and dashboard APIs when building F. |

The compatibility review changes Milestone A's target metadata and Milestone B's default
entity naming convention. No deployed entity or configuration entry needs migration at this
stage. The new names and assurance metadata have static and synthetic verification.

Authoritative references reviewed:

- <https://contributors.home-assistant.io/marketplace/reference/repository-structure/>
- <https://contributors.home-assistant.io/marketplace/guides/releases/>
- <https://www.home-assistant.io/blog/2026/12/02/release-202612/>
- <https://www.home-assistant.io/changelogs/core-2026.12>
- <https://github.com/home-assistant/core/tree/2026.12.0>
- <https://github.com/home-assistant/core/tree/2026.11.3>
- <https://github.com/home-assistant/frontend/blob/20261125.4/src/components/entity/ha-entity-picker.ts>
- <https://contributors.home-assistant.io/core/entities/naming/>
- <https://contributors.home-assistant.io/blog/2026/05/07/config-entry-listener-together-with-reloading-methods/>
- <https://contributors.home-assistant.io/blog/2026/11/19/device-info-mapping/>
- <https://contributors.home-assistant.io/blog/2026/11/25/frontend-component-updates-2026.12/>
- <https://contributors.home-assistant.io/core/integrations/events/>
- <https://contributors.home-assistant.io/core/integrations/diagnostics/>
- <https://contributors.home-assistant.io/core/entities/notify/>
- <https://contributors.home-assistant.io/core/development/environment/>
- <https://contributors.home-assistant.io/core/integrations/manifest/>
- <https://contributors.home-assistant.io/core/integrations/config-flow/>
- <https://www.hacs.xyz/docs/publish/start/>
- <https://www.hacs.xyz/docs/publish/integration/>

