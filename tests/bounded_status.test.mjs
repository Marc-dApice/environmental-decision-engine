import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";

const script = readFileSync(new URL("../custom_components/ede/frontend/ede-panel.js", import.meta.url), "utf8");
class FixtureElement {
  children = [];
  events = {};
  attrs = {};
  text = "";
  constructor(tag) { this.tag = tag; }
  set textContent(value) { this.text = String(value); }
  get textContent() { return this.text + this.children.map(x => x.textContent ?? "").join(" "); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; this.text = ""; }
  setAttribute(key, value) { this.attrs[key] = value; }
  addEventListener(event, fn) { this.events[event] = fn; }
  attachShadow() { return this.shadowRoot = new FixtureElement("shadow"); }
  find(fn) {
    if (fn(this)) return this;
    return this.children.filter(x => x instanceof FixtureElement).map(x => x.find(fn)).find(Boolean);
  }
}
const tick = () => new Promise(resolve => setImmediate(resolve));
const panel = () => {
  const Klass = vm.runInNewContext(script + "\nEDEMonitoringPanel", {
    HTMLElement: FixtureElement, document: {createElement: tag => new FixtureElement(tag)},
    customElements: {get: () => true}, sessionStorage: {getItem: () => "Summary", setItem: () => {}},
  });
  return new Klass();
};
const button = (instance, name) => instance.shadowRoot.find(x => x.tag === "button" && x.textContent === name);

test("Connections recovery is independent of pending current status and history", async () => {
  const instance = panel();
  const calls = [];
  let finishCurrent, finishHistory;
  instance.panel = {config: {entry_id: "synthetic"}};
  instance.hass = {callWS: msg => {
    calls.push(msg);
    if (msg.operation === "connections") return Promise.resolve({identity:"synthetic-peer",active:false,addresses:["192.0.2.1"]});
    return new Promise(resolve => { if (msg.include_history) finishHistory = resolve; else finishCurrent = resolve; });
  }};
  await tick();
  button(instance,"EDE Connections").events.click();
  await tick();
  assert.ok(button(instance,"Enable LAN connections"));
  assert.equal(calls[1].operation,"connections");
  assert.equal(calls[0].include_history, false);
  finishCurrent({sources:[],inputs:[],revision:"initial"});
  await tick();
  assert.ok(button(instance,"Enable LAN connections"));
  button(instance,"Reliability history").events.click();
  await tick();
  assert.equal(calls[2].include_history,true);
  button(instance,"EDE Connections").events.click();
  await tick();
  assert.ok(button(instance,"Enable LAN connections"));
  assert.equal(calls[3].operation,"connections");
  finishHistory({history_error:"Historical summary unavailable",sources:[],inputs:[]});
  await tick();
  assert.ok(button(instance,"Enable LAN connections"));
  assert.deepEqual(calls.map(x=>x.connection_action),[undefined,undefined,undefined,undefined]);
});

test("Pending observation snapshot is explicitly labelled and connection view stays separate", async () => {
  const instance = panel();
  instance.panel = {config: {entry_id: "synthetic"}};
  instance.hass = {callWS: msg => {
    if (msg.operation === "connections") return Promise.resolve({identity:"synthetic-peer",active:false,addresses:["192.0.2.1"]});
    if (msg.operation === "export") return Promise.resolve({document:{revision:"r",logical_inputs:[],source_mappings:[]}});
    return Promise.resolve({observation_pending:true,sources:[],inputs:[],revision:"r",through:"2026-01-01T00:00:00Z"});
  }};
  await tick();
  assert.match(instance.shadowRoot.textContent, /Observation backlog: showing the last completed snapshot/);
  button(instance,"EDE Connections").events.click();
  await tick();
  assert.doesNotMatch(instance.shadowRoot.textContent, /Observation backlog:/);
  assert.ok(button(instance,"Enable LAN connections"));
});
