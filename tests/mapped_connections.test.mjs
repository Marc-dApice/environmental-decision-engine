import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";
import {test} from "node:test";

const script = readFileSync(new URL("../custom_components/ede/frontend/ede-panel.js", import.meta.url), "utf8");
const {mappedConnectionsModel,mappedReviewedChange} = vm.runInNewContext(script + "\n({mappedConnectionsModel,mappedReviewedChange})", {
  HTMLElement: class {}, customElements: {get: () => true},
});
const spec={logical_id:"custom.temp",value_spec:{display_name:"Room temperature",data_type:"number",unit:"C",
  update_behavior:"polling",expected_interval_seconds:30,maximum_age_seconds:120,allowed_values:[]},
  semantics:"Measured temperature",scope:"Room",measurement_kind:"instantaneous",bounds:{minimum:0,maximum:60}};
const row={spec,revision:"a".repeat(64),state:"available",observed_at:"2026-12-29T00:00:00Z",approval:"approved",destination:"mapped",usable:true};
const peer=(id,link,approval)=>({peer_id:id,mapped_receive_enabled:true,mapped_link_ok:link,
  mapped_incoming:[{...row,approval}],mapped_share_ids:[],credential:"never expose"});
test("legacy protocol stays available without optional mapped UI",()=>{
  assert.equal(mappedConnectionsModel({peers:[]}),null);
  assert.equal(mappedConnectionsModel({mapped_protocol:1,mapped_peers:[]}),null);
});
test("mapped peers remain distinct and filterable; stale or unreviewed data never appears usable",()=>{
  const info={mapped_protocol:2,peers:[{peer_id:"A",display_name:"Alpha"},{peer_id:"B",display_name:"Beta"}],
    local_mapped:[spec],mapped_peers:[peer("A",true,"approved"),peer("B",false,"approved"),peer("unpaired",true,"approved")]};
  const all=mappedConnectionsModel(info);
  assert.equal(all.peers.length,2); assert.equal(all.incoming[0].incoming[0].usable,true);
  assert.equal(all.incoming[1].incoming[0].usable,false);
  assert.equal(all.incoming[0].incoming[0].interval,30);
  assert.equal(all.incoming[0].incoming[0].bounds.maximum,60);
  assert.equal(mappedConnectionsModel(info,"B").incoming[0].id,"B");
  assert.equal(mappedConnectionsModel(info,"B").incoming.length,1);
  assert.equal(JSON.stringify(all).includes("never expose"),false);
  info.mapped_peers[0].mapped_incoming[0].approval="pending";
  assert.equal(mappedConnectionsModel(info).incoming[0].incoming[0].usable,false);
});

test("owner controls are explicit and only an exact native preview produces a commit",()=>{
  const info={mapped_protocol:2,peers:[{peer_id:"A",display_name:"Alpha",sharing:true,receiving:true}],
    mapped_peers:[peer("A",true,"pending")]};
  assert.equal(mappedConnectionsModel(info).controls,false);
  info.mapped_controls=true;
  assert.equal(mappedConnectionsModel(info).controls,true);
  assert.equal(mappedConnectionsModel(info).peers[0].pairedExport,true);
  const data={peer_id:"A",logical_id:"custom.temp",revision:"a".repeat(64),destination:"mapped",maximum_age:120};
  const preview={peer_id:"A",spec,spec_revision:data.revision,destination:"mapped",maximum_age:120,
    registered_input_id:"ede_input.peer_test",mapped_id:"custom.remote_test",revision:"draft",confirmation:"b".repeat(64)};
  assert.equal(mappedReviewedChange("mapped_preview_import",data,preview).action,"mapped_commit_import");
  assert.equal(mappedReviewedChange("mapped_preview_import",{...data,maximum_age:121},preview),null);
  assert.equal(mappedReviewedChange("mapped_preview_import",{...data,destination:"input"},preview),null);
  assert.equal(mappedReviewedChange("mapped_preview_import",data,{...preview,peer_id:"B"}),null);
  assert.equal(mappedReviewedChange("mapped_preview_share",{peer_id:"A",share_ids:["custom.temp"]},
    {peer_id:"A",specs:[spec],confirmation:"b".repeat(64)}).action,"mapped_commit_share");
  assert.equal(mappedReviewedChange("mapped_preview_share",{peer_id:"A",share_ids:["custom.other"]},
    {peer_id:"A",specs:[spec],confirmation:"b".repeat(64)}),null);
});
