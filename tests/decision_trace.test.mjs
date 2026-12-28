import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";

const script = readFileSync(new URL("../custom_components/ede/frontend/ede-panel.js", import.meta.url), "utf8");
const panel = vm.runInNewContext(script + "\n({outputTrace, TABS})", {
  HTMLElement: class {},
  customElements: {get: () => true},
});
const output = {logical_input: "synthetic.fan", state: {available: true, value: "low"}};
const document = Object.freeze({
  revision: "test",
  source_mappings: Object.freeze([
    {identifier: "fan.backup", logical_input_id: output.logical_input, physical_source_id: "backup",
      registered_input_id: "backup", priority: 40, freshness_seconds: 80},
    {identifier: "mode.primary", logical_input_id: "synthetic.mode", physical_source_id: "wrong",
      registered_input_id: "state", priority: 1},
    {identifier: "fan.primary", logical_input_id: output.logical_input, physical_source_id: "primary",
      registered_input_id: "fan", priority: 10, freshness_seconds: 60},
  ]),
  registered_inputs: [
    {identifier: "fan", entity_id: "climate.synthetic", entity_attribute: "fan_mode"},
    {identifier: "state", entity_id: "climate.synthetic"},
    {identifier: "backup", entity_id: "sensor.synthetic_fan"},
  ],
});
const status = {
  revision: "test",
  inputs: [{logical_input: output.logical_input, selected: "backup", reason: "fallback"}],
  sources: [
    {mapping: "fan.primary", entity: "climate.renamed", health: "stale",
      last_observation: "2026-01-01T00:00:00+00:00"},
    {mapping: "fan.backup", health: "healthy"},
  ],
};
test("separate tab traces only the chosen output, with ordered evidence and failover", () => {
  assert.ok(panel.TABS.includes("Decision trace"));
  const model = panel.outputTrace(status, document, output);
  assert.equal(model.mappings.length, 2);
  const [primary, backup] = model.mappings;
  assert.equal(primary.role, "Primary");
  assert.equal(primary.reading.entity, "climate.renamed");
  assert.equal(primary.reading.attribute, "fan_mode");
  assert.equal(primary.selected, false);
  assert.equal(primary.health, "stale");
  assert.equal(primary.observed, "2026-01-01T00:00:00+00:00");
  assert.equal(primary.freshness, 60);
  assert.equal(backup.role, "Backup 1");
  assert.equal(backup.selected, true);
  assert.equal(backup.reading.attribute, undefined);
  assert.equal(backup.observed, undefined);
});

test("mixed revisions, missing observations and unselected mappings are not inferred", () => {
  assert.equal(panel.outputTrace({...status, revision: "new"}, document, output), null);
  assert.equal(panel.outputTrace(status, null, output), null);
  const model = panel.outputTrace({revision: "test"}, document, output);
  assert.equal(model.resolved, undefined);
  assert.ok(model.mappings.every(mapping => !mapping.selected && !mapping.observed));
});

test("panel mounts a trace and switching outputs only changes the read-only graph", async () => {
  class FixtureElement {
    children = [];
    events = {};
    attrs = {};
    text = "";
    constructor(tag) { this.tag = tag; }
    set textContent(value) { this.text = String(value); }
    get textContent() {
      return this.text + this.children.map(x => typeof x === "string" ? x : x.textContent).join(" ");
    }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; this.text = ""; }
    setAttribute(key, value) { this.attrs[key] = value; }
    addEventListener(event, fn) { this.events[event] = fn; }
    attachShadow() { return this.shadowRoot = new FixtureElement("shadow"); }
    find(fn) {
      if (fn(this)) return this;
      return this.children.filter(child => child instanceof FixtureElement)
        .map(child => child.find(fn)).find(Boolean);
    }
  }
  const c = vm.runInNewContext(script + "\nEDEMonitoringPanel", {
    HTMLElement: FixtureElement,
    document: {createElement: tag => new FixtureElement(tag)},
    customElements: {get: () => true},
    sessionStorage: {getItem: () => "Decision trace", setItem: () => {}},
  });
  const instance = new c();
  const calls = [];
  instance.panel = {config: {entry_id: "synthetic"}};
  instance.hass = {callWS: async ({operation}) => {
    calls.push(operation);
    return operation === "export" ? {document} : {...status, entities: [
      {...output, owner: "source_manager", name: "Fan mode"},
      {logical_input: "synthetic.mode", owner: "source_manager", name: "Operating mode",
        state: {available: true, value: false}},
    ]};
  }};
  await new Promise(resolve => setImmediate(resolve));
  const graph = instance.shadowRoot.find(x => x.className === "trace-diagram");
  assert.match(graph.textContent, /Attribute: fan_mode/);
  assert.match(graph.textContent, /Selected source/);
  const option = instance.shadowRoot.find(x => x.tag === "select");
  option.value = "synthetic.mode";
  option.events.change();
  assert.match(graph.textContent, /Value: false/);
  assert.match(graph.textContent, /climate\.synthetic · State/);
  assert.doesNotMatch(graph.textContent, /Selected source|fan_mode/);
  assert.deepEqual(calls, ["status", "export"]);
});

test("rule evidence is scoped to the selected output and matching revision", () => {
  const decision = {id: "current", schema_version: 1, mode: "shadow", action_sent: false,
    revision: "test", output: output.logical_input, evaluated_at: "2026-01-01T00:00:00Z"};
  const model = panel.outputTrace({...status, shadow_decisions: [
    decision, {...decision, revision: "previous", id: "old"},
    {...decision, output: "synthetic.mode", id: "other"},
    {...decision, action_sent: true, id: "not_shadow"},
    {...decision, schema_version: 2, id: "unrecognised"},
  ]}, document, output);
  assert.equal(model.decisions.length, 1);
  assert.equal(model.decisions[0].id, "current");
});

test("arbitration evidence is selected only for the matching output and revision", () => {
  const arbitration = {schema_version: 1, mode: "shadow", action_sent: false,
    revision: "test", output: output.logical_input, evaluated_at: "2026-01-01T00:00:00Z",
    outcome: "withhold", reason: "priority_conflict", blocking_rules: ["safety", "comfort"]};
  const model = panel.outputTrace({...status, output_arbitrations: [
    {...arbitration, revision: "old"}, {...arbitration, output: "other.output"},
    {...arbitration, action_sent: true}, arbitration,
  ]}, document, output);
  assert.equal(model.arbitration.reason, "priority_conflict");
  assert.deepEqual(model.arbitration.blocking_rules, ["safety", "comfort"]);
  assert.equal(panel.outputTrace({...status, output_arbitrations: [{...arbitration, revision: "old"}]},
    document, output).arbitration, undefined);
});
