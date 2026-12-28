"""Render and exercise the calculation registration UI against an isolated mock API."""

import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

PANEL = Path(__file__).resolve().parents[1] / "custom_components/ede/frontend/ede-panel.js"
FIXTURE = r"""
let config={schema_version:1,revision:"synthetic",registered_inputs:[],source_mappings:[],rules:[],
  logical_inputs:[
    {identifier:"custom.soc",display_name:"Battery SOC",data_type:"number",unit:"%",
      measurement_semantics:"battery_state_of_charge",measurement_scope:"Synthetic home"},
    {identifier:"custom.discharge",display_name:"Discharge",data_type:"number",unit:"W",
      measurement_semantics:"battery_discharge_power",measurement_scope:"Synthetic home"},
    {identifier:"custom.unrelated",display_name:"Wrong scope",data_type:"number",unit:"W",
      measurement_semantics:"battery_discharge_power",measurement_scope:"Other house"}
  ]};
window.requests=[];
const panel=document.createElement("ede-monitoring-panel");document.body.append(panel);
panel.panel={config:{entry_id:"synthetic"}};
panel.hass={states:{},callWS:async request=>{
  const {operation,document}=request;
  window.requests.push(operation);
  if(operation==="export")return {document:structuredClone(config)};
  if(operation==="status")return {revision:config.revision,entities:[],inputs:[],
    sources:[],incidents:[],shadow_decisions:[]};
  if(operation==="preview"){
    window.preview=structuredClone(document);
    return {revision:"preview",added:[],removed:[],inputs:3,sources:0,
      entities:[],confirmation:"synthetic"};
  }
  if(operation==="activate"){
    if(request.confirmation!=="synthetic")throw Error("Missing confirmation");
    config={...structuredClone(document),revision:"saved"};return {revision:"saved"};
  }
  throw Error("Unexpected operation "+operation);
}};
"""


async def main() -> None:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        for width in (1200, 390):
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
            page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
            await page.goto("http://ede-fixture.test/")
            await page.add_script_tag(path=PANEL)
            await page.evaluate(FIXTURE)
            await page.get_by_role("button", name="Inputs", exact=True).click()
            await page.get_by_role("button", name="Add calculated input", exact=True).click()
            form = page.locator(".add-calculation")
            await form.get_by_label("Calculation name", exact=True).fill("Battery runtime")
            await form.get_by_label("Measurement scope (exact match)").fill("Synthetic home")
            await form.get_by_label("Measurement scope (exact match)").press("Tab")
            await form.get_by_label("battery state of charge", exact=False).select_option(
                "custom.soc"
            )
            draw = form.get_by_label("battery discharge power", exact=False)
            assert await draw.locator("option").count() == 2
            await draw.select_option("custom.discharge")
            await form.get_by_label("Usable battery capacity (kWh)").fill("10")
            await form.get_by_label("Reserve (%)").fill("20")
            await form.get_by_role("button", name="Preview calculation registration").click()
            await form.get_by_role("button", name="Register calculation", exact=True).wait_for()
            candidate = await page.evaluate("window.preview")
            assert candidate["registered_inputs"][0]["identifier"] == "ede_input.battery_runtime"
            assert candidate["calculated_inputs"][0]["inputs"] == {
                "soc": "custom.soc",
                "discharge": "custom.discharge",
            }
            assert candidate["calculated_inputs"][0]["parameters"] == {
                "capacity_kwh": 10,
                "reserve_percent": 20,
            }
            assert not candidate["source_mappings"]
            assert await form.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
            await form.get_by_role("button", name="Register calculation", exact=True).click()
            await page.get_by_text("Reusable calculations", exact=True).wait_for()
            assert await page.get_by_text("calculated.battery_runtime", exact=True).count() >= 1
            assert await page.evaluate("window.requests.includes('activate')")
            assert not errors, errors
            print(f"Verified calculation registration, compatible selection and save at {width}px")
            await page.close()
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
