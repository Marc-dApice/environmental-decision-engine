import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";

const script = readFileSync(new URL("../custom_components/ede/frontend/ede-panel.js", import.meta.url), "utf8");
const panel = vm.runInNewContext(script + "\n({outputSlug, outputIdError, matchingRegistrations, liveReading, readableInputName, registeredOptionLabel, sourceMetadata})", {
  HTMLElement: class {}, customElements: {get: () => true},
});

test("output ID is suggested separately from registered input identity", () => {
  assert.equal(panel.outputSlug("Master Damper (%)"), "master_damper");
  assert.equal(panel.outputSlug("2nd Zone"), "output_2nd_zone");
  assert.match(panel.outputIdError("ede_input.master_damper"), /registered inputs/);
  assert.notEqual(panel.outputIdError("sensor.master_damper"), "");
  assert.equal(panel.outputIdError("master_damper"), "");
  assert.equal(panel.outputIdError("custom.master_damper"), "");
});

test("registered input filter matches names, IDs and attributes without conflating state with attribute", () => {
  const state = {display_name: "A/C mode", identifier: "ede_input.mode", entity_id: "climate.synthetic"};
  const fan = {display_name: "Fan", identifier: "ede_input.fan", entity_id: "climate.synthetic",
    entity_attribute: "fan_mode"};
  const sources = [state, fan];
  assert.equal(panel.matchingRegistrations(sources, "CLIMATE.SYNTHETIC").length, 2);
  assert.equal(panel.matchingRegistrations(sources, "synthetic fan_mode")[0], fan);
  assert.equal(panel.matchingRegistrations(sources, "state climate")[0], state);
  assert.equal(panel.matchingRegistrations(sources, "ede_input.mode")[0], state);
});

test("live values distinguish zero and false from unavailable, and expose the attributes", () => {
  const attributes = {damper: 0, enabled: false, fan_mode: "low"};
  const sample = {state: "cool", attributes};
  assert.equal(panel.liveReading(sample).value, "cool");
  assert.equal(panel.liveReading(sample, "damper").value, 0);
  assert.equal(panel.liveReading(sample, "enabled").value, false);
  assert.equal(panel.liveReading(sample, "fan_mode").attributes, attributes);
  assert.equal(panel.liveReading(sample, "missing").value, "Not reported");
  assert.equal(panel.liveReading({...sample, state: "unavailable"}, "damper").value, "unavailable");
});


test("legacy names show a readable entity label while the key remains searchable", () => {
  const reading = {identifier: "ha.input_abc123", entity_id: "sensor.sandbox_airflow_snapshot_north_position"};
  assert.equal(panel.readableInputName(reading), "North position");
  const state = {attributes: {friendly_name: "North damper"}};
  assert.equal(panel.readableInputName(reading, state), "North damper");
  assert.equal(panel.matchingRegistrations([reading], "abc123")[0], reading);
  assert.equal(panel.matchingRegistrations([reading], "damper", {[reading.entity_id]: state})[0], reading);
  assert.equal(panel.registeredOptionLabel(reading, state), "North damper — ha.input_abc123");
  assert.equal(reading.identifier, "ha.input_abc123");
});

test("numeric state takes its own unit; stored registration wins", () => {
  const reading = {identifier: "ha.input_abc", entity_id: "sensor.synthetic_damper"};
  const state = {state: "0", attributes: {unit_of_measurement: "%"}};
  let meta = panel.sourceMetadata(reading, state);
  assert.equal(meta.kind, "number");
  assert.equal(meta.unit, "%");
  assert.equal(meta.origin, "Home Assistant entity");
  meta = panel.sourceMetadata({...reading, source_unit: "W"}, state);
  assert.equal(meta.unit, "W");
  assert.equal(meta.origin, "Registered input");
});

test("legacy snapshots recover a unanimous saved unit, not a conflicting one", () => {
  const reading = {identifier: "ha.input_snapshot", entity_id: "sensor.synthetic_old"};
  const known = {registered_input_id: reading.identifier, data_type: "number", source_unit: "%"};
  let meta = panel.sourceMetadata(reading, undefined, [known, {...known}]);
  assert.equal(meta.kind, "number");
  assert.equal(meta.unit, "%");
  assert.equal(meta.origin, "Existing mapping");
  meta = panel.sourceMetadata(reading, undefined, [known, {...known, source_unit: "W"}]);
  assert.equal(meta.unit, "");
});

test("numeric attributes never inherit the parent state unit and booleans stay unitless", () => {
  const reading = {identifier: "ha.input_attr", entity_id: "sensor.synthetic", entity_attribute: "current"};
  const state = {state: "22", attributes: {unit_of_measurement: "°C", current: 6, enabled: false}};
  assert.equal(panel.sourceMetadata(reading, state).kind, "number");
  assert.equal(panel.sourceMetadata(reading, state).unit, "");
  assert.equal(panel.sourceMetadata({...reading, source_unit: "A"}, state).unit, "A");
  assert.equal(panel.sourceMetadata({...reading, entity_attribute: "enabled", source_unit: "%"}, state).origin, "Unitless");
});

test("climate temperature attributes use temperature metadata without lending it to unrelated fields", () => {
 const reading={identifier:"ede_input.test",entity_id:"climate.synthetic"};
 const state={state:"cool",attributes:{temperature_unit:"°C",current_temperature:25,min_temp:16,max_temp:32,target_temp_step:0.5,other:60,fan_mode:"low",pressure:8,pressure_unit:"Pa"}};
 for (const entity_attribute of ["current_temperature","min_temp","max_temp","target_temp_step"]) {
  assert.equal(panel.sourceMetadata({...reading,entity_attribute},state).unit,"°C");
 }
 assert.equal(panel.sourceMetadata({...reading,entity_attribute:"other"},state).unit,"");
 assert.equal(panel.sourceMetadata({...reading,entity_attribute:"fan_mode"},state).origin,"Unitless");
 assert.equal(panel.sourceMetadata({...reading,entity_attribute:"pressure"},state).unit,"Pa");
});
