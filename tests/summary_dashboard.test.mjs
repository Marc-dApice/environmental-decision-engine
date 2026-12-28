import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";

const script = readFileSync(new URL("../custom_components/ede/frontend/ede-panel.js", import.meta.url), "utf8");
const {summaryModel, NAV_GROUPS, TABS} = vm.runInNewContext(script + "\n({summaryModel, NAV_GROUPS, TABS})", {
  HTMLElement: class {}, customElements: {get: () => true},
});
const through = "2026-12-24T00:00:00Z";
const revision = "example";
const source = (entity, last_reported) => ({entity, last_reported});
const doc = {
  revision,
  logical_inputs: [{identifier: "one"}, {identifier: "two"}, {identifier: "three"}, {identifier: "zero"}],
  source_mappings: [
    {logical_input_id:"one",physical_source_id:"a"},
    {logical_input_id:"two",physical_source_id:"a"},
    {logical_input_id:"two",physical_source_id:"b"},
    {logical_input_id:"three",physical_source_id:"c"},
    {logical_input_id:"three",physical_source_id:"d"},
  ],
  rules:[{id:"active",output:"one"}, {id:"unseen",output:"two"}],
};
const status = {
  revision, through,
  sources: [
    source("sensor.old","2026-12-22T00:00:00Z"),
    source("sensor.day","2026-12-23T00:00:00Z"),
    source("sensor.fresh","2026-12-21T00:00:00Z"),
    source("sensor.fresh","2026-12-23T23:59:00Z"),
    source("sensor.unknown",null), source("sensor.future","2026-12-25T00:00:00Z"),
    source("sensor.day",null),
  ],
  incidents:[{incident_id:"i1",ack:true},{incident_id:"i2",ack:false}],
  inputs: [
    {logical_input:"one",sources:[{physical_source_id:"a",reason:"eligible"}]},
    {logical_input:"two",sources:[{physical_source_id:"a",reason:"eligible"},{physical_source_id:"b",reason:"stale"}]},
    {logical_input:"three",sources:[{physical_source_id:"c",reason:"eligible",upstream_dependency_id:"c"},{physical_source_id:"d",reason:"eligible",upstream_dependency_id:"d"}]},
  ],
  shadow_decisions:[
    {id:"active",revision:"old",mode:"shadow",schema_version:1,action_sent:false,outcome:"decline"},
    {id:"active",revision,mode:"shadow",schema_version:1,action_sent:false,outcome:"recommend"},
    {id:"unseen",revision,mode:"shadow",schema_version:1,action_sent:true,outcome:"recommend"},
  ],
};
const ids=(rows,key)=>Array.from(rows,row=>row[key]);
test("every former view remains exactly once in the requested hierarchy",()=>{
  assert.equal(TABS[0],"Summary");
  assert.equal(NAV_GROUPS.find(g=>g.label==="Settings").views.includes("EDE Connections"),true);
  assert.equal(new Set(TABS).size,14);
  assert.equal(TABS.length,14);
  assert.equal(NAV_GROUPS.find(g=>g.label==="Rules").views.includes("Fault simulation"),true);
  assert.equal(NAV_GROUPS.find(g=>g.label==="Outputs").views.includes("Decision trace"),true);
});
test("summary uses unique source entities, correct 24h/48h boundaries and separate unknowns",()=>{
  const m=summaryModel(status,doc);
  assert.equal(m.checked.length,5);
  assert.deepEqual(ids(m.stale24,"entity"),["sensor.old","sensor.day"]);
  assert.deepEqual(ids(m.stale48,"entity"),["sensor.old"]);
  assert.deepEqual(ids(m.unknown,"entity"),["sensor.unknown","sensor.future"]);
});
test("configured redundancy, eligible redundancy, outstanding incidents and current shadow rules are separate",()=>{
  const m=summaryModel(status,doc);
  assert.deepEqual(ids(m.unprotected,"id"),["one","zero"]);
  assert.deepEqual(ids(m.impaired,"id"),["two"]);
  assert.equal(m.incidents.length,2);
  assert.deepEqual(ids(m.rules,"outcome"),["recommend","Not yet evaluated"]);
});
test("unavailable or mixed revisions must not look like a healthy zero count",()=>{
  assert.equal(summaryModel({},doc),null);
  assert.equal(summaryModel({...status,revision:"old"},doc),null);
  assert.equal(summaryModel({...status,error:"offline"},doc),null);
  assert.equal(summaryModel(status,null),null);
});
