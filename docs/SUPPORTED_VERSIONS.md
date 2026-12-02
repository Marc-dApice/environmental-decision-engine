# Supported versions baseline

## Foundation target

| Component | Baseline | Evidence status |
| --- | --- | --- |
| Python | 3.14.2 | Local virtual environment verified |
| Home Assistant Core | 2026.11.3 | Selected stable target; isolated runtime not yet verified |
| Home Assistant frontend | Version bundled with Core 2026.11.3 | Not yet browser-tested |
| HACS / Home Assistant Marketplace | Current published integration repository requirements as reviewed 2026-12-02 | Structure prepared; validation not yet run |
| Operating system | Windows development host | Pure engine tests verified; production HA not accessed |

Home Assistant 2026.12 was still pre-release/unconfirmed at the time this baseline was recorded.
EDE makes no compatibility claim for it. The baseline should be reconsidered when Milestone E
begins, then tested rather than raised by assumption.

Authoritative references reviewed:

- <https://www.home-assistant.io/blog/2026/11/04/release-202611/>
- <https://github.com/home-assistant/core/releases/tag/2026.11.3>
- <https://contributors.home-assistant.io/core/development/environment/>
- <https://contributors.home-assistant.io/core/integrations/manifest/>
- <https://contributors.home-assistant.io/core/integrations/config-flow/>
- <https://www.hacs.xyz/docs/publish/start/>
- <https://www.hacs.xyz/docs/publish/integration/>

