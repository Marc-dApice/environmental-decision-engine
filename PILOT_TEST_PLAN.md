# Owner-operated household monitoring pilot

Begin after separate approval and managed installation acceptance. Use a non-critical outdoor
temperature input. A local sensor and regional estimate qualify as alternatives only if their
scope and accuracy are acceptable for that use. Record meaningful differences up front.

| Stage | Expected evidence |
| --- | --- |
| Backup and install | Back up Core and registries, install the selected alpha through Marketplace, then start an empty EDE instance. |
| First input | Map the preferred source. Check units, generated ID and `ede_source`; add an ordinary read-only dashboard card. |
| Redundancy | Map the alternative with the same semantics, lower precedence and appropriate freshness. Record cadence, recovery count and shared dependencies. |
| Observe | Confirm normal reporting, sample counts and coverage. Identify any unmanaged setup gaps or unavailable poll evidence. |
| Local primary fault | Start an isolated EDE trial for the primary. Verify fallback and labelled test incidents. Check that the trial leaves normal entities and history independent. |
| Recovery | Cancel or let the trial expire. Use the isolated harness to prove automatic failback after distinct fresh reports. Check for a single incident/recovery sequence. |
| All inputs unavailable | Exercise simultaneous synthetic loss and invalid data in the isolated harness. Verify unavailable state, redacted reports and retained genuine evidence. |
| Notifications | Verify the local event; if approved for the pilot, enable persistent notifications and confirm receipt in the HA interface. |
| Restart and update | Verify continuity after a Core restart. After another approved release, use Marketplace to update and rehearse compatible rollback. |

## Actual outage request template

Record the exact source/integration, owner and time window, dependent consumers, maximum
duration, expected fallback and impact, restoration steps, abort conditions and how recovery
will be verified. Abort if an unrelated input is affected, a required fallback fails, or the
test approaches its time limit. Obtain separate explicit approval. Leave energy, charger,
battery and climate systems outside the initial tests.
