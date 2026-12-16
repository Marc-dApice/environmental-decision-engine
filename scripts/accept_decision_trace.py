"""Exercise the Decision trace tab in isolated Chromium using synthetic snapshots."""

import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

PANEL = Path(__file__).resolve().parents[1] / "custom_components/ede/frontend/ede-panel.js"
FIXTURE = """
const documentSnapshot = {
  revision: "synthetic",
  registered_inputs: [
    {identifier: "fan", display_name: "Fan mode", entity_id: "climate.synthetic",
      entity_attribute: "fan_mode"},
    {identifier: "state", entity_id: "climate.synthetic"},
  ],
  source_mappings: [
    {identifier: "fan.primary", logical_input_id: "synthetic.fan", physical_source_id: "fan",
      registered_input_id: "fan", priority: 10, freshness_seconds: 60},
    {identifier: "fan.backup", logical_input_id: "synthetic.fan", physical_source_id: "backup",
      registered_input_id: "state", priority: 20, freshness_seconds: 120},
    {identifier: "mode.primary", logical_input_id: "synthetic.mode", physical_source_id: "mode",
      registered_input_id: "state", priority: 10, freshness_seconds: 60},
  ],
};
window.fixtureRequests = [];
window.fixtureSource = "fan";
const panel = document.createElement("ede-monitoring-panel");
document.body.append(panel);
panel.panel = {config: {entry_id: "synthetic"}};
panel.hass = {callWS: async ({operation}) => {
  window.fixtureRequests.push(operation);
  if (operation === "export") return {document: documentSnapshot};
  if (operation !== "status") throw Error("Trace attempted a write");
  return {
    revision: "synthetic",
    entities: [
      {name: "Fan output", logical_input: "synthetic.fan", owner: "source_manager",
        state: {available: true, value: "low"}},
      {name: "Mode output", logical_input: "synthetic.mode", owner: "source_manager",
        state: {available: true, value: false}},
    ],
    inputs: [{logical_input: "synthetic.fan", selected: window.fixtureSource, reason: "synthetic"}],
    sources: [{mapping: "fan.primary", health: "healthy",
      last_observation: "2026-01-01T00:00:00+00:00"}],
  };
}};
"""


async def main() -> None:
    """Verify real rendering and interaction at desktop and mobile widths."""
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        for width, expected_columns in ((1260, 3), (390, 1)):
            page = await browser.new_page(viewport={"width": width, "height": 844})
            page.set_default_timeout(7000)
            await page.route("**/*", lambda route: route.abort())
            await page.route(
                "http://ede-fixture.test/",
                lambda route: route.fulfill(
                    content_type="text/html", body="<style>body{margin:0}</style>"
                ),
            )
            errors: list[str] = []
            page.on("pageerror", lambda error, page_errors=errors: page_errors.append(str(error)))
            await page.goto("http://ede-fixture.test/")
            await page.add_script_tag(path=PANEL)
            await page.evaluate(FIXTURE)
            await page.get_by_role("button", name="Decision trace", exact=True).click()
            graph = page.locator(".trace-diagram")
            await graph.get_by_text("Attribute: fan_mode", exact=False).wait_for()
            await graph.locator(".trace-selected").get_by_text("Primary mapping").wait_for()
            branch = graph.locator(".trace-branches li").first
            assert (
                await branch.evaluate(
                    "node => getComputedStyle(node).gridTemplateColumns.trim().split(/\\s+/).length"
                )
                == expected_columns
            )
            assert await graph.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
            await page.evaluate("window.fixtureSource = 'backup'")
            await page.get_by_role("button", name="Refresh", exact=True).click()
            await graph.locator(".trace-selected").get_by_text("Backup 1 mapping").wait_for()
            await page.get_by_role("combobox", name="Output").select_option("synthetic.mode")
            await graph.get_by_text("Value: false", exact=True).wait_for()
            await graph.get_by_text("No active source is recorded", exact=False).wait_for()
            assert not await graph.locator(".trace-selected").count()
            assert set(await page.evaluate("window.fixtureRequests")) == {"status", "export"}
            assert not errors, errors
            print(f"Verified trace layout and provenance at {width}px")
            await page.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
