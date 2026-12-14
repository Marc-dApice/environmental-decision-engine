const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname,
  "../../custom_components/ede/frontend/ede-panel.js"), "utf8");
const sandbox = {HTMLElement: class {}, customElements: {get() {}, define() {}}};
vm.runInNewContext(source + "\nthis.search = numericSources; this.attributes = scalarAttributes;", sandbox);
const states = {
  "weather.synthetic_local": {state: "sunny", attributes: {
    friendly_name: "Local forecast", temperature: 32, temperature_unit: "°C",
  }},
  "weather.synthetic_unavailable": {state: "unavailable", attributes: {
    friendly_name: "Other forecast", temperature: 23, temperature_unit: "°C",
  }},
  "sensor.synthetic_outdoor": {state: "28", attributes: {friendly_name: "Deck temperature"}},
  "weather.synthetic_missing": {state: "sunny", attributes: {}},
};
assert.equal(sandbox.search(states, "WEATHER.SYNTHETIC_LOCAL")[0].attribute, "temperature");
assert.equal(sandbox.search(states, "local forecast")[0].entity, "weather.synthetic_local");
assert.equal(sandbox.search(states, "sensor.synthetic_out")[0].entity, "sensor.synthetic_outdoor");
assert.equal(sandbox.search(states, "deck temp")[0].attribute, undefined);
assert.equal(sandbox.search(states, "weather.").length, 2);
const climate = {state: "cool", attributes: {
  friendly_name: "Air conditioning", fan_mode: "auto", fan_modes: ["auto", "low"],
  hvac_modes: ["off", "cool"], current_temperature: 24, auxiliary_heat: false,
}};
states["climate.synthetic_ac"] = climate;
assert.equal(sandbox.search(states, "climate.synthetic_ac")[0].entity, "climate.synthetic_ac");
assert.equal(sandbox.search(states, "Air conditioning")[0].entity, "climate.synthetic_ac");
assert.equal([...sandbox.attributes("climate.synthetic_ac", climate)].join(","),
  "auxiliary_heat,current_temperature,fan_mode");
