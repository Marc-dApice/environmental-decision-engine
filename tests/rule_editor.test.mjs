import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";

const script = readFileSync(new URL("../custom_components/ede/frontend/ede-panel.js", import.meta.url), "utf8");
const {ruleDraftFromSaved, newRuleClause} = vm.runInNewContext(script + "\n({ruleDraftFromSaved, newRuleClause})", {
  HTMLElement: class {}, customElements: {get: () => true},
});
const saved = {id: "rule_demo", output: "synthetic.output", required_inputs: ["synthetic.guard"],
  clauses: [{id: "clause_1", outcome: "decline", when: [{input: "synthetic.guard", op: "eq", value: false}]},
    {id: "custom_priority", outcome: "recommend", when: [{input: "synthetic.number", op: "gt", value: 0},
      {input: "synthetic.text", op: "eq", value: ""}]}]};

test("saved rule drafts preserve identity, base revision, order and false/zero/empty values", () => {
  const before = JSON.stringify(saved);
  const draft = ruleDraftFromSaved(saved, "old_revision");
  assert.equal(draft.editId, saved.id);
  assert.equal(draft.priority, "100");
  assert.equal(ruleDraftFromSaved({...saved, priority: 3}, "r").priority, "3");
  assert.equal(draft.baseRevision, "old_revision");
  assert.equal(draft.dirty, false);
  assert.equal(draft.clauses[0].conditions[0].value, "false");
  assert.equal(draft.clauses[1].conditions[0].value, "0");
  assert.equal(draft.clauses[1].conditions[1].value, "");
  assert.equal(draft.clauses[1].conditions[1].allowEmpty, true);
  draft.required.push("other");
  draft.clauses.reverse();
  draft.clauses[0].conditions[0].value = "10";
  assert.equal(draft.clauses[0].id, "custom_priority");
  assert.equal(JSON.stringify(saved), before);
});

test("new clauses in an edit never reuse an existing or discarded identity", () => {
  const draft = ruleDraftFromSaved(saved, "revision");
  const first = newRuleClause(draft);
  assert.equal(first.id, "clause_2");
  const next = newRuleClause(draft);
  assert.equal(next.id, "clause_3");
  assert.equal(newRuleClause().id, undefined);
});


class FixtureElement {
  children = []; events = {}; text = ""; attrs = {};
  constructor(tag) { this.tag = tag; }
  set textContent(value) { this.text = String(value); }
  get textContent() { return this.text + this.children.map(x => typeof x === "string" ? x : x.textContent).join(" "); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; this.text = ""; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(event, fn) { this.events[event] = fn; }
  attachShadow() { return this.shadowRoot = new FixtureElement("shadow"); }
  find(fn) {
    if (fn(this)) return this;
    return this.children.filter(child => child instanceof FixtureElement).map(child => child.find(fn)).find(Boolean);
  }
}

test("returning to Inputs does not expose a registration form before the refreshed document", async () => {
  const c = vm.runInNewContext(script + "\nEDEMonitoringPanel", {
    HTMLElement: FixtureElement,
    document: {createElement: tag => new FixtureElement(tag)},
    customElements: {get: () => true},
    sessionStorage: {getItem: () => "Inputs", setItem: () => {}},
  });
  const instance = new c();
  const document = {revision: "synthetic", registered_inputs: [], logical_inputs: [], source_mappings: []};
  let blockedStatus;
  instance.panel = {config: {entry_id: "synthetic"}};
  instance.hass = {callWS: async ({operation}) => operation === "export" ? {document} : blockedStatus ?? {revision: "synthetic"}};
  await new Promise(resolve => setImmediate(resolve));
  const findButton = name => instance.shadowRoot.find(node => node.tag === "button" && node.textContent === name);
  assert.ok(findButton("Add Input"));
  findButton("Diagnostics").events.click();
  let release;
  blockedStatus = new Promise(resolve => { release = resolve; });
  findButton("Inputs").events.click();
  assert.equal(findButton("Add Input"), undefined, "cached form must not be exposed while new export is pending");
  release({revision: "synthetic"});
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(findButton("Add Input"));
});


test("rule cap still allows editing and a refreshed revision retains a blocked draft", async () => {
  const c = vm.runInNewContext(script + "\nEDEMonitoringPanel", {
    HTMLElement: FixtureElement,
    document: {createElement: tag => new FixtureElement(tag)},
    customElements: {get: () => true},
    sessionStorage: {getItem: () => "Rule Manager", setItem: () => {}},
  });
  const instance = new c();
  let current = {revision: "r1", logical_inputs: [{identifier: "synthetic.output", data_type: "number"}],
    source_mappings: [{logical_input_id: "synthetic.output"}], rules: Array.from({length: 16}, (_, index) => ({
      id: `rule_${index}`, output: "synthetic.output", required_inputs: ["synthetic.output"],
      clauses: [{id: "keep", outcome: "recommend", when: [{input: "synthetic.output", op: "gt", value: 3}]}],
    }))};
  const calls = [];
  instance.panel = {config: {entry_id: "synthetic"}};
  instance.hass = {callWS: async ({operation}) => {
    calls.push(operation);
    return operation === "export" ? {document: current} : {revision: current.revision};
  }};
  await new Promise(resolve => setImmediate(resolve));
  const btn = name => instance.shadowRoot.find(node => node.tag === "button" && node.textContent === name);
  const form = () => instance.shadowRoot.find(node => node.className === "rule-editor");
  assert.equal(form(), undefined);
  btn("Edit rule_15").events.click();
  assert.ok(form());
  assert.equal(form().disabled, false);
  const readOnlyId = form().find(node => node.tag === "input" && node.readOnly);
  assert.equal(readOnlyId.value, "rule_15");
  const threshold = form().find(node => node.tag === "input" && node.type === "number");
  assert.equal(threshold.value, "3");
  threshold.value = "7";
  threshold.events.input();
  current = {...current, revision: "r2"};
  btn("Refresh").events.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.ok(form().disabled);
  assert.equal(form().find(node => node.tag === "input" && node.type === "number").value, "7");
  assert.match(instance.shadowRoot.textContent, /Your draft is retained/);
  assert.ok(calls.every(operation => ["status", "export"].includes(operation)));
  btn("Discard draft").events.click();
  assert.equal(form(), undefined);
  btn("Edit rule_15").events.click();
  assert.equal(form().find(node => node.tag === "input" && node.type === "number").value, "3");
  assert.equal(form().disabled, false);
});
