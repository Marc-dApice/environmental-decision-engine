const NAV_GROUPS = [
  {label: "Inputs", views: ["Inputs", "Input mappings", "Source health", "Reliability history", "Active fallback sources"]},
  {label: "Rules", views: ["Rule Manager", "Fault simulation"]},
  {label: "Outputs", views: ["Resolved entities", "Decision trace"]},
  {label: "Settings", views: ["Settings", "EDE Connections", "Incidents", "Diagnostics"]},
];
const TABS = ["Summary", ...NAV_GROUPS.flatMap(group => group.views)];
const CALCULATION_RECIPES = {
  battery_runtime: {label:"Battery runtime to reserve",unit:"h",result:"battery_runtime_to_reserve",
    inputs:{soc:["battery_state_of_charge","%"],discharge:["battery_discharge_power","W"]},
    parameters:{capacity_kwh:"Usable battery capacity (kWh)",reserve_percent:"Reserve (%)"}},
  solar_surplus: {label:"Available solar surplus",unit:"W",result:"available_solar_surplus",
    inputs:{generation:["pv_generation_power","W"],load:["house_load_power","W"]},parameters:{}},
  apparent_power: {label:"Single-phase apparent power (not real power)",unit:"VA",result:"single_phase_apparent_power",
    inputs:{voltage:["rms_voltage","V"],current:["rms_current","A"]},parameters:{}},
  calibrated_illuminance:{label:"Calibrated illuminance",unit:"lx",result:"illuminance",
    inputs:{raw:["illuminance_raw","count"]},parameters:{scale:"Verified calibration multiplier",offset:"Verified calibration offset (lx)"}},
};
const CALCULATION_QUANTITIES = new Map(Object.values(CALCULATION_RECIPES).flatMap(
  recipe => [...Object.values(recipe.inputs), [recipe.result, recipe.unit]]));

// Optional Phase 2 status. Absence of a v2 capability keeps the Phase 1 UI unchanged.
function mappedConnectionsModel(info, selected = "") {
  if (info?.mapped_protocol !== 2 || !Array.isArray(info.mapped_peers)) return null;
  const base = new Map((info.peers ?? []).map(peer => [peer.peer_id, peer]));
  const local = (info.local_mapped ?? []).filter(spec => typeof spec.logical_id === "string" && spec.value_spec)
    .map(spec => ({id: spec.logical_id, name: spec.value_spec.display_name ?? spec.logical_id}));
  const peers = info.mapped_peers.filter(peer => base.has(peer.peer_id)).map(peer => ({
    id: peer.peer_id, name: base.get(peer.peer_id).display_name,
    pairedExport: base.get(peer.peer_id).sharing === true,
    pairedReceive: base.get(peer.peer_id).receiving === true,
    exporting: peer.mapped_export_enabled === true, receiving: peer.mapped_receive_enabled === true,
    link: peer.mapped_link_ok === true, error: peer.mapped_error ?? null,
    shares: (peer.mapped_share_ids ?? []).filter(id => typeof id === "string"),
    incoming: (peer.mapped_incoming ?? []).filter(row => row.spec?.value_spec && typeof row.spec.logical_id === "string")
      .map(row => ({id: row.spec.logical_id, name: row.spec.value_spec.display_name,
        type: row.spec.value_spec.data_type, unit: row.spec.value_spec.unit,
        behavior: row.spec.value_spec.update_behavior, interval: row.spec.value_spec.expected_interval_seconds,
        maxAge: row.spec.value_spec.maximum_age_seconds, semantics: row.spec.semantics,
        scope: row.spec.scope, kind: row.spec.measurement_kind, bounds: row.spec.bounds,
        options: row.spec.value_spec.allowed_values ?? [], revision: row.revision,
        observed: row.observed_at ?? null, state: row.state, approval: row.approval,
        destination: row.destination ?? null, usable: row.approval === "approved" && row.usable === true && peer.mapped_link_ok === true})),
  }));
  return {local, peers, controls:info.mapped_controls === true, incoming: peers.filter(peer => peer.receiving && (!selected || selected === peer.id))};
}

// Convert a bounded native preview to an explicit commit. The server also verifies it.
function mappedReviewedChange(action, data, review) {
  if (!review || review.peer_id !== data.peer_id ||
      typeof review.confirmation !== "string" || !/^[0-9a-f]{64}$/.test(review.confirmation)) return null;
  if (action === "mapped_preview_share") {
    if (!Array.isArray(data.share_ids) || !Array.isArray(review.specs) ||
        new Set(data.share_ids).size !== data.share_ids.length ||
        review.specs.length !== data.share_ids.length ||
        !data.share_ids.every(id => review.specs.filter(spec => spec?.logical_id === id && spec?.value_spec).length === 1)) return null;
    return {action:"mapped_commit_share", data:{peer_id:data.peer_id,share_ids:[...data.share_ids],confirmation:review.confirmation}};
  }
  if (action === "mapped_preview_import") {
    if (review.spec?.logical_id !== data.logical_id || review.spec_revision !== data.revision ||
        review.destination !== data.destination || review.maximum_age !== data.maximum_age ||
        typeof review.registered_input_id !== "string" || typeof review.revision !== "string" ||
        (data.destination === "mapped" && typeof review.mapped_id !== "string")) return null;
    return {action:"mapped_commit_import", data:{...data,confirmation:review.confirmation}};
  }
  return null;
}

// Summarise only evidence in the active revision. A missing timestamp is unknown,
// not a 48-hour breach. Multiple mappings of the same entity count once.
function summaryModel(status, document) {
  if (!status?.revision || status.error || !document || status.revision !== document.revision) return null;
  const through = Date.parse(status.through);
  const sources = status.sources ?? [];
  const unique = new Map();
  for (const source of sources) {
    if (!source.entity) continue;
    const timestamp = typeof source.last_reported === "string" ? Date.parse(source.last_reported) : NaN;
    const previous = unique.get(source.entity);
    if (!previous || (Number.isFinite(timestamp) && (!Number.isFinite(previous.timestamp) || timestamp > previous.timestamp))) {
      unique.set(source.entity, {entity: source.entity, timestamp, reported: source.last_reported});
    }
  }
  const checked = [...unique.values()].map(row => ({
    ...row, hours: Number.isFinite(through) && Number.isFinite(row.timestamp) && row.timestamp <= through
      ? (through - row.timestamp) / 3600000 : null,
  }));
  const stale = hours => checked.filter(row => row.hours != null && row.hours >= hours).sort((a,b) => b.hours-a.hours);
  const inputs = document.logical_inputs ?? [];
  const mappings = document.source_mappings ?? [];
  const byInput = new Map((status.inputs ?? []).map(i => [i.logical_input, i]));
  const unprotected = inputs.map(input => {
    const rows = mappings.filter(m => m.logical_input_id === input.identifier);
    const eligible = byInput.get(input.identifier)?.sources ?? [];
    const distinct = new Set(rows.map(m => m.physical_source_id)).size;
    const independent = new Set(eligible.filter(m => m.reason === "eligible").map(m => m.upstream_dependency_id ?? m.physical_source_id)).size;
    return {name: input.display_name ?? input.identifier, id: input.identifier, distinct, independent};
  }).filter(row => row.distinct < 2);
  const impaired = inputs.filter(input => {
    const rows = mappings.filter(m => m.logical_input_id === input.identifier);
    return new Set(rows.map(m => m.physical_source_id)).size >= 2;
  }).map(input => {
    const eligible = byInput.get(input.identifier)?.sources ?? [];
    return {name: input.display_name ?? input.identifier, id: input.identifier,
      distinct: new Set(mappings.filter(m => m.logical_input_id === input.identifier).map(m => m.physical_source_id)).size,
      independent: new Set(eligible.filter(m => m.reason === "eligible").map(m => m.upstream_dependency_id ?? m.physical_source_id)).size};
  }).filter(row => row.independent < 2);
  const rules = (document.rules ?? []).map(rule => {
    const decision = (status.shadow_decisions ?? []).find(d => d.id === rule.id && d.revision === document.revision &&
      d.schema_version === 1 && d.mode === "shadow" && d.action_sent === false);
    return {id: rule.id, output: rule.output, outcome: decision?.outcome ?? "Not yet evaluated",
      reason: decision?.reason ?? null, evaluated: decision?.evaluated_at ?? null};
  });
  return {incidents: status.incidents ?? [], rules, unprotected, impaired, checked,
    stale24: stale(24), stale48: stale(48), unknown: checked.filter(row => row.hours == null), through: status.through};
}

function outputSlug(value) {
  const slug = value.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  return /^[0-9]/.test(slug) ? "output_" + slug : slug;
}

function outputIdError(value) {
  const id = value.trim();
  if (!id) return "Enter an Output name or ID.";
  if (/^ede_input\./i.test(id)) {
    return "ede_input. is for registered inputs. Remove it from the Output ID.";
  }
  if (!/^(?:custom\.)?[a-z][a-z0-9_]*$/.test(id)) {
    return "Use lowercase letters, numbers and underscores for the Output ID.";
  }
  return "";
}

function readableInputName(reading, state) {
  const legacy = /^ha\.input_/;
  for (const name of [reading.display_name, state?.attributes?.friendly_name]) {
    if (typeof name === "string" && name.trim() && !legacy.test(name.trim())) return name.trim();
  }
  const objectId = reading.entity_id?.split(".").at(-1) ?? "";
  return objectId.replace(/^(?:sandbox_)?airflow_snapshot_/, "")
    .replaceAll("_", " ").replace(/^./, c => c.toUpperCase()) || "Unnamed input";
}

const CLIMATE_TEMPERATURE_READINGS = new Set([
  "temperature", "current_temperature", "target_temp_high", "target_temp_low",
  "min_temp", "max_temp", "target_temp_step",
]);

function sourceMetadata(reading, state, mappings = []) {
  if (!reading) return {};
  const linked = mappings.filter(mapping => mapping.registered_input_id === reading.identifier);
  const unanimous = (rows, key) => {
    const values = [...new Set(rows.map(row => row[key]).filter(value =>
      typeof value === "string" && value.trim()))];
    return values.length === 1 ? values[0] : undefined;
  };
  const attribute = reading.entity_attribute;
  const attrs = state?.attributes ?? {};
  const raw = attribute ? attrs[attribute] : state?.state;
  const known = raw != null && !["unknown", "unavailable", ""].includes(raw);
  const binary = !attribute && /^(binary_sensor|input_boolean|switch)\./.test(reading.entity_id ?? "");
  const entityUnit = !attribute && typeof attrs.unit_of_measurement === "string"
    ? attrs.unit_of_measurement.trim() : "";
  const liveType = binary || typeof raw === "boolean" ? "boolean" :
    (typeof raw === "number" && Number.isFinite(raw)) ||
    (!attribute && ((known && Number.isFinite(Number(raw))) || entityUnit)) ? "number" :
    known && typeof raw === "string" ? "text" : undefined;
  const kind = reading.data_type || liveType || unanimous(linked, "data_type");
  if (kind && kind !== "number") return {kind, unit: "", origin: "Unitless"};
  if (typeof reading.source_unit === "string" && reading.source_unit.trim()) {
    return {kind, unit: reading.source_unit.trim(), origin: "Registered input"};
  }
  if (entityUnit && kind === "number") return {kind, unit: entityUnit, origin: "Home Assistant entity"};
  if (attribute && kind === "number") {
    const matching = attrs[attribute + "_unit"] ?? attrs[attribute + "_unit_of_measurement"];
    const temperature = /^climate\./.test(reading.entity_id ?? "") &&
      CLIMATE_TEMPERATURE_READINGS.has(attribute) ? attrs.temperature_unit : undefined;
    const candidate = [matching, temperature].find(value =>
      typeof value === "string" && value.trim());
    if (candidate) return {kind, unit: candidate.trim(), origin: "Home Assistant attribute metadata"};
  }
  const saved = unanimous(linked, "source_unit");
  if (saved) return {kind, unit: saved, origin: "Existing mapping"};
  return {kind, unit: "", origin: ""};
}

function registeredOptionLabel(reading, state) {
  return `${readableInputName(reading, state)} — ${reading.identifier}`;
}

function matchingRegistrations(choices, search, states = {}) {
  const terms = search.toLowerCase().trim().split(/\s+/).filter(Boolean);
  return choices.filter(reading => {
    const index = [readableInputName(reading, states[reading.entity_id]), reading.identifier, reading.entity_id,
      reading.entity_attribute ?? "state"].join(" ").toLowerCase();
    return terms.every(term => index.includes(term));
  });
}

function liveReading(state, attribute) {
  if (!state) return {value: "No current reading", attributes: {}};
  const attributes = state.attributes ?? {};
  const unavailable = ["unknown", "unavailable"].includes(state.state);
  return {value: (unavailable ? state.state : attribute ? attributes[attribute] : state.state)
    ?? "Not reported", attributes};
}

function valuePanel(label, attributeLabel = "Attributes") {
  const box = element("section", null, "mapping-value");
  const mode = element("h4", label);
  const state = element("p", "No current reading");
  const attributes = jsonBox({});
  box.append(mode, element("strong", "State"), state,
    element("strong", attributeLabel), attributes);
  return {box, set(value, values, heading = label) {
    const formatted = typeof value === "object" ? JSON.stringify(value) : String(value);
    const details = JSON.stringify(values, null, 2);
    if (state.textContent !== formatted) state.textContent = formatted;
    if (attributes.textContent !== details) attributes.textContent = details;
    if (mode.textContent !== heading) mode.textContent = heading;
  }};
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

// Build a read-only source provenance graph from the same configuration revision.
function outputTrace(status, document, output) {
  if (!output || !document || document.revision !== status.revision) return null;
  const resolved = (status.inputs ?? []).find(item => item.logical_input === output.logical_input);
  const readings = new Map((document.registered_inputs ?? []).map(item => [item.identifier, item]));
  const health = new Map((status.sources ?? []).map(item => [item.mapping, item]));
  const mappings = (document.source_mappings ?? [])
    .filter(item => item.logical_input_id === output.logical_input)
    .sort((a, b) => a.priority - b.priority || a.identifier.localeCompare(b.identifier))
    .map((mapping, index) => {
      const reading = readings.get(mapping.registered_input_id);
      const evidence = health.get(mapping.identifier);
      return {
        id: mapping.identifier,
        role: index === 0 ? "Primary" : "Backup " + index,
        selected: Boolean(resolved?.selected && resolved.selected === mapping.physical_source_id),
        reading: reading && {
          id: reading.identifier,
          name: reading.display_name,
          entity: evidence?.entity ?? reading.entity_id,
          attribute: reading.entity_attribute,
        },
        health: evidence?.health,
        ...(evidence?.integration==="calculated" ? {calculationReason:evidence.last_error,calculation:evidence.calculation}:{}),
        observed: evidence?.last_observation,
        freshness: mapping.freshness_seconds,
      };
    });
  const decisions = (status.shadow_decisions ?? []).filter(item =>
    item.schema_version === 1 && item.output === output.logical_input
    && item.revision === document.revision && item.mode === "shadow"
    && item.action_sent === false && typeof item.evaluated_at === "string");
  const arbitration = (status.output_arbitrations ?? []).find(item =>
    item.schema_version === 1 && item.output === output.logical_input &&
    item.revision === document.revision && item.mode === "shadow" &&
    item.action_sent === false && typeof item.evaluated_at === "string");
  return {output, resolved, mappings, decisions, arbitration};
}

const RULE_REASONS = {
  matched_clause: "Matched clause",
  unresolved_clause: "A condition could not be evaluated",
  missing_required_inputs: "Required readings were unavailable",
  no_matching_clause: "No clause matched",
};

const ARBITRATION_REASONS = {
  priority_selected: "Highest applicable priority selected",
  priority_withheld: "Highest applicable priority withheld",
  priority_conflict: "Conflicting outcomes at the same priority; withheld",
  no_applicable_rule: "No rule matched; withheld",
  inconsistent_snapshot: "Inconsistent evaluation snapshot; withheld",
};

function showArbitration(parent, arbitration, heading = "Final shadow recommendation") {
  if (!arbitration) return;
  const section = element("section", null, "trace-node");
  section.append(element("h3", heading + ": " + arbitration.outcome),
    element("p", ARBITRATION_REASONS[arbitration.reason] ?? arbitration.reason),
    element("p", arbitration.priority == null ? "No selected priority" :
      "Priority: " + arbitration.priority + " (lower wins)"));
  for (const [key, label] of [["selected_rules", "Selected"], ["blocking_rules", "Blocking"],
    ["suppressed_rules", "Suppressed by priority"], ["not_applicable_rules", "Not applicable"]]) {
    if (arbitration[key]?.length) section.append(element("p", label + ": " + arbitration[key].join(", ")));
  }
  section.append(element("p", "Recommendation only. No device command sent."));
  parent.append(section);
}

function showRuleDecisions(diagram, declarations, decisions) {
  if (!decisions.length) {
    diagram.append(element("p", declarations.length
      ? "No rule evaluation has been recorded for this output and configuration yet."
      : "No shadow rule is linked to this output."));
    return;
  }
  const section = element("section", null, "trace-rule-evidence");
  section.append(element("h3", "Last shadow evaluations"),
    element("p", "Recommendations only. These evaluations neither set the output nor send device commands."));
  for (const decision of decisions) {
    const card = element("details", null, "trace-node");
    card.open = decisions.length === 1;
    card.append(element("summary", decision.id + ": " + decision.outcome),
      element("p", (RULE_REASONS[decision.reason] ?? decision.reason)
        + (decision.clause ? " (" + decision.clause + ")" : "")),
      element("p", "Evaluated at: " + decision.evaluated_at),
      element("p", "Configuration: " + decision.revision));
    const inputs = new Map((decision.evidence ?? []).map(item => [item.input_id, item]));
    for (const clause of decision.clauses_evaluated ?? []) {
      const list = element("ul");
      for (const check of clause.checks) {
        const input = inputs.get(check.input_id);
        const actual = input?.value == null ? "unavailable" : String(input.value);
        list.append(element("li", check.input_id + ": " + actual + " " + check.operator
          + " " + String(check.expected) + " — " + check.result));
      }
      card.append(element("strong", "Clause: " + clause.id), list);
    }
    if (decision.required_checked?.length) {
      card.append(element("p", "Required readings checked: " + decision.required_checked.join(", ")));
    }
    const evidence = element("ul");
    for (const input of inputs.values()) {
      const reading = element("li", input.input_id + ": "
        + (input.value == null ? "Unavailable" : String(input.value) + (input.unit ? " " + input.unit : "")));
      reading.append(element("p", "Source: " + (input.source_entity ?? "None selected")
        + (input.source ? " (" + input.source + ")" : "")),
      element("p", "Mapping: " + (input.mapping_id ?? "None selected")),
      element("p", "Observation time: " + (input.observed_at ?? "Not recorded")),
      element("p", "Received at: " + (input.received_at ?? "Not recorded")),
      element("p", "Quality: " + input.quality + " · " + input.selection_reason));
      if (input.observation_id) reading.append(element("p", "Observation ID: " + input.observation_id));
      evidence.append(reading);
    }
    card.append(element("strong", "Readings used at evaluation"), evidence);
    section.append(card);
  }
  diagram.append(section);
}

const METADATA_ATTRIBUTES = new Set([
  "friendly_name", "icon", "entity_picture", "device_class", "state_class",
  "unit_of_measurement", "temperature_unit", "supported_features", "attribution",
]);

function scalarAttributes(entity, state) {
  if (!state || ["unavailable", "unknown"].includes(state.state)) return [];
  const attrs = state.attributes ?? {};
  return Object.keys(attrs).filter(key => {
    const value = attrs[key];
    if (METADATA_ATTRIBUTES.has(key)) return false;
    if (entity.startsWith("weather.") && key === "temperature") {
      return Number.isFinite(value) && ["°C", "°F", "K"].includes(attrs.temperature_unit);
    }
    return Number.isFinite(value) || typeof value === "boolean"
      || (typeof value === "string" && value.trim());
  }).sort();
}

function numericSources(states, query = "") {
  const needle = query.trim().toLowerCase();
  return Object.entries(states).flatMap(([entity, state]) => {
    const available = typeof state.state === "string" && Boolean(state.state.trim())
      && !["unavailable", "unknown"].includes(state.state);
    if (!available && !entity.startsWith("sensor.")) return [];
    const name = state.attributes?.friendly_name || entity;
    const attributes = scalarAttributes(entity, state);
    const attribute = entity.startsWith("weather.") && attributes.includes("temperature")
      ? "temperature" : undefined;
    const label = `${name} (${entity})`;
    return label.toLowerCase().includes(needle) ? [{entity, attribute, label}] : [];
  }).sort((a, b) => Number(b.entity.toLowerCase() === needle)
    - Number(a.entity.toLowerCase() === needle) || a.label.localeCompare(b.label));
}

function numericSourcePicker(readStates, label) {
  const wrapper = element("div");
  const search = element("input");
  search.type = "search";
  search.placeholder = "Friendly name or entity ID";
  search.autocomplete = "off";
  const select = element("select");
  select.setAttribute("aria-label", label);
  const reading = element("select");
  reading.setAttribute("aria-label", "State or attribute");
  const readingField = field("State or attribute", reading);
  readingField.hidden = true;
  wrapper.append(field(`Search ${label.toLowerCase()}`, search), field(label, select), readingField);
  let selected;
  const render = () => {
    const matches = numericSources(readStates(), search.value);
    if (selected && !matches.some(item => item.entity === selected.entity)) {
      matches.unshift(selected);
    }
    const placeholder = element("option", matches.length ? "Choose a source" : "No matching sources");
    placeholder.value = "";
    select.replaceChildren(placeholder);
    for (const source of matches) {
      const option = element("option", source.label);
      option.value = source.entity;
      if (source.attribute) option.dataset.attribute = source.attribute;
      select.append(option);
    }
    select.value = selected?.entity ?? "";
  };
  search.addEventListener("input", render);
  const changed = () => wrapper.dispatchEvent(new Event("input", {bubbles: true}));
  select.addEventListener("change", () => {
    const option = select.selectedOptions[0];
    selected = select.value && option
      ? {entity: select.value, attribute: option.dataset.attribute, label: option.textContent}
      : undefined;
    const state = element("option", "Entity state");
    state.value = "";
    reading.replaceChildren(state);
    for (const key of scalarAttributes(select.value, readStates()[select.value])) {
      const item = element("option", `Attribute: ${key}`);
      item.value = key;
      reading.append(item);
    }
    reading.value = selected?.attribute ?? "";
    readingField.hidden = !selected;
    changed();
  });
  reading.addEventListener("change", changed);
  render();
  return {element: wrapper, get value() { return select.value; },
    get attribute() { return reading.value || undefined; }};
}

function versionText(version) {
  return typeof version === "string" && version.trim() ? version : "Unavailable";
}

function button(label, action) {
  const node = element("button", label);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

function field(label, control) {
  const wrapper = element("label");
  wrapper.append(element("span", label), control);
  return wrapper;
}

function dataTable(headers, rows) {
  const wrap = element("div", null, "table");
  const table = element("table");
  const header = table.createTHead().insertRow();
  for (const label of headers) {
    const cell = element("th", label);
    cell.scope = "col";
    header.append(cell);
  }
  const body = table.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const item of row) {
      const cell = tr.insertCell();
      if (item instanceof Node) cell.append(item);
      else cell.textContent = item ?? "Unavailable";
    }
  }
  wrap.append(table);
  return wrap;
}

function metric(value, unit = "") {
  if (!value?.denominator || value.confidence === "unavailable") return "Unavailable";
  const fraction = (value.numerator / value.denominator * 100).toFixed(1);
  const counts = unit === "duration" ? " monitored time" : `, ${value.numerator}/${value.denominator}`;
  return `${fraction}% (${value.confidence}${counts})`;
}

function jsonBox(data) {
  return element("pre", typeof data === "string" ? data : JSON.stringify(data, null, 2));
}

const STYLE = `
  :host { display: block; color: var(--primary-text-color); background: var(--primary-background-color);
    font: 1rem system-ui, sans-serif; min-height: 100%; }
  header { padding: 1rem 1.25rem .5rem; }
  main { min-width: 0; max-width: 78rem; padding: 1rem; box-sizing: border-box; }
  h1, h2, h3 { line-height: 1.25; }
  .actions { display: flex; flex-wrap: wrap; gap: .5rem; margin-block: .75rem; }
  .panel-layout { display: grid; grid-template-columns: minmax(11rem, 14rem) minmax(0, 1fr);
    gap: 1rem; align-items: start; padding-inline: 1rem; }
  nav { position: sticky; top: 1rem; display: flex; flex-direction: column; gap: .35rem;
    background: var(--card-background-color); border: 1px solid var(--divider-color);
    border-radius: .75rem; padding: .75rem; min-width: 0; max-height: calc(100vh - 2rem); overflow: auto; }
  .nav-group { display: grid; gap: .25rem; min-width: 0; }
  .nav-group h3 { font-size: .9rem; margin: .6rem .4rem .15rem; color: var(--secondary-text-color); }
  nav button { text-align: start; border-color: transparent; background: transparent; min-height: 2.5rem; overflow-wrap: anywhere; }
  .nav-group button { padding-inline-start: 1rem; }
  .nav-toggle { display: none; }
  .summary-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(12rem, 100%), 1fr)); gap: .75rem; margin: 1rem 0; }
  .summary-card { display: flex; flex-direction: column; gap: .35rem; padding: 1rem; text-align: start;
    background: var(--card-background-color); min-width: 0; border: 1px solid var(--divider-color); }
  .summary-card strong { font-size: 2rem; line-height: 1.1; font-variant-numeric: tabular-nums; }
  .summary-card span { overflow-wrap: anywhere; }
  .summary-card small { color: var(--secondary-text-color); }
  .summary-card[data-attention="true"] { border-inline-start: .3rem solid var(--error-color, #c62828); }
  .summary-card[aria-expanded="true"] { outline: 2px solid var(--primary-color); outline-offset: 1px; }
  .summary-detail { padding: .8rem; border: 1px solid var(--divider-color); border-radius: .65rem; overflow-wrap: anywhere; }
  @media (max-width: 760px) {
    .panel-layout { grid-template-columns: minmax(0, 1fr); padding-inline: .5rem; gap: .25rem; }
    nav { position: static; max-height: none; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(9rem, 100%), 1fr)); }
    .nav-toggle { display: inline-block; justify-self: start; }
    nav[data-collapsed="true"] { display: none; }
    main { padding: .5rem; }
  }
  button, input, select, textarea { font: inherit; color: inherit; background: var(--card-background-color);
    border: 1px solid var(--secondary-text-color); border-radius: .5rem; padding: .55rem .7rem; }
  button { cursor: pointer; }
  button[aria-current] { font-weight: bold; border: 2px solid var(--primary-color); }
  button:focus-visible, select:focus-visible, textarea:focus-visible, input:focus-visible {
    outline: 2px solid var(--primary-color); outline-offset: 3px; }
  .versions { margin-block: .35rem .75rem; color: var(--secondary-text-color); }
  .versions dl { display: flex; flex-wrap: wrap; gap: .35rem .9rem; margin: .5rem 0 0; }
  .versions dl div { display: flex; flex-wrap: wrap; gap: .2rem .35rem; }
  .versions dd { margin: 0; overflow-wrap: anywhere; }
  p[role=status] { min-height: 1.3em; margin: 0; color: var(--secondary-text-color); }
  .trace-diagram { margin-block: 1rem; overflow-wrap: anywhere; }
  .trace-branches { list-style: none; margin: 0; padding-inline-start: 0; }
  .trace-branches li { display: grid; grid-template-columns: minmax(0, 1fr) auto minmax(0, 2fr);
    align-items: center; gap: .75rem; margin-block: .75rem; }
  .trace-node { border: 1px solid var(--divider-color); border-radius: .55rem; padding: .75rem; }
  .trace-node p { margin: .3rem 0 0; }
  .trace-selected .trace-node { border: 2px solid var(--primary-color); }
  @media (max-width: 570px) {
    .trace-branches li { grid-template-columns: minmax(0, 1fr); gap: .3rem; }
    .trace-arrow { justify-self: center; transform: rotate(90deg); }
  }
  .table { overflow: auto; }
  table { width: 100%; border-collapse: collapse; }
  td, th { text-align: start; padding: .65rem; border-bottom: 1px solid var(--divider-color); }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; padding: 1rem;
    background: var(--card-background-color); border-radius: .5rem; max-height: 26rem; overflow: auto; }
  textarea { box-sizing: border-box; width: 100%; resize: vertical; }
  label[hidden] { display: none; }
  label { display: grid; margin-block: .5rem; gap: .35rem; }
  main[data-tab="EDE Connections"] { overflow-wrap: anywhere; }
  main[data-tab="EDE Connections"] label { min-width: 0; grid-template-columns: minmax(0, 1fr); }
  main[data-tab="EDE Connections"] input, main[data-tab="EDE Connections"] select,
  main[data-tab="EDE Connections"] textarea, main[data-tab="EDE Connections"] button {
    min-width: 0; max-width: 100%; box-sizing: border-box; white-space: normal;
  }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(17rem, 100%), 1fr)); gap: .75rem; }
  article, details { padding: .85rem; margin: .5rem 0; background: var(--card-background-color);
    border: 1px solid var(--divider-color); border-radius: .7rem; }
  summary { cursor: pointer; }
  a { color: var(--primary-color); }
  .source-card h3 { margin-block: 0 .35rem; }
  .sensor-preview { border-inline-start: .3rem solid var(--primary-color); }
  .mapping-layout { display: grid; grid-template-columns: minmax(0, .85fr) minmax(0, 1.25fr)
    minmax(5rem, .45fr) minmax(0, 1.25fr) minmax(0, .85fr); gap: .65rem; align-items: start; }
  .mapping-config, .mapping-value { min-width: 0; border: 1px solid var(--divider-color);
    border-radius: .55rem; padding: .65rem; overflow-wrap: anywhere; }
  .mapping-config input:not([type="checkbox"]), .mapping-config select {
    box-sizing: border-box; max-width: 100%; width: 100%; }
  .mapping-layout h4 { margin: 0 0 .6rem; }
  .mapping-value pre { margin: .3rem 0 0; font-size: .85rem; max-height: 13rem; padding: .4rem; }
  .mapping-wire { align-self: center; border-top: .22rem solid var(--divider-color);
    padding: .45rem 0; text-align: center; overflow-wrap: anywhere; }
  .mapping-wire[data-validation="good"] { border-color: var(--success-color, #2e7d32); }
  .mapping-wire[data-validation="bad"] { border-color: var(--error-color, #c62828); }
  .saved-mapping-values { display: grid; gap: .65rem; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  @media (max-width: 980px) {
    .mapping-layout { grid-template-columns: minmax(0, 1fr) minmax(3.5rem, .28fr) minmax(0, 1fr); }
    .mapping-config { grid-row: 1; }
    .mapping-wire { grid-column: 2; grid-row: 1; }
    .mapping-value { grid-row: 2; }
    .mapping-value:last-child { grid-column: 3; }
    .saved-mapping-values .mapping-value { grid-row: auto; grid-column: auto; }
  }
  @media (max-width: 540px) {
    .mapping-layout, .saved-mapping-values { grid-template-columns: minmax(0, 1fr); }
    .mapping-layout > *, .saved-mapping-values > * { grid-column: auto; grid-row: auto; }
  }
  .rule-editor, .rule-editor fieldset, .rule-condition { min-width: 0; overflow-wrap: anywhere; }
  .rule-editor fieldset { margin: .75rem 0; }
  .rule-editor label { display: flex; gap: .5rem; flex-wrap: wrap; align-items: center; margin: .35rem 0; }
  .rule-editor input:not([type="checkbox"]), .rule-editor select { min-width: 0; max-width: 100%; }
  .rule-result { margin-top: .75rem; }
  .add-input, .input-preview, .add-calculation { overflow-wrap: anywhere; min-width: 0; }
  .add-calculation label { grid-template-columns: minmax(0, 1fr); min-width: 0; }
  .add-calculation input, .add-calculation select, .add-calculation button {
    min-width: 0; max-width: 100%; box-sizing: border-box; white-space: normal;
  }
`;

function ruleDraftFromSaved(rule, revision) {
  return {id: rule.id, editId: rule.id, baseRevision: revision, dirty: false,
    output: rule.output, priority: String(rule.priority ?? 100), required: [...rule.required_inputs],
    usedClauseIds: new Set(rule.clauses.map(clause => clause.id)),
    clauses: rule.clauses.map(clause => ({id: clause.id, outcome: clause.outcome,
      conditions: clause.when.map(check => ({input: check.input, op: check.op,
        value: String(check.value), allowEmpty: check.value === ""}))}))};
}

function newRuleClause(draft) {
  const clause = {outcome: "decline", conditions: [{input: "", op: "eq", value: ""}]};
  if (draft?.editId) {
    let number = 1;
    while (draft.usedClauseIds.has("clause_" + number)) number++;
    clause.id = "clause_" + number;
    draft.usedClauseIds.add(clause.id);
  }
  return clause;
}

class EDEMonitoringPanel extends HTMLElement {
  #hass;
  #entry;
  #loading = false;
  #connectionsLoading = false;
  #historyLoading = false;
  #connections;
  #connectionsBusy = false;
  #tab = "Summary";
  #summaryDocument;
  #summarySelection;
  #navOpen = true;
  #navToggle;
  #status = {};
  #inputsDocument;
  #draft;
  #ruleDocument;
  #ruleDraft;
  #rulePreview;
  #ruleBusy = false;
  #traceDocument;
  #traceOutput;
  #candidate;
  #selectedInput;
  #message;
  #main;
  #nav;
  #versions;
  #timer;
  #liveMappings = new Set();

  constructor() {
    super();
    const root = this.attachShadow({mode: "open"});
    root.append(element("style", STYLE));
    const header = element("header");
    header.append(element("h1", "Environmental Decision Engine"));
    this.#versions = element("section", null, "versions");
    this.#versions.setAttribute("aria-label", "EDE version information");
    header.append(this.#versions);
    this.#renderVersions();
    this.#nav = element("nav");
    this.#nav.setAttribute("aria-label", "EDE views");
    this.#nav.id = "ede-navigation";
    this.#navToggle = button("Sections", () => {
      this.#navOpen = !this.#navOpen;
      this.#updateNavVisibility();
    });
    this.#navToggle.className = "nav-toggle";
    this.#navToggle.setAttribute("aria-controls", "ede-navigation");
    this.#message = element("p");
    this.#message.setAttribute("role", "status");
    header.append(this.#message);
    this.#main = element("main");
    const layout = element("div", null, "panel-layout");
    layout.append(this.#navToggle, this.#nav, this.#main);
    root.append(header, layout);
    this.#updateNavVisibility();
    this.#render();
  }

  connectedCallback() {
    if (!this.#timer) this.#timer = window.setInterval(() => {
      if (this.#tab === "Fault simulation" && this.#entry) void this._simulationRefresh();
      for (const update of this.#liveMappings) update();
    }, 2000);
  }

  disconnectedCallback() {
    window.clearInterval(this.#timer);
    this.#timer = undefined;
  }

  set hass(value) {
    const initial = !this.#hass;
    this.#hass = value;
    if (initial && this.#entry) void this.#refresh();
    for (const update of this.#liveMappings) update();
  }

  set panel(value) {
    const next = value?.config?.entry_id;
    this.#renderVersions(value?.config?.versions);
    if (next && next !== this.#entry) {
      this.#entry = next;
      const previousTab = sessionStorage.getItem(`ede-tab:${next}`);
      this.#tab = TABS.includes(previousTab) ? previousTab : "Summary";
      this.#summaryDocument = undefined;
      this.#summarySelection = undefined;
      this.#status = {};
      this.#ruleDocument = undefined;
      this.#ruleDraft = undefined;
      this.#rulePreview = undefined;
      this.#ruleBusy = false;
      this.#inputsDocument = undefined;
      this.#draft = undefined;
      this.#traceDocument = undefined;
      this.#traceOutput = undefined;
      this.#candidate = undefined;
      this.#selectedInput = undefined;
      if (this.#hass) void this.#refresh();
    }
  }

  async #request(operation, args = {}) {
    return this.#hass.callWS({type: "ede/panel", entry_id: this.#entry, operation, ...args});
  }

  async #run(action) {
    try {
      this.#message.textContent = "";
      await action();
    } catch (err) {
      this.#message.textContent = err?.message || "EDE could not complete the request.";
    }
  }

  async #refresh() {
    // Connection approval and recovery must not wait for monitoring history.
    if (this.#tab === "EDE Connections") {
      if (this.#connectionsLoading) return;
      this.#connectionsLoading = true;
      const entry = this.#entry;
      try {
        await this.#run(async () => {
          const info = await this.#request("connections");
          if (entry !== this.#entry || this.#tab !== "EDE Connections") return;
          this.#connections = info;
          this.#render();
        });
      } finally {
        this.#connectionsLoading = false;
        if (entry !== this.#entry && this.#tab === "EDE Connections") void this.#refresh();
      }
      return;
    }
    if (this.#tab === "Reliability history") {
      if (this.#historyLoading) return;
      this.#historyLoading = true;
      const entry = this.#entry;
      try {
        await this.#run(async () => {
          const status = await this.#request("status", {include_history: true});
          if (entry !== this.#entry || this.#tab !== "Reliability history") return;
          this.#status = status;
          this.#render();
        });
      } finally {
        this.#historyLoading = false;
        if (entry !== this.#entry && this.#tab === "Reliability history") void this.#refresh();
      }
      return;
    }
    if (this.#loading) return;
    this.#loading = true;
    const entry = this.#entry;
    const viewedTab = this.#tab;
    await this.#run(async () => {
      const status = await this.#request("status", {include_history: false});
      if (entry !== this.#entry || viewedTab !== this.#tab) return;
      this.#status = status;
      if (this.#tab === "Summary") {
        const {document} = await this.#request("export");
        if (entry !== this.#entry) return;
        this.#summaryDocument = document;
      } else if (this.#tab === "Inputs") {
        const {document} = await this.#request("export");
        if (entry !== this.#entry) return;
        this.#inputsDocument = document;
      } else if (this.#tab === "Rule Manager") {
        const {document} = await this.#request("export");
        if (entry !== this.#entry) return;
        if (this.#ruleDocument?.revision !== document.revision) this.#rulePreview = undefined;
        this.#ruleDocument = document;
      } else if (this.#tab === "Decision trace") {
        const {document} = await this.#request("export");
        if (entry !== this.#entry) return;
        this.#traceDocument = document;
      } else if (["Settings", "Input mappings"].includes(this.#tab) && !this.#draft) {
        const {document} = await this.#request("export");
        if (entry !== this.#entry) return;
        this.#draft = document;
        this.#selectedInput = document.logical_inputs[0]?.identifier;
      }
      // A response from a previous view must not replace an editor opened elsewhere.
      if (entry === this.#entry && viewedTab === this.#tab) this.#render();
    });
    this.#loading = false;
    if (entry !== this.#entry || (viewedTab !== this.#tab && !["EDE Connections", "Reliability history"].includes(this.#tab))) {
      void this.#refresh();
    }
  }

  async #copy(value, label) {
    await this.#run(async () => {
      await navigator.clipboard.writeText(value);
      this.#message.textContent = `${label} copied.`;
    });
  }

  #showRules() {
    this.#main.append(element("p",
      "Create or edit a shadow rule. Preview shows what it would recommend using recent readings. No device commands are sent."));
    const doc = this.#ruleDocument;
    if (!doc) {
      this.#main.append(element("p", "Loading rule inputs. Use Refresh if they do not appear."));
      return;
    }
    if (this.#status.external_domain_review_required?.length) {
      this.#main.append(element("p", "External application configuration requires review: " +
        this.#status.external_domain_review_required.join(", ") +
        ". Settings retained; no application policy is executed by EDE."));
    }
    const rules = doc.rules ?? [];
    if (!this.#ruleDraft || (!this.#ruleDraft.dirty && !this.#ruleDraft.editId &&
        this.#ruleDraft.baseRevision !== doc.revision)) {
      this.#ruleDraft = {id: "", output: "", priority: "100", required: [], clauses: [newRuleClause()],
        baseRevision: doc.revision, dirty: false};
    }
    const draft = this.#ruleDraft;
    const stale = draft.baseRevision !== doc.revision;
    if (rules.length) {
      const list = element("ul");
      for (const rule of [...rules].sort((a,b) => (a.priority ?? 100) - (b.priority ?? 100) || a.id.localeCompare(b.id))) {
        const line = element("li");
        const edit = button("Edit " + rule.id, () => {
          if (this.#ruleBusy) return;
          if (draft.dirty || stale) {
            this.#message.textContent = "Discard the current draft before opening another rule.";
            return;
          }
          this.#ruleDraft = ruleDraftFromSaved(rule, doc.revision);
          this.#rulePreview = undefined;
          this.#render();
        });
        edit.disabled = this.#ruleBusy;
        line.append(element("span", rule.id + " • " + rule.output), edit);
        line.append(element("span", " · Priority " + (rule.priority ?? 100)));
        list.append(line);
      }
      this.#main.append(element("h3", "Saved rules"), list);
      if (this.#status.revision === doc.revision) {
        for (const arbitration of this.#status.output_arbitrations ?? []) {
          if (arbitration.revision === doc.revision && arbitration.action_sent === false &&
              arbitration.mode === "shadow" && arbitration.schema_version === 1)
            showArbitration(this.#main, arbitration, "Output " + arbitration.output);
        }
      }
    }
    const discard = button("Discard draft", () => {
      this.#ruleDraft = undefined;
      this.#rulePreview = undefined;
      this.#message.textContent = "Draft discarded. No saved rule changed.";
      this.#render();
    });
    discard.disabled = this.#ruleBusy;
    if (draft.editId || draft.dirty || stale) this.#main.append(discard);
    if (stale) this.#main.append(element("p", "Configuration changed. Your draft is retained, but it cannot be saved or previewed against a different revision. Discard and reopen the rule."));
    const oldReferences = new Set(draft.editId ? [draft.output, ...draft.required,
      ...draft.clauses.flatMap(clause => clause.conditions.map(check => check.input))] : []);
    const inputs = doc.logical_inputs.filter(item => oldReferences.has(item.identifier) ||
      (doc.source_mappings ?? []).some(mapping => mapping.logical_input_id === item.identifier));
    const outputs = inputs.filter(item => item.publication?.enabled !== false);
    if (!outputs.length || (!draft.editId && rules.length >= 16)) {
      this.#main.append(element("p", outputs.length ?
        "This instance already has the maximum of 16 rules. You can still edit a saved rule." :
        "Create a published input mapping before adding your first rule."));
      return;
    }
    const newCondition = () => ({input: "", op: "eq", value: ""});
    const apply = (object, key, value, redraw = false) => {
      object[key] = value;
      draft.dirty = true;
      this.#rulePreview = undefined;
      save.disabled = true;
      result.replaceChildren();
      if (redraw) this.#render();
    };
    const select = (choices, value, change) => {
      const node = element("select");
      for (const [id, label] of choices) {
        const option = element("option", label);
        option.value = id;
        node.append(option);
      }
      node.value = value;
      node.addEventListener("change", () => change(node.value));
      return node;
    };
    const name = item => (item.display_name && item.display_name !== item.identifier ?
      item.display_name + " • " : "") + item.identifier;
    const inputChoices = [["", "Select an input"], ...inputs.map(item => [item.identifier, name(item)])];
    const textInput = (value, update, type = "text") => {
      const node = element("input");
      node.type = type;
      if (type === "number") node.step = "any";
      node.value = value;
      node.addEventListener("input", () => update(node.value));
      return node;
    };
    const editor = element("fieldset", null, "rule-editor");
    editor.disabled = this.#ruleBusy || stale;
    const idControl = textInput(draft.id, value => apply(draft, "id", value));
    idControl.readOnly = Boolean(draft.editId);
    editor.append(element("legend", draft.editId ? "Edit shadow rule" : "New shadow rule"),
      field("Rule ID (lowercase letters, numbers and underscores)", idControl),
      field("Published output", select([["", "Select an output"], ...outputs.map(item =>
        [item.identifier, name(item)])], draft.output, value => apply(draft, "output", value))));
    const required = element("fieldset");
    required.append(element("legend", "Readings required before recommending"),
      element("p", "Choose at least one. If any is unavailable, EDE won’t recommend."));
    for (const item of inputs) {
      const box = element("input");
      box.type = "checkbox";
      box.checked = draft.required.includes(item.identifier);
      box.addEventListener("change", () => apply(draft, "required", box.checked ?
        [...draft.required, item.identifier] : draft.required.filter(id => id !== item.identifier)));
      required.append(field(name(item), box));
    }
    editor.append(required, element("p", "Clauses run from top to bottom. All conditions in a clause must match."));
    draft.clauses.forEach((clause, index) => {
      const group = element("fieldset");
      const number = index + 1;
      group.append(element("legend", "Clause " + number));
      const order = (delta, label) => button(label + " clause " + number, () => {
        const clauses = [...draft.clauses];
        [clauses[index], clauses[index + delta]] = [clauses[index + delta], clauses[index]];
        apply(draft, "clauses", clauses, true);
      });
      if (index > 0) group.append(order(-1, "Move up"));
      if (number < draft.clauses.length) group.append(order(1, "Move down"));
      if (draft.clauses.length > 1) group.append(button("Remove clause " + number, () =>
        apply(draft, "clauses", draft.clauses.filter(item => item !== clause), true)));
      group.append(field("Outcome for clause " + number, select(
        [["recommend", "Recommend"], ["decline", "Decline"], ["withhold", "Withhold"]],
        clause.outcome, value => apply(clause, "outcome", value))));
      clause.conditions.forEach((condition, ci) => {
        const label = "clause " + number + ", condition " + (ci + 1);
        const row = element("div", null, "rule-condition");
        const updateInput = value => {
          condition.op = "eq";
          condition.value = "";
          condition.allowEmpty = false;
          apply(condition, "input", value, true);
        };
        row.append(field("Input for " + label, select(inputChoices, condition.input, updateInput)));
        const input = inputs.find(item => item.identifier === condition.input);
        if (input) {
          const comparisons = [["eq", "Equals"], ["ne", "Does not equal"]];
          if (input.data_type === "number") comparisons.push(
            ["lt", "Less than"], ["le", "At most"], ["gt", "Greater than"], ["ge", "At least"]);
          row.append(field("Comparison for " + label, select(comparisons, condition.op,
            value => apply(condition, "op", value))));
          const choices = input.data_type === "boolean" ? [["true", "On / true"], ["false", "Off / false"]] :
            input.data_type === "categorical" ? (input.allowed_values ?? []).map(value => [value, value]) : null;
          const change = value => apply(condition, "value", value);
          const valueControl = choices ? select([["", "Select a value"], ...choices],
            condition.value, change) : textInput(condition.value, change,
            input.data_type === "number" ? "number" : "text");
          row.append(field("Value for " + label + (input.unit ? " (" + input.unit + ")" : ""), valueControl));
        }
        if (clause.conditions.length > 1) row.append(button("Remove " + label, () =>
          apply(clause, "conditions", clause.conditions.filter(item => item !== condition), true)));
        group.append(row);
      });
      if (clause.conditions.length < 8) group.append(button("Add condition to clause " + number, () =>
        apply(clause, "conditions", [...clause.conditions, newCondition()], true)));
      editor.append(group);
    });
    if (draft.clauses.length < 16) editor.append(button("Add clause", () =>
      apply(draft, "clauses", [...draft.clauses, newRuleClause(draft)], true)));
    const priority = textInput(draft.priority ?? "100", value => apply(draft, "priority", value), "number");
    priority.min = "1"; priority.max = "1000"; priority.step = "1";
    editor.append(field("Rule priority (1 highest, 1000 lowest)", priority),
      element("p", "A higher-priority rule that is unresolved blocks a lower-priority recommendation. Equal-priority conflicting decisions are withheld."));
    const makeRule = () => {
      if (!/^[a-z][a-z0-9_]*$/.test(draft.id.trim())) throw Error("Enter a valid Rule ID.");
      if (!outputs.some(item => item.identifier === draft.output)) throw Error("Select a published output.");
      if (!draft.required.length) throw Error("Choose at least one required reading.");
      const rank = Number(draft.priority ?? "100");
      if (!Number.isInteger(rank) || rank < 1 || rank > 1000) throw Error("Rule priority must be a whole number between 1 and 1000.");
      return {id: draft.editId ?? draft.id.trim(), mode: "shadow", output: draft.output,
        priority: rank, required_inputs: draft.required,
        clauses: draft.clauses.map((clause, index) => ({id: clause.id ?? "clause_" + (index + 1), outcome: clause.outcome,
          when: clause.conditions.map((condition, ci) => {
            const input = inputs.find(item => item.identifier === condition.input);
            if (!input || (condition.value === "" && !condition.allowEmpty)) throw Error("Complete clause " + (index + 1) +
              ", condition " + (ci + 1) + ".");
            const value = input.data_type === "number" ? Number(condition.value) :
              input.data_type === "boolean" ? condition.value === "true" : condition.value;
            if (typeof value === "number" && !Number.isFinite(value)) throw Error("Enter a finite number.");
            return {input: condition.input, op: condition.op, value};
          })}))};
    };
    const result = element("section", null, "rule-result");
    result.setAttribute("aria-live", "polite");
    const candidate = this.#rulePreview;
    if (candidate) {
      const decision = candidate.decision;
      const labels = {recommend: "Recommend", decline: "Decline", withhold: "Withhold"};
      const reasons = {matched_clause: "A clause matched.", unresolved_clause: "A higher-priority clause could not be evaluated.",
        missing_required_inputs: "A required reading was unavailable.", no_matching_clause: "No clause matched."};
      result.append(element("h3", "Preview: " + (labels[decision.outcome] ?? decision.outcome)),
        element("p", (reasons[decision.reason] ?? decision.reason) +
          (decision.clause ? " Clause " + (draft.clauses.findIndex((clause, index) =>
            (clause.id ?? "clause_" + (index + 1)) === decision.clause) + 1) + "." : "")),
        element("p", "Evaluated at " + new Date(decision.evaluated_at).toLocaleString() + ". No device command sent."));
      if (decision.unavailable_inputs?.length) result.append(element("p",
        "Unavailable: " + decision.unavailable_inputs.join(", ")));
      if (decision.evidence?.length) {
        const list = element("ul");
        for (const item of decision.evidence) list.append(element("li", item.input_id + ": " +
          (item.value == null ? "Unavailable" : String(item.value) + (item.unit ? " " + item.unit : "")) +
          (item.source_entity ? " from " + item.source_entity : "") +
          (item.observed_at ? " at " + new Date(item.observed_at).toLocaleString() : "")));
        result.append(element("h4", "Readings consulted"), list);
      }
      showArbitration(result, decision.arbitration, "Final recommendation for this draft");
      const checks = element("ol");
      for (const clause of draft.clauses.keys()) {
        const id = draft.clauses[clause].id ?? "clause_" + (clause + 1);
        const evaluated = decision.clauses_evaluated?.find(item => item.id === id);
        checks.append(element("li", evaluated ? evaluated.checks.map(item =>
          item.input_id + ": " + item.result).join("; ") : "Not evaluated"));
      }
      result.append(element("h4", "Clause checks in order"), checks);
    }
    const sendRule = operation => this.#run(async () => {
      if (this.#ruleBusy || stale) return;
      const rule = makeRule();
      const entry = this.#entry;
      const confirmation = this.#rulePreview?.confirmation;
      if (operation === "save_shadow_rule" && !confirmation) return;
      this.#rulePreview = undefined;
      this.#ruleBusy = true;
      this.#render();
      try {
        const response = await this.#request(operation, {rule, base_revision: draft.baseRevision,
          ...(draft.editId ? {edit_rule_id: draft.editId} : {}),
          ...(operation === "save_shadow_rule" ? {confirmation} : {})});
        if (entry !== this.#entry || draft !== this.#ruleDraft) return;
        if (operation === "preview_shadow_rule") {
          if (this.#ruleDocument?.revision === response.base_revision) this.#rulePreview = response;
        } else {
          this.#ruleDraft = undefined;
          this.#traceDocument = undefined;
          this.#draft = undefined;
          this.#ruleDocument = undefined;
          await this.#refresh();
          this.#message.textContent = (draft.editId ? "Shadow rule updated." : "Shadow rule saved.") +
            " Open Decision trace to review its observations.";
        }
      } finally {
        if (entry === this.#entry) {
          this.#ruleBusy = false;
          this.#render();
        }
      }
    });
    const save = button("Save shadow rule", () => sendRule("save_shadow_rule"));
    save.disabled = !candidate;
    editor.append(button("Preview shadow rule", () => sendRule("preview_shadow_rule")), save, result);
    this.#main.append(editor);
  }

  #renderVersions(versions) {
    const release = element("p", `EDE version: ${versionText(versions?.release)}`);
    const components = element("dl");
    for (const [key, label] of [
      ["integration_layer", "Integration layer"],
      ["mapping_layer", "Mapping layer"],
      ["fault_simulator", "Fault simulator"],
    ]) {
      const item = element("div");
      item.append(element("dt", label), element("dd", versionText(versions?.[key])));
      components.append(item);
    }
    this.#versions.replaceChildren(release, components);
  }

  #updateNavVisibility() {
    this.#nav.setAttribute("data-collapsed", String(!this.#navOpen));
    this.#navToggle.setAttribute("aria-expanded", String(this.#navOpen));
  }

  #navigate(tab) {
    if (tab === this.#tab) return;
    this.#tab = tab;
    // Do not expose a cached editable Inputs view before its refreshed export arrives.
    // Otherwise a late refresh can destroy a registration form just opened by the user.
    if (tab === "Inputs") this.#inputsDocument = undefined;
    if (tab === "EDE Connections") this.#connections = undefined;
    if (tab === "Rule Manager") this.#ruleDocument = undefined;
    if (this.#entry) sessionStorage.setItem(`ede-tab:${this.#entry}`, tab);
    this.#render();
    if (["Summary", "Inputs", "Rule Manager", "Decision trace", "EDE Connections", "Reliability history"].includes(tab)) void this.#refresh();
    if (tab === "Fault simulation") void this._simulationRefresh();
    if ((tab === "Settings" || tab === "Input mappings") && !this.#draft) void this.#loadDraft();
  }

  #showSummary() {
    const model = summaryModel(this.#status, this.#summaryDocument);
    if (!model) {
      this.#main.append(element("p", "Waiting for current configuration and monitoring evidence. Refresh to retry."));
      return;
    }
    const {incidents, rules, unprotected, impaired, stale24, stale48, unknown, checked} = model;
    if (!(this.#summaryDocument.logical_inputs ?? []).length) {
      this.#main.append(element("p", "No inputs are configured. Register the first reading using Inputs, then create its mapping."));
    }
    const reportRows = rows => rows.map(row => [row.entity, row.reported ?? "No report recorded",
      row.hours == null ? "Unknown" : row.hours.toFixed(1) + " h"]);
    const inputRows = rows => rows.map(row => [row.name, row.id, row.distinct ?? "Multiple configured", row.independent]);
    const cards = [
      ["incidents", "Outstanding incidents", incidents.length, "Active incidents (including acknowledged; up to 100 returned)",
        ["Category", "Severity", "Incident", "Acknowledged"], incidents.map(i => [i.category, i.severity, i.incident_id, i.ack ? "Yes" : "No"]), "Incidents", true],
      ["rules", "Current shadow rules", rules.length, "Saved rules and latest decisions; no device control",
        ["Rule", "Output", "Outcome", "Reason", "Evaluated"], rules.map(r => [r.id, r.output, r.outcome, r.reason, r.evaluated]), "Rule Manager", false],
      ["unprotected", "No backup configured", unprotected.length, "Logical inputs with fewer than two distinct physical sources",
        ["Input", "ID", "Configured sources", "Eligible source groups"], inputRows(unprotected), "Input mappings", true],
      ["impaired", "Redundancy unavailable", impaired.length, "Multiple sources configured, fewer than two eligible source groups",
        ["Input", "ID", "Configured sources", "Eligible source groups"], inputRows(impaired), "Source health", true],
      ["stale24", "No check-in ≥24h", stale24.length, "Includes the 48-hour group",
        ["Source entity", "Last EDE report", "Age"], reportRows(stale24), "Source health", true],
      ["stale48", "No check-in ≥48h", stale48.length, "Known last report at least 48 hours ago",
        ["Source entity", "Last EDE report", "Age"], reportRows(stale48), "Source health", true],
      ["unknown", "Check-in unknown", unknown.length, "No reliable report timestamp in this monitoring session",
        ["Source entity", "Last EDE report", "Age"], reportRows(unknown), "Source health", true],
    ];
    this.#main.append(element("p", `Monitoring snapshot: ${new Date(model.through).toLocaleString()} · ${checked.length} distinct mapped source entities`));
    const grid = element("section", null, "summary-grid");
    grid.setAttribute("aria-label", "Operational summary");
    const detail = element("section", null, "summary-detail");
    detail.id = "ede-summary-records";
    const show = key => {
      this.#summarySelection = key;
      for (const control of grid.children) control.setAttribute("aria-expanded", String(control.dataset.key === key));
      detail.replaceChildren();
      const card = cards.find(item => item[0] === key);
      if (!card) {
        detail.append(element("p", "Select a card to view the corresponding records."));
        return;
      }
      const [,title,count,,headers,rows,target] = card;
      detail.append(element("h3", title + " · " + count),
        rows.length ? dataTable(headers, rows) : element("p", "No matching records."),
        button("Open " + target, () => this.#navigate(target)));
    };
    for (const [key,title,count,hint,,,,attention] of cards) {
      const control = button("", () => show(this.#summarySelection === key ? undefined : key));
      control.className = "summary-card";
      control.dataset.key = key;
      control.setAttribute("data-attention", String(attention && count > 0));
      control.setAttribute("aria-controls", "ede-summary-records");
      control.append(element("span", title), element("strong", count), element("small", hint));
      grid.append(control);
    }
    this.#main.append(grid, detail);
    show(this.#summarySelection);
  }

  #render() {
    this.#nav.replaceChildren();
    const controlFor = tab => {
      const control = button(tab, () => this.#navigate(tab));
      if (tab === this.#tab) control.setAttribute("aria-current", "page");
      return control;
    };
    this.#nav.append(controlFor("Summary"));
    for (const group of NAV_GROUPS) {
      const section = element("section", null, "nav-group");
      section.setAttribute("aria-label", group.label);
      section.append(element("h3", group.label), ...group.views.map(controlFor));
      this.#nav.append(section);
    }
    this.#liveMappings.clear();
    this.#main.setAttribute("data-tab", this.#tab);
    this.#main.replaceChildren(element("h2", this.#tab));
    if (this.#status.error) this.#main.append(element("p", this.#status.error));
    if (this.#tab !== "EDE Connections" && this.#status.observation_pending === true) {
      this.#main.append(element("p", "Observation backlog: showing the last completed snapshot, not a current decision. Refresh after processing catches up."));
    }
    if (!["Input mappings", "Settings"].includes(this.#tab)) {
      this.#main.append(button("Refresh", () => this.#refresh()));
    }
    const {sources = [], inputs = [], entities = [], incidents = [], diagnostics = []} = this.#status;
    switch (this.#tab) {
      case "Summary":
        this.#showSummary();
        break;
      case "EDE Connections":
        this.#showConnections();
        break;
      case "Inputs":
        this.#inputList();
        break;
      case "Input mappings":
        this.#mappings();
        break;
      case "Rule Manager":
        this.#showRules();
        break;
      case "Decision trace":
        this.#showTrace();
        break;
      case "Source health":
        this.#main.append(dataTable(
          ["Source", "Integration", "Entity", "Health", "Evidence", "Expected interval", "Last report", "Last usable observation",
            "Last poll attempt", "Last successful poll", "Last error", "Monitoring"],
          sources.map(s => [s.physical_source, s.integration, s.entity, s.health, s.evidence,
            s.expected_seconds && `${s.expected_seconds} s`, s.last_reported, s.last_observation,
            s.last_poll_attempt, s.last_successful_poll, s.last_error,
            button(s.health === "paused" ? "Resume" : "Pause", () => this.#run(async () => {
              const paused = s.health !== "paused";
              if (paused && !window.confirm(`Pause monitoring ${s.entity}? This can change the live resolved EDE entity.`)) return;
              await this.#request("pause_source", {identifier: s.mapping, paused});
              await this.#refresh();
            }))]),
        ));
        break;
      case "Resolved entities":
        this.#main.append(dataTable(["Name", "Entity", "Component", "Value", "Copy"], entities.map(e => [
          e.name, e.entity_id, e.owner, e.state?.available ? e.state?.value : null,
          e.entity_id ? button("Copy entity ID", () => this.#copy(e.entity_id, "Entity ID")) : null,
        ])));
        this.#main.append(dataTable(["Logical input", "Preferred", "Selected", "Quality", "Selection"], inputs.map(i => [
          i.logical_input, i.preferred, i.selected, i.quality, i.reason,
        ])));
        break;
      case "Reliability history":
        if (this.#status.history_complete !== true || this.#status.history_error || sources.some(s => !s.reliability) || inputs.some(i => !i.history)) {
          this.#main.append(element("p", this.#status.history_error || "Loading historical summary. Refresh if necessary."));
          break;
        }
        this.#main.append(dataTable(
          ["Source", "Period", "Delivery", "Request success", "Coverage", "Reports", "Provider timestamps"],
          sources.flatMap(s => Object.entries(s.reliability).map(([period, r]) => [
            s.physical_source, period, metric(r.delivery), metric(r.request_success),
            metric(r.coverage, "duration"), r.entity_reports, r.provider_timestamps,
          ])),
        ));
        this.#main.append(dataTable(
          ["Logical input", "Period", "Availability", "Preferred", "Fallback", "Redundancy", "Failovers", "Recoveries"],
          inputs.flatMap(i => Object.entries(i.history).map(([period, r]) => [
            i.logical_input, period, metric(r.availability, "duration"),
            metric(r.primary_utilisation, "duration"), metric(r.fallback_utilisation, "duration"),
            metric(r.redundancy_coverage, "duration"), r.failovers, r.recoveries,
          ])),
        ));
        for (const i of inputs) {
          const details = element("details");
          details.append(element("summary", `Recent transitions · ${i.logical_input}`),
            jsonBox(i.history.today.switches.slice(-10)));
          this.#main.append(details);
        }
        break;
      case "Active fallback sources":
        this.#main.append(dataTable(["Logical input", "Preferred", "Active fallback", "Alternatives"],
          inputs.filter(i => i.fallback).map(i => [
            i.logical_input, i.preferred, i.selected, i.sources.map(s => `${s.physical_source_id} (${s.reason})`).join(", "),
          ])));
        break;
      case "Incidents":
        this.#main.append(dataTable(["Category", "Severity", "Incident", "Parent", "Acknowledgement"], incidents.map(i => [
          i.category, i.severity, i.incident_id, i.parent_id,
          i.ack ? "Acknowledged" : button("Acknowledge", () => this.#run(async () => {
            await this.#request("acknowledge", {identifier: i.incident_id});
            await this.#refresh();
          })),
        ])));
        break;
      case "Diagnostics":
        this.#main.append(element("p", "Rule context will be available when the Rule Manager is implemented."));
        for (const d of diagnostics) {
          const actions = element("div", null, "actions");
          actions.append(element("span", d.at), ...[[false, "View JSON"], [true, "View report"]].map(([human, label]) =>
            button(label, () => this.#run(async () => {
              const evidence = await this.#request("diagnostic", {identifier: d.id, human});
              this.#main.querySelector(".export")?.remove();
              const output = element("section", null, "export");
              output.append(button("Copy diagnostic for AI review", () =>
                this.#copy(typeof evidence === "string" ? evidence : JSON.stringify(evidence, null, 2), "Diagnostic")),
              jsonBox(evidence));
              this.#main.append(output);
            })),
          ));
          this.#main.append(actions);
        }
        break;
      case "Settings":
        this.#settings();
        break;
      case "Fault simulation":
        this.#simulation();
        break;
    }
  }

  async #loadDraft({render = true} = {}) {
    const entry = this.#entry;
    const tab = this.#tab;
    await this.#run(async () => {
      const {document} = await this.#request("export");
      if (entry !== this.#entry || tab !== this.#tab) return;
      this.#draft = document;
      this.#inputsDocument = structuredClone(document);
      if (!this.#draft.logical_inputs.some(item => item.identifier === this.#selectedInput)) {
        this.#selectedInput = this.#draft.logical_inputs[0]?.identifier;
      }
      this.#candidate = undefined;
      if (render) this.#render();
    });
  }

  #showTrace() {
    this.#main.append(element("p",
      "Follow a published output back to the mappings and Home Assistant readings that feed it. This view does not change configuration or control devices."));
    const outputs = (this.#status.entities ?? []).filter(item => item.owner === "source_manager");
    if (!outputs.length) {
      this.#main.append(element("p", "No source-manager outputs are available to trace."));
      return;
    }
    const output = outputs.find(item => item.logical_input === this.#traceOutput) ?? outputs[0];
    const label = element("label", "Output ");
    const select = element("select");
    for (const item of outputs) {
      const option = element("option", item.name + " · " + (item.entity_id ?? item.logical_input));
      option.value = item.logical_input;
      select.append(option);
    }
    select.value = output.logical_input;
    label.append(select);
    const diagram = element("div", null, "trace-diagram");
    diagram.setAttribute("aria-live", "polite");
    this.#main.append(label, diagram);

    const draw = () => {
      const selected = outputs.find(item => item.logical_input === select.value);
      diagram.replaceChildren();
      const model = outputTrace(this.#status, this.#traceDocument, selected);
      if (!model) {
        diagram.append(element("p", "Waiting for matching configuration and monitoring data. Refresh if needed."));
        return;
      }
      const {output: active, resolved, mappings, decisions, arbitration} = model;
      const state = active.state?.available ? (active.state.value ?? "Unknown") : "Unavailable";
      const outputNode = element("div", null, "trace-node");
      outputNode.append(element("strong", "Output: " + active.name), element("p", "Value: " + state));
      diagram.append(outputNode);
      const declarations = (this.#traceDocument.rules ?? []).filter(item => item.output === active.logical_input);
      showArbitration(diagram, arbitration);
      showRuleDecisions(diagram, declarations, decisions);
      diagram.append(element("h3", "Current source selection"));
      if (!mappings.length) {
        diagram.append(element("p", "No input mappings are configured for this output."));
        return;
      }
      diagram.append(element("p", resolved?.selected
        ? "Selection: " + (resolved.reason ?? "Reason unavailable")
        : "No active source is recorded for this output."));
      const branches = element("ul", null, "trace-branches");
      for (const item of mappings) {
        const branch = element("li", null, item.selected ? "trace-selected" : undefined);
        const mappingNode = element("div", null, "trace-node");
        mappingNode.append(element("strong", item.role + " mapping"),
          element("p", item.selected ? "Selected source" : "Configured alternative"));
        const arrow = element("span", "→", "trace-arrow");
        arrow.setAttribute("aria-hidden", "true");
        const inputNode = element("div", null, "trace-node");
        const reading = item.reading;
        inputNode.append(element("strong", reading?.name ?? "Registered input"),
          element("p", reading ? reading.entity + (reading.attribute
            ? " · Attribute: " + reading.attribute : " · State") : "Input binding unavailable"),
          element("p", "Health: " + (item.health ?? "Unknown")),
          element("p", "Last usable observation: " + (item.observed ?? "Not recorded")),
          element("p", "Freshness limit: " + (item.freshness == null ? "Not configured" : item.freshness + " s")));
        if(item.calculationReason)inputNode.append(element("p","Calculation: "+item.calculationReason));
        branch.append(mappingNode, arrow, inputNode);
        branches.append(branch);
      }
      diagram.append(branches);
      if(resolved?.calculation){
        const c=resolved.calculation;
        diagram.append(element("h3","Calculation evidence"),
          element("p",c.kind+" — Configuration "+c.revision+" — Calculated "+c.calculated_at),
          dataTable(["Component","Source","Value","Observed","Valid until"],
            (c.components??[]).map(i=>[i.logical_id,i.entity_id,String(i.value),i.observed_at??("Receipt: "+i.received_at),i.valid_until])));
      }
    };
    select.addEventListener("change", () => {
      this.#traceOutput = select.value;
      draw();
    });
    draw();
  }

  #showConnections() {
    const info = this.#connections;
    this.#main.append(element("p", "Read-only input sharing across your local IPv4 network. No remote management or device control. Mapped-output sharing requires an explicitly supported Phase 2 capability. Only specifically selected entities are sent. Use a trusted HA admin session to exchange pairing credentials."));
    if (!info) {
      this.#main.append(element("p", "Loading EDE Connections. Refresh if necessary."));
      return;
    }
    const entry = this.#entry;
    const change = (action, data = {}, oneTime = false) => this.#run(async () => {
      if (this.#connectionsBusy || entry !== this.#entry) return;
      this.#connectionsBusy = true;
      try {
        const result = await this.#request("connections", {connection_action: action, connection_data: data});
        if (entry !== this.#entry || this.#tab !== "EDE Connections") return;
        if (oneTime) {
          // Do not persist pairing credentials in panel state or browser storage.
          const output = element("textarea");
          output.readOnly = true;
          output.rows = 8;
          output.value = JSON.stringify(result);
          this.#main.append(element("h3", "One-time pairing credential"),
            element("p", "Copy into the receiver privately. Verify the fingerprint on the sender separately. Refresh or leave this page to clear the credential."),
            field("Pairing bundle", output), button("Clear credential", () => {output.value = "";output.remove();}));
        } else {
          this.#connections = await this.#request("connections");
          this.#render();
        }
      } finally { this.#connectionsBusy = false; }
    });
    const input = (placeholder = "", secret = false) => {
      const node = element("input");
      node.placeholder = placeholder;
      node.type = secret ? "password" : "text";
      node.autocomplete = "off";
      return node;
    };
    const choose = (choices, selected = []) => {
      const control = element("select");
      control.multiple = true;
      control.size = Math.min(10, Math.max(3, choices.length));
      for (const spec of choices) {
        const option = element("option", `${spec.display_name} (${spec.input_id})`);
        option.value = spec.input_id;
        option.selected = selected.includes(spec.input_id);
        control.append(option);
      }
      return control;
    };
    const selection = control => Array.from(control.selectedOptions, item => item.value);
    this.#main.append(element("h3", "Connections"));
    if (!info.identity) {
      this.#main.append(button("Create this EDE identity", () => change("prepare")));
      return;
    }
    this.#main.append(element("p", `This EDE identity: ${info.identity}`));
    if (info.error) this.#main.append(element("p", info.error));
    if (!info.active) {
      const addresses = element("select");
      for (const address of info.addresses ?? []) {
        const option = element("option", address); option.value = address; addresses.append(option);
      }
      const port = input("8446"); port.type = "number"; port.min = 0; port.max = 65535; port.value = "0";
      this.#main.append(field("Local LAN address", addresses), field("Listen port (0 = receive only)", port),
        element("p", "Connections start disabled after HA restarts. Choose a dedicated unused port to share inputs, or 0 for receiving only."),
        button("Enable LAN connections", () => change("enable", {address: addresses.value, port: Number(port.value)})));
      return;
    }
    this.#main.append(element("p", `Active on ${info.address}; ${info.port ? `TLS port ${info.port}` : "receive only"}`),
      button("Disable connections", () => change("disable")));
    if (info.fingerprint) this.#main.append(element("p", `Sender certificate SHA-256: ${info.fingerprint}`));
    const displayDraft = element("textarea"); displayDraft.rows = 8;
    displayDraft.value = JSON.stringify(info.display_provider_scope ?? {version:1,exports:[],imports:{}}, null, 2);
    const displayReview = element("div");
    const displayPreview = button("Preview display-only scope", () => this.#run(async () => {
      const raw = JSON.parse(displayDraft.value);
      const exact = JSON.stringify(raw);
      const preview = await this.#request("connections", {connection_action:"display_scope_preview", connection_data:{scope:raw}});
      if (entry !== this.#entry || this.#tab !== "EDE Connections") return;
      displayReview.replaceChildren(element("p", `Reviewed: ${preview.exports} export and ${preview.imports} receive grants. Not decision inputs.`));
      const reviewed = element("pre", JSON.stringify(preview.scope, null, 2));
      displayReview.append(reviewed, button("Save reviewed display-only scope", () => {
        if (JSON.stringify(JSON.parse(displayDraft.value)) !== exact) {
          displayReview.replaceChildren(element("p", "Draft changed; preview again.")); return;
        }
        return change("display_scope_commit", {scope:raw, confirmation:preview.confirmation});
      }));
    }));
    this.#main.append(element("h3", "Display-only peer evidence"),
      element("p", "Optional separate provider scope; uses only already-approved raw peer input IDs. Never a rule input or physical confirmation."),
      field("Display evidence scope JSON", displayDraft), displayPreview, displayReview);
    const aliases = info.legacy_export_aliases ?? [];
    const isAlias = id => aliases.some(row => row.input_id === id);
    const eligibleForPeer = (id, peer) => !isAlias(id) || aliases.some(row => row.input_id === id && !row.disabled && row.peer_id === peer);
    if (info.port && Array.isArray(info.legacy_export_sources)) {
      const legacy = element("select"), recipient = element("select"), outward = input("ede_input.export_name");
      for (const row of info.legacy_export_sources) {
        const option = element("option", `${row.name} (${row.entity_id}; ${row.data_type})`); option.value = row.source_id; legacy.append(option);
      }
      for (const peer of info.peers.filter(row => row.sharing)) {
        const option = element("option", `${peer.display_name} (${peer.peer_id})`); option.value = peer.peer_id; recipient.append(option);
      }
      const aliasReview = element("div");
      const currentAlias = () => ({source_id:legacy.value,input_id:outward.value.trim(),peer_id:recipient.value});
      const aliasPreview = button("Preview legacy export alias", () => this.#run(async () => {
        const data = currentAlias();
        const review = await this.#request("connections", {connection_action:"alias_preview",connection_data:data});
        if (entry !== this.#entry || this.#tab !== "EDE Connections") return;
        aliasReview.replaceChildren(element("p", "This creates an outward identity only. Existing local history and peer grants are unchanged. Review the raw specification; sharing and receiver approval are separate."), element("pre", JSON.stringify(review, null, 2)), button("Save reviewed alias", () => {
          if (JSON.stringify(currentAlias()) !== JSON.stringify(data)) {aliasReview.replaceChildren(element("p", "Draft changed; preview again."));return;}
          return change("alias_commit", {...data,confirmation:review.confirmation});
        }));
      }));
      this.#main.append(element("h3", "Legacy registered input export aliases"), element("p", "For a native legacy registration only. One stable local source and one reviewed existing peer; no new local input or history change."), field("Local source",legacy),field("Export name",outward),field("Existing recipient",recipient),aliasPreview,aliasReview);
      for (const row of aliases) {
        const host=element("div"); host.append(element("p", `${row.input_id} to ${row.peer_id}: ${row.disabled ? "permanently disabled" : "available for explicit sharing"}`));
        if (!row.disabled) host.append(button("Preview disable alias", () => this.#run(async () => {
          const data={input_id:row.input_id}; const review=await this.#request("connections", {connection_action:"alias_disable_preview",connection_data:data});
          if (entry !== this.#entry || this.#tab !== "EDE Connections") return;
          host.append(element("p", "Disable this alias permanently; its identity cannot be reused."),button("Confirm disable alias", () => change("alias_disable_commit", {...data,confirmation:review.confirmation})));
        })));
        this.#main.append(host);
      }
    }
    this.#main.append(element("h3", "Pair another EDE"));
    if (info.port) {
      const id = input("Receiver EDE identity"), name = input("Friendly name"), address = input("Receiver LAN IP");
      const shared = choose(info.local_inputs.filter(spec => !isAlias(spec.input_id)));
      this.#main.append(field("Receiver identity", id), field("Receiver name", name), field("Receiver IPv4", address),
        field("Inputs to share (select one or more)", shared), button("Create / rotate sender pairing", () => change("pair_export", {peer_id:id.value, name:name.value, peer_address:address.value, share_ids:selection(shared)}, true)));
    }
    const bundle = element("textarea"); bundle.rows = 5; bundle.autocomplete = "off";
    const peerName = input("Sender name"), fingerprint = input("Verify directly on sender");
    this.#main.append(field("Sender name", peerName), field("Private pairing bundle", bundle),
      field("Independently verified sender fingerprint", fingerprint), button("Pair to receive inputs", () => this.#run(async () => {
        let parsed;
        try { parsed = JSON.parse(bundle.value); } catch { throw new Error("Paste the valid sender pairing bundle."); }
        if (parsed.fingerprint !== fingerprint.value.trim()) throw new Error("Fingerprint does not match the sender.");
        bundle.value = "";
        await change("pair_import", {peer_id:parsed.sender, name:peerName.value, origin:parsed.origin, certificate:parsed.certificate, credential:parsed.credential, fingerprint:fingerprint.value.trim()});
      })));
    this.#main.append(element("h3", "Shared inputs by connected EDE"));
    for (const peer of info.peers) {
      const details = element("details"); details.open = true;
      details.append(element("summary", `${peer.display_name} (${peer.peer_id})`),
        element("p", `Sharing: ${peer.sharing ? "enabled" : "off"}; receiving: ${peer.receiving ? "enabled" : "off"}; last successful sync: ${peer.last_successful_sync ?? "none"}`));
      if (peer.sharing && info.port) {
        const shared = choose(info.local_inputs.filter(spec => eligibleForPeer(spec.input_id, peer.peer_id)), peer.shared_input_ids);
        details.append(field("Shared inputs", shared), button("Save share list", () => change("share", {peer_id:peer.peer_id, share_ids:selection(shared)})));
      }
      details.append(button("Revoke both directions", () => change("revoke", {peer_id:peer.peer_id})));
      this.#main.append(details);
    }
    this.#main.append(element("h3", "Incoming inputs"));
    const filter = element("select"), all = element("option", "All connected EDEs"); all.value = ""; filter.append(all);
    for (const peer of info.peers.filter(p => p.receiving)) {
      const option = element("option", peer.display_name); option.value = peer.peer_id; filter.append(option);
    }
    const incoming = element("div");
    const renderIncoming = () => {
      incoming.replaceChildren();
      for (const peer of info.peers.filter(p => p.receiving && (!filter.value || p.peer_id === filter.value))) {
        incoming.append(element("h4", peer.display_name));
        for (const row of peer.incoming) {
          const spec = row.spec;
          const card = element("div");
          card.append(element("strong", spec.display_name), element("p", `${spec.input_id} | ${spec.data_type}${spec.unit ? ` (${spec.unit})` : ""} | ${spec.update_behavior} | expected ${spec.expected_interval_seconds ?? "not declared"} s | max age ${spec.maximum_age_seconds} s`),
            element("p", `Specification ${row.revision} | ${row.approved ? (row.usable ? "approved and usable" : "approved; withheld or stale") : "review required"} | origin time: ${row.observed_at ?? "unknown"}`));
          if (spec.allowed_values.length) card.append(element("p", `Allowed values: ${spec.allowed_values.join(", ")}`));
          const data = {peer_id:peer.peer_id, input_id:spec.input_id, revision:row.revision};
          card.append(button("Accept specification as registered input", () => change("accept", data)), button("Withhold input", () => change("reject", data)));
          incoming.append(card);
        }
      }
    };
    filter.addEventListener("change", renderIncoming); renderIncoming();
    this.#main.append(field("Filter by originating EDE", filter), incoming);
    const mapped = mappedConnectionsModel(info);
    if (mapped) {
      // Never show working controls unless the native backend explicitly supports them.
      const previewMapped = (action, data, host, describe, current) => this.#run(async () => {
        if (this.#connectionsBusy || entry !== this.#entry || !mapped.controls) return;
        this.#connectionsBusy = true;
        host.replaceChildren(element("p", "Loading exact preview..."));
        try {
          const review = await this.#request("connections", {connection_action:action,connection_data:data});
          if (entry !== this.#entry || this.#tab !== "EDE Connections" || !host.isConnected ||
              JSON.stringify(current()) !== JSON.stringify(data)) return;
          const commit = mappedReviewedChange(action,data,review);
          if (!commit) throw new Error("The mapped preview changed. Review it again.");
          host.replaceChildren(element("p", "Preview only. Nothing has been changed."), ...describe(review),
            button("Confirm exact preview", () => {
              if (JSON.stringify(current()) !== JSON.stringify(data)) return;
              change(commit.action, commit.data);
            }));
        } finally { this.#connectionsBusy = false; }
      });
      this.#main.append(element("h3", "Mapped entity exchange (Phase 2)"),
        element("p", "Mapped values remain read-only. Each peer has independent permission, source specification and freshness. Raw input sharing is unchanged."));
      for (const peer of mapped.peers) {
        const details = element("details"); details.open = true;
        details.append(element("summary", peer.name),
          element("p", `Mapped sharing: ${peer.exporting ? "enabled" : "off"}; receiving: ${peer.receiving ? "enabled" : "off"}; link: ${peer.link ? "current" : "not current"}`),
          element("p", `Shared mapped entities: ${peer.shares.map(id => mapped.local.find(item => item.id === id)?.name ?? id).join(", ") || "none"}`));
        if (peer.error) details.append(element("p", peer.error));
        if (mapped.controls) {
          if (peer.pairedExport && info.port) {
            const shares = choose(mapped.local.map(item => ({display_name:item.name,input_id:item.id})), peer.shares);
            const review = element("div");
            const data = () => ({peer_id:peer.id,share_ids:selection(shares)});
            shares.addEventListener("change", () => review.replaceChildren());
            details.append(field("Mapped outputs to share", shares), button("Preview mapped share selection",
              () => previewMapped("mapped_preview_share",data(),review,
                r => [element("p", "Receiver: "+peer.name+" ("+peer.id+")"),
                  ...r.specs.map(spec => element("p", [spec.value_spec.display_name,spec.logical_id,spec.value_spec.data_type,spec.value_spec.unit,spec.semantics,"Expected "+(spec.value_spec.expected_interval_seconds ?? "not declared")+" s"].join(" | ")))],data)),
              review);
          }
          if (peer.exporting) details.append(button("Revoke mapped sharing only", () => change("mapped_revoke_export",{peer_id:peer.id})));
          if (peer.pairedReceive && !peer.receiving) details.append(button("Enable mapped receiving", () => change("mapped_enable_receive",{peer_id:peer.id})));
          if (peer.receiving) details.append(button("Revoke mapped receiving only", () => change("mapped_revoke_receive",{peer_id:peer.id})));
        }
        this.#main.append(details);
      }
      this.#main.append(element("h3", "Incoming mapped entities"));
      const peerFilter = element("select"), allPeers = element("option", "All connected EDEs"); allPeers.value = ""; peerFilter.append(allPeers);
      for (const peer of mapped.peers.filter(p => p.receiving)) {
        const option = element("option", peer.name); option.value = peer.id; peerFilter.append(option);
      }
      const rows = element("div");
      const renderMapped = () => {
        rows.replaceChildren();
        const model = mappedConnectionsModel(info, peerFilter.value);
        if (!model) return;
        for (const peer of model.incoming) {
          rows.append(element("h4", `${peer.name} (${peer.id})`));
          for (const row of peer.incoming) {
            const card = element("div");
            card.append(element("strong", row.name ?? row.id),
              element("p", `${row.id} | ${row.type}${row.unit ? ` (${row.unit})` : ""} | ${row.behavior} | expected ${row.interval ?? "not declared"} s | max age ${row.maxAge} s`),
              element("p", `Semantics: ${row.semantics}; scope: ${row.scope ?? "not declared"}; kind: ${row.kind}`),
              element("p", `Specification ${row.revision} | ${row.approval} | ${row.usable ? "usable" : "withheld"} | origin time: ${row.observed ?? "unknown"}`),
              element("p", `Destination: ${row.destination ?? "not selected"}`));
            if (row.options.length) card.append(element("p", `Allowed values: ${row.options.join(", ")}`));
            if (row.bounds) card.append(element("p", `Bounds: ${row.bounds.minimum ?? "none"} to ${row.bounds.maximum ?? "none"}`));
            if (mapped.controls) {
              if (row.approval !== "approved") {
                const destination = element("select");
                for (const [value,label] of [["input","Registered input"],["mapped","Mapped entity"]]) {
                  const option = element("option",label); option.value = value; destination.append(option);
                }
                const age = input(); age.type = "number"; age.min = 1; age.max = row.maxAge; age.value = row.maxAge;
                const review = element("div");
                const data = () => ({peer_id:peer.id,logical_id:row.id,revision:row.revision,destination:destination.value,maximum_age:Number(age.value)});
                for (const control of [destination,age]) control.addEventListener("change", () => review.replaceChildren());
                card.append(field("Destination",destination),field("Maximum source age (seconds)",age),
                  button("Preview mapped import", () => previewMapped("mapped_preview_import",
                    data(),review, r => [element("p", "Origin: "+peer.name+" ("+peer.id+"), specification "+r.spec_revision),
                      element("p", "Register "+r.registered_input_id),
                      element("p", r.mapped_id ? "Create mapped entity "+r.mapped_id : "Register as input only"),
                      element("p", "Max age "+r.maximum_age+" seconds; configuration revision "+r.revision)],data)), review);
              }
              card.append(button("Withhold mapped entity", () => change("mapped_reject_import",{peer_id:peer.id,logical_id:row.id})));
            } else if (row.approval !== "approved") card.append(element("p", "Review required: receive as a registered input or as a mapped entity when native activation is available."));
            rows.append(card);
          }
        }
      };
      peerFilter.addEventListener("change", renderMapped); renderMapped();
      this.#main.append(field("Filter mapped entities by originating EDE", peerFilter), rows);
    }
  }

  #inputList() {
    this.#main.append(element("p",
      "Register one Home Assistant reading per input. Use Input mappings to assign primary and backup roles."));
    if (!this.#inputsDocument) {
      this.#main.append(element("p", "Loading the current input registry. Use Refresh if it does not appear."));
      return;
    }
    this.#main.append(button("Add Input", () => this.#addInput()),
      button("Add calculated input", () => this.#addCalculation()));
    const calculations = this.#inputsDocument.calculated_inputs ?? [];
    if (calculations.length) this.#main.append(element("h3", "Reusable calculations"),
      dataTable(["Calculation", "Method", "Scope", "Mapped readings"],
        calculations.map(c => [c.id, CALCULATION_RECIPES[c.kind]?.label ?? c.kind,
          c.scope, Object.values(c.inputs).join(", ")])));
    const {registered_inputs: inputs = []} = this.#inputsDocument;
    if (!inputs.length) {
      this.#main.append(element("p", "No readings are registered yet."));
      return;
    }
    this.#main.append(dataTable(["Input name", "Input ID", "Home Assistant reading", "Type", "Unit"],
      inputs.map(input => {
        const state = input.integration_domain === "ede_peer" ? undefined : this.#hass?.states?.[input.entity_id];
        const meta = sourceMetadata(input, state, this.#inputsDocument.source_mappings);
        return [
        readableInputName(input, state),
        input.identifier,
        input.entity_id + (input.entity_attribute ? ` · ${input.entity_attribute}` : " · state"),
        meta.kind ?? "Not reported",
        meta.unit ? `${meta.unit} (${meta.origin.toLowerCase()})` :
          meta.origin === "Unitless" ? "Unitless" : "Not reported",
        ];
      })));
  }

  #addCalculation() {
    if (this.#main.querySelector(".add-calculation")) return;
    const form = element("form", null, "add-calculation");
    const name = element("input"); name.required = true;
    const id = element("input"); id.required = true; id.pattern = "[a-z][a-z0-9_]*";
    name.addEventListener("input", () => { id.value = outputSlug(name.value); });
    const kind = element("select");
    for (const [key, recipe] of Object.entries(CALCULATION_RECIPES)) {
      const option = element("option", recipe.label); option.value = key; kind.append(option);
    }
    const scope = element("input"); scope.required = true;
    const skew = element("input"); skew.type = "number"; skew.min = "1"; skew.max = "3600"; skew.value = "30"; skew.required = true;
    const parameters=element("div");
    const feedback=element("div"); const status=element("p"); status.setAttribute("role","status"); feedback.append(status);
    let version=0, sources={}, constants={};
    const clear=()=>{version++;this.#candidate=undefined;feedback.querySelector(".preview")?.remove();status.textContent="";};
    const populate=()=>{
      parameters.replaceChildren();sources={};constants={};
      const recipe=CALCULATION_RECIPES[kind.value];
      for(const [key,[quantity,unit]] of Object.entries(recipe.inputs)){
        const select=element("select");select.required=true;
        const empty=element("option","Choose "+quantity.replaceAll("_"," ")+" ("+unit+")");empty.value="";select.append(empty);
        for(const input of this.#inputsDocument.logical_inputs??[]){
          if(input.data_type!=="number"||input.measurement_semantics!==quantity||input.unit!==unit||
             input.measurement_scope!==scope.value.trim())continue;
          const option=element("option",input.display_name+" — "+input.identifier);option.value=input.identifier;select.append(option);
        }
        sources[key]=select;parameters.append(field(quantity.replaceAll("_"," "),select));
      }
      for(const [key,label] of Object.entries(recipe.parameters)){
        const control=element("input");control.type="number";control.required=true;control.step="any";
        constants[key]=control;parameters.append(field(label,control));
      }
    };
    scope.addEventListener("change",populate);kind.addEventListener("change",populate);populate();
    form.addEventListener("input",clear);form.addEventListener("change",clear);
    const preview=button("Preview calculation registration",()=>{});preview.type="submit";
    form.append(element("h3","Add calculated input"),element("p",
      "Choose numeric mapped readings explicitly typed with matching quantity, unit and scope. Missing, stale or misaligned evidence makes the calculation unavailable."),
      field("Calculation name",name),field("Calculation ID",id),field("Calculation type",kind),
      field("Measurement scope (exact match)",scope),field("Maximum timestamp skew (seconds)",skew),
      parameters,preview,feedback,button("Cancel",()=>{clear();form.remove();}));
    form.addEventListener("submit",event=>{
      event.preventDefault();clear();const attempt=version;preview.disabled=true;
      void(async()=>{
        try{
          const doc=structuredClone(this.#inputsDocument),recipe=CALCULATION_RECIPES[kind.value],
            calcId="calculated."+id.value,inputId="ede_input."+id.value;
          if((doc.calculated_inputs??[]).some(c=>c.id===calcId)||(doc.registered_inputs??[]).some(c=>c.identifier===inputId))
            throw new Error("Choose a new calculation ID.");
          doc.calculated_inputs=[...(doc.calculated_inputs??[]),{id:calcId,kind:kind.value,scope:scope.value.trim(),
            inputs:Object.fromEntries(Object.entries(sources).map(([key,control])=>[key,control.value])),
            parameters:Object.fromEntries(Object.entries(constants).map(([key,control])=>[key,Number(control.value)])),
            maximum_skew_seconds:Number(skew.value)}];
          doc.registered_inputs=[...(doc.registered_inputs??[]),{identifier:inputId,display_name:name.value.trim(),
            integration_domain:"calculated",entity_id:calcId,data_type:"number",source_unit:recipe.unit}];
          const details=await this.#request("preview",{document:doc,base_revision:doc.revision});
          if(attempt!==version||!form.isConnected)return;
          this.#candidate={document:doc,details,container:feedback,keepTab:"Inputs",actionLabel:"Register calculation",
            successMessage:"Calculation registered. Map it to an output as primary or backup."};
          status.textContent="Valid configuration. No sensor created until mapped.";this.#showCandidate(feedback);
        }catch(error){if(attempt===version&&form.isConnected)status.textContent=error?.message||"Could not preview calculation.";}
        finally{preview.disabled=false;}
      })();
    });
    this.#main.prepend(form);name.focus();
  }

  #addInput() {
    if (this.#main.querySelector(".add-input")) return;
    const form = element("form", null, "add-input");
    const name = element("input");
    name.required = true;
    const source = numericSourcePicker(() => this.#hass.states, "Home Assistant reading");
    const inputUnit = element("input");
    inputUnit.maxLength = 24;
    const inputUnitField = field("Source unit (optional; edit if the default is wrong)", inputUnit);
    inputUnitField.hidden = true;
    const detected = element("p", "Choose a reading to see its type and unit.");
    detected.setAttribute("role", "status");
    let lastBinding = "";
    let suggestedUnit = "";
    source.element.addEventListener("input", () => {
      const binding = `${source.value}:${source.attribute ?? ""}`;
      if (binding === lastBinding) return;
      lastBinding = binding;
      const state = this.#hass?.states?.[source.value];
      const meta = sourceMetadata({entity_id: source.value, entity_attribute: source.attribute}, state);
      inputUnitField.hidden = meta.kind !== "number";
      suggestedUnit = meta.unit ?? "";
      inputUnit.value = suggestedUnit;
      inputUnit.readOnly = !source.attribute && Boolean(suggestedUnit);
      inputUnit.placeholder = suggestedUnit;
      detected.textContent = meta.kind ? `Detected type: ${meta.kind}. ` +
        (meta.unit ? `Suggested source unit: ${meta.unit}.` : meta.origin === "Unitless" ? "No unit needed." :
          "No source unit was reported.") : "Type and unit are not available yet.";
    });
    const feedback = element("div", null, "input-preview");
    const status = element("p");
    status.setAttribute("role", "status");
    feedback.append(status);
    let version = 0;
    const invalidate = () => {
      version++;
      this.#candidate = undefined;
      this.#main.querySelector(".preview")?.remove();
      status.textContent = "";
    };
    form.addEventListener("input", invalidate);
    const preview = button("Preview registration", () => {});
    preview.type = "submit";
    form.append(element("h3", "Add input"),
      element("p", "Search by friendly name or entity ID, then choose the entity state or one attribute. A weather entity defaults to temperature when available."),
      element("p", "Set the unit the selected reading already reports. This does not convert its value. Clear the field to use the detected default."),
      element("p", "New registrations get an internal ede_input. ID. They do not create a Home Assistant sensor."),
      field("Input name", name), source.element, detected, inputUnitField, preview, feedback,
      button("Cancel adding input", () => { invalidate(); form.remove(); }));
    form.addEventListener("submit", event => {
      event.preventDefault();
      void (async () => {
        invalidate();
        const attempt = version;
        preview.disabled = true;
        try {
          if (!source.value) throw new Error("Choose one Home Assistant reading.");
          const declaredUnit = inputUnitField.hidden ? "" : inputUnit.value.trim();
          const result = await this.#request("preview_register_input", {
            display_name: name.value, entity: source.value,
            ...(source.attribute ? {entity_attribute: source.attribute} : {}),
            ...(declaredUnit && declaredUnit !== suggestedUnit ? {source_unit: declaredUnit} : {}),
          });
          if (attempt !== version || !form.isConnected) return;
          const inputs = result.document.registered_inputs ?? [];
          const registered = inputs.at(-1);
          this.#candidate = {document: result.document, details: result.details,
            container: feedback, keepTab: "Inputs", actionLabel: "Register input", successMessage: "Input registered. Open Input mappings to use it."};
          const id = registered?.identifier;
          status.textContent = id
            ? `Type: ${registered.data_type ?? "not reported"}; source unit: ${registered.source_unit ?? "none reported"}. No mapped sensor changes.`
            : "This registers the reading without creating or changing a mapped sensor.";
          this.#showCandidate(feedback);
        } catch (error) {
          if (attempt === version && form.isConnected) {
            status.textContent = error?.message || "Could not preview this registration.";
          }
        } finally {
          preview.disabled = false;
        }
      })();
    });
    this.#main.prepend(form);
    name.focus();
  }

  #mappings() {
    this.#main.append(element("p",
      "Map registered readings to a resolved EDE sensor. The lowest priority number is the primary; higher numbers are backups."));
    if (!this.#draft) return;
    this.#main.append(button("New mapped output", () => {
      if (!this.#main.querySelector(".new-mapping")) {
        const form = this.#mappingForm(undefined, []);
        form.classList.add("new-mapping");
        this.#main.prepend(form);
      }
    }));
    if (!this.#draft.logical_inputs.length) {
      this.#main.append(element("p", "No mapped inputs yet. Register a reading in Inputs, then choose New mapped output."));
      return;
    }
    const inputPicker = element("select");
    for (const input of this.#draft.logical_inputs) {
      const option = element("option", `${input.display_name} · ${input.identifier}`);
      option.value = input.identifier;
      option.selected = input.identifier === this.#selectedInput;
      inputPicker.append(option);
    }
    inputPicker.addEventListener("change", () => {
      this.#selectedInput = inputPicker.value;
      this.#candidate = undefined;
      this.#render();
    });
    this.#main.append(field("Mapped input", inputPicker));
    const input = this.#draft.logical_inputs.find(item => item.identifier === this.#selectedInput);
    if (!input) return;
    const published = (this.#status.entities ?? []).find(item => item.logical_input === input.identifier);
    if (published) this.#main.append(element("p",
      `Published sensor · ${published.name} · ${published.entity_id || published.suggested_entity_id}`));
    const mappings = this.#draft.source_mappings
      .filter(source => source.logical_input_id === input.identifier)
      .sort((left, right) => left.priority - right.priority || left.identifier.localeCompare(right.identifier));
    mappings.forEach((mapping, index) => {
      const details = element("details", null, "source-card");
      const role = index === 0 ? "Primary source" : `Backup source ${index}`;
      const upstream = this.#draft.registered_inputs.find(item => item.identifier === mapping.registered_input_id);
      const label = upstream?.display_name || upstream?.entity_id || "Missing registration";
      details.append(element("summary", `${role} · ${label} · priority ${mapping.priority}`));
      const values = element("div", null, "saved-mapping-values");
      const raw = valuePanel(upstream?.entity_attribute
        ? "Live input attribute: " + upstream.entity_attribute : "Live input state");
      const output = valuePanel("Live saved output");
      values.append(raw.box, output.box);
      details.append(values);
      const update = () => {
        if (!details.open) return;
        const states = this.#hass?.states ?? {};
        const bound = (this.#status.sources ?? []).find(item => item.mapping === mapping.identifier);
        const current = liveReading(states[bound?.entity ?? upstream?.entity_id], upstream?.entity_attribute);
        const publishedEntity = published?.entity_id || published?.suggested_entity_id;
        const resolved = liveReading(states[publishedEntity]);
        raw.set(current.value, current.attributes);
        output.set(resolved.value, resolved.attributes);
      };
      details.addEventListener("toggle", update);
      this.#liveMappings.add(update);
      details.append(this.#editor(mapping, ["identifier", "logical_input_id", "registered_input_id"]));
      const actions = element("div", null, "actions");
      actions.append(button("Preview observation", () => this.#run(async () => {
        const observation = await this.#request("preview_source", {
          document: this.#draft, identifier: mapping.identifier,
        });
        details.querySelector("pre")?.remove();
        details.append(jsonBox(observation));
      })), button("Remove from draft", () => {
        if (!window.confirm(`Remove ${label} from this mapping? The registered input will remain.`)) return;
        this.#draft.source_mappings = this.#draft.source_mappings.filter(source => source !== mapping);
        this.#candidate = undefined;
        this.#render();
      }));
      details.append(actions);
      this.#main.append(details);
    });
    this.#main.append(this.#mappingForm(input, mappings, published));
    this.#main.append(this.#previewActions(() => this.#draft, input.identifier));
  }

  #link(label, href) {
    const link = element("a", label);
    link.href = href;
    return link;
  }

  #mappingForm(input, mappings, published) {
    const block = element("article", null, "source-card mapping-editor");
    const creating = !input;
    const makeInput = (parent, label, value = "", type = "text", required = true) => {
      const control = element("input");
      control.type = type;
      control.value = value;
      control.required = required;
      parent.append(field(label, control));
      return control;
    };
    block.append(element("h3", creating ? "New mapped output" :
      mappings.length ? "Add a backup source" : "Add the first source"));
    const used = new Set(mappings.map(item => item.registered_input_id));
    const choices = (this.#draft.registered_inputs ?? []).filter(item => !used.has(item.identifier));
    if (!choices.length) {
      block.append(element("p", "No unused registered readings. Add a reading from Inputs first."));
      return block;
    }
    const layout = element("div", null, "mapping-layout");
    const left = element("section", null, "mapping-config");
    const right = element("section", null, "mapping-config");
    const wire = element("p", "Not checked", "mapping-wire");
    wire.setAttribute("role", "status");
    const raw = valuePanel("Live input");
    const output = valuePanel("Draft output", creating ? "Preview details" : "Attributes / preview details");
    left.append(element("h4", "Source input"));
    right.append(element("h4", "Mapped output"));
    layout.append(raw.box, left, wire, right, output.box);
    block.append(layout);

    const search = makeInput(left, "Filter by name, entity ID or attribute", "", "search", false);
    const source = element("select");
    source.setAttribute("aria-label", "Registered input");
    const filterNotice = element("p");
    const sourceDetails = element("details");
    sourceDetails.hidden = true;
    const sourceReading = element("p");
    const sourceId = element("code");
    sourceDetails.append(element("summary", "Source details"), sourceReading, sourceId);
    const getStates = () => Object.fromEntries(Object.entries(this.#hass?.states ?? {}).filter(([id]) => !id.startsWith("ede_peer.")));
    function renderChoices() {
      const previous = source.value;
      const states = getStates();
      const matches = matchingRegistrations(choices, search.value, states);
      const selected = choices.find(item => item.identifier === previous);
      const shown = selected && !matches.includes(selected) ? [selected, ...matches] : matches;
      const placeholder = element("option", "Choose a registered input");
      placeholder.value = "";
      source.replaceChildren(placeholder);
      for (const reading of shown) {
        const option = element("option", registeredOptionLabel(reading, states[reading.entity_id]));
        option.value = reading.identifier;
        source.append(option);
      }
      source.value = previous || "";
      filterNotice.textContent = matches.length + (matches.length === 1 ? " matching input" : " matching inputs");
    }
    renderChoices();
    left.append(field("Registered input", source), filterNotice, sourceDetails);
    if (input) right.append(element("p", input.display_name), element("code", input.identifier));
    const name = creating ? makeInput(right, "Output name") : undefined;
    const identifier = creating ? makeInput(right, "Output ID") : undefined;
    const idHint = element("p", creating ? "EDE adds custom. to the internal Output ID." : "");
    right.append(idHint);
    const outputId = element("p", creating ? "Home Assistant entity ID: preview to confirm." : "");
    right.append(outputId);
    const scope = makeInput(right, "Measurement scope", input?.measurement_scope ?? "");
    scope.readOnly = !creating;
    const unit = creating ? makeInput(right, "Output unit", "", "text", false) : undefined;
    const quantity = creating ? element("select") : undefined;
    if(quantity){
      const none=element("option","Standard mapped reading");none.value="";quantity.append(none);
      for(const [value,declaredUnit] of CALCULATION_QUANTITIES){
        const option=element("option",value.replaceAll("_"," ")+" ("+declaredUnit+")");option.value=value;quantity.append(option);
      }
      right.append(field("Measurement quantity (optional, for calculations)",quantity));
    }
    const sourceUnit = makeInput(left, "Source unit", "", "text", false);
    const inferredUnit = element("p");
    left.append(inferredUnit);
    const priority = makeInput(left, "Priority (lower is preferred)",
      String(mappings.length ? Math.max(...mappings.map(item => item.priority)) + 10 : 10), "number");
    priority.min = "0";
    const freshness = makeInput(left, "Fresh for seconds", "300", "number");
    const cadence = makeInput(left, "Expected delivery interval in seconds", "", "number", false);
    const recovery = makeInput(left, "Distinct observations before recovery", "3", "number");
    for (const control of [freshness, cadence, recovery]) control.min = "1";
    const verified = makeInput(left, "I verified this source measures the same input and scope", "", "checkbox");
    const feedback = element("div", null, "mapping-feedback");
    const feedbackText = element("p");
    feedbackText.setAttribute("role", "status");
    feedback.append(feedbackText);
    let editedId = false;
    let outputUnitEdited = false;
    let version = 0;
    let previewed;
    let observation;
    let observedRevision;
    let observationPending = false;
    const reading = () => choices.find(item => item.identifier === source.value);
    const setWire = (status, message) => {
      wire.dataset.validation = status;
      if (wire.textContent !== message) wire.textContent = message;
    };
    const syncUnits = () => {
      const selected = reading();
      const state = getStates()[selected?.entity_id];
      const meta = sourceMetadata(selected, state, this.#draft.source_mappings);
      const kind = meta.kind ?? input?.data_type;
      const unitless = Boolean(kind && kind !== "number");
      sourceDetails.hidden = !selected;
      sourceDetails.open = false;
      sourceReading.textContent = selected ? `${selected.entity_id} · ${selected.entity_attribute ?? "state"}` : "";
      sourceId.textContent = selected?.identifier ?? "";
      sourceUnit.closest("label").hidden = unitless;
      sourceUnit.value = unitless ? "" : meta.unit ?? "";
      sourceUnit.readOnly = Boolean(meta.unit);
      const calculation=(this.#draft.calculated_inputs??[]).find(c=>c.id===selected?.entity_id);
      if(quantity){
        quantity.disabled=Boolean(calculation);
        if(calculation){quantity.value=CALCULATION_RECIPES[calculation.kind]?.result??"";scope.value=calculation.scope;}
      }
      if(unit&&calculation){unit.value=CALCULATION_RECIPES[calculation.kind].unit;outputUnitEdited=false;}
      const isTemperatureStep = selected?.entity_attribute === "target_temp_step" &&
        selected?.entity_id?.startsWith("climate.");
      inferredUnit.textContent = meta.unit && !unitless ? `Unit from ${meta.origin.toLowerCase()}.` : "";
      if (isTemperatureStep) inferredUnit.textContent +=
        " A temperature step is a difference; this editor keeps its source unit.";
      if (unit) {
        unit.closest("label").hidden = unitless;
        if (unitless) {
          unit.value = "";
          outputUnitEdited = false;
        } else if (isTemperatureStep || !outputUnitEdited) unit.value = sourceUnit.value;
        unit.readOnly = isTemperatureStep;
      }
    };
    const validateId = () => {
      const error = identifier ? outputIdError(identifier.value) : "";
      if (identifier) {
        identifier.setCustomValidity(error);
        idHint.textContent = error || "EDE adds custom. to the internal Output ID.";
      }
      return error;
    };
    const renderLive = () => {
      if (!block.isConnected) return;
      const selected = reading();
      const states = this.#hass?.states ?? {};
      const sourceEntity = observation?.entity_id ?? selected?.entity_id;
      const state = selected?.integration_domain === "ede_peer" ? undefined : states[sourceEntity];
      const live = liveReading(state, selected?.entity_attribute);
      raw.set(live.value, live.attributes, selected?.entity_attribute
        ? "Live input: " + selected.entity_attribute : "Live input: state");

      if (!previewed) {
        const saved = published?.entity_id && states[published.entity_id];
        const current = liveReading(saved);
        output.set(current.value, current.attributes, saved ? "Live saved output" : "Draft output (not saved)");
        return;
      }
      const flags = observation;
      const value = typeof flags?.value === "boolean" ? (flags.value ? "on" : "off") :
        flags?.value ?? (flags ? "No usable reading" : "Checking current reading");
      output.set(value, flags ? {
        source: flags.entity_id, status: flags.status ?? "unavailable",
        issue: flags.issue ?? null, last_reported: flags.last_reported ?? null,
      } : {}, "Draft output (not saved)");
      if (flags) {
        const invalid = flags.issue && flags.issue !== "cached";
        if (flags.value != null && !flags.issue) setWire("good", "Valid preview");
        else if (invalid) setWire("bad", "Reading does not match: " + (flags.issue || flags.status));
        else setWire("pending", "Config valid; no usable reading");
      }
      if (state === observedRevision || observationPending) return;
      observedRevision = state;
      observationPending = true;
      const attempt = previewed;
      void this.#request("preview_source", {
        document: attempt.document, identifier: attempt.mappingId,
      }).then(result => {
        if (previewed === attempt && block.isConnected) observation = result;
      }).catch(() => {
        if (previewed === attempt && block.isConnected) {
          observation = undefined;
          output.set("Preview reading unavailable", {}, "Draft output (not saved)");
          setWire("pending", "Config valid; live preview unavailable");
        }
      }).finally(() => {
        observationPending = false;
        if (previewed === attempt && observation && block.isConnected) renderLive();
      });
    };
    const invalidate = () => {
      version++;
      if (this.#candidate?.container === feedback) this.#candidate = undefined;
      feedback.querySelector(".preview")?.remove();
      feedbackText.textContent = "";
      previewed = observation = undefined;
      outputId.textContent = creating ? "Home Assistant entity ID: preview to confirm." : "";
      const error = identifier?.value ? validateId() : "";
      setWire(error ? "bad" : "pending", error || "Not checked");
      renderLive();
    };
    search.addEventListener("input", event => { event.stopPropagation(); renderChoices(); });
    search.addEventListener("change", event => event.stopPropagation());
    name?.addEventListener("input", () => { if (!editedId) identifier.value = outputSlug(name.value); });
    identifier?.addEventListener("input", () => { editedId = Boolean(identifier.value.trim()); });
    unit?.addEventListener("input", () => { outputUnitEdited = Boolean(unit.value.trim()); });
    source.addEventListener("change", syncUnits);
    block.addEventListener("input", invalidate);
    block.addEventListener("change", invalidate);
    const preview = button(creating ? "Preview mapped output" : "Preview backup source", async () => {
      invalidate();
      const attempt = version;
      const fail = error => {
        feedbackText.textContent = error;
        setWire("bad", "Fix configuration");
      };
      if (!source.value) return fail("Choose a registered input.");
      const selected = reading();
      if (selected?.entity_attribute === "target_temp_step" &&
          selected?.entity_id?.startsWith("climate.") &&
          (unit?.value ?? input?.unit ?? "") !== sourceUnit.value) {
        return fail("Temperature steps must use the same source and output unit.");
      }
      if (identifier && validateId()) {
        identifier.reportValidity();
        return fail(outputIdError(identifier.value));
      }
      if (!verified.checked) return fail("Confirm the measurement and scope before previewing.");
      if ([...block.querySelectorAll("input")].some(control => !control.reportValidity())) {
        return fail("Complete the highlighted fields before previewing.");
      }
      preview.disabled = true;
      feedbackText.textContent = "Checking configuration...";
      try {
        const result = await this.#request("preview_map_registered", {
          registered_input_id: source.value, new_mapping: creating,
          logical_input: input?.identifier ?? identifier.value.trim(),
          ...(creating ? {display_name: name.value, unit: unit.value,
            ...(quantity?.value ? {measurement_semantics:quantity.value}: {})} : {}),
          source_unit: sourceUnit.value, measurement_scope: scope.value,
          priority: Number(priority.value), freshness: Number(freshness.value),
          ...(cadence.value ? {cadence: Number(cadence.value)} : {}),
          recovery: Number(recovery.value), verified: true,
        });
        if (!block.isConnected || attempt !== version) return;
        const logicalInput = input?.identifier ?? result.details.added[0];
        const entity = result.details.entity_changes?.find(item => item.logical_input === logicalInput);
        if (entity) outputId.textContent = "Home Assistant entity ID: " + entity.entity_id;
        const mapping = result.document.source_mappings.find(item =>
          item.logical_input_id === logicalInput && item.registered_input_id === source.value);
        if (!mapping) throw new Error("The validated source was missing from the preview.");
        previewed = {document: result.document, mappingId: mapping.identifier};
        observedRevision = Symbol();
        setWire("pending", "Config valid; checking reading");
        feedbackText.textContent = "";
        this.#candidate = {document: result.document, details: result.details, logicalInput,
          container: feedback, actionLabel: creating ? "Save mapped output" : "Save backup source",
          successMessage: creating ? "Mapped output saved." : "Backup source saved."};
        this.#showCandidate(feedback);
        renderLive();
      } catch (error) {
        if (block.isConnected && attempt === version) fail(error?.message || "Could not preview this mapping.");
      } finally {
        preview.disabled = false;
      }
    });
    block.append(preview, feedback);
    if (creating) block.append(button("Cancel new mapping", () => {
      if (this.#candidate?.container === feedback) this.#candidate = undefined;
      this.#liveMappings.delete(renderLive);
      block.remove();
    }));
    this.#liveMappings.add(renderLive);
    queueMicrotask(renderLive);
    return block;
  }

  #editor(record, locked) {
    const grid = element("div", null, "grid");
    for (const [key, value] of Object.entries(record)) {
      if (locked.includes(key)) continue;
      if (key === "entity_id") {
        const picker = element("ha-entity-picker");
        picker.hass = this.#hass;
        picker.value = value;
        picker.setAttribute("show-entity-id", "");
        picker.addEventListener("value-changed", event => {
          const next = event.detail?.value;
          if (next === record.entity_id) return;
          record.entity_id = next || null;
          record.registry_id = null;
          this.#candidate = undefined;
          this.#main.querySelector(".preview")?.remove();
        });
        grid.append(field("Home Assistant source entity", picker));
        continue;
      }
      const structured = value !== null && typeof value === "object";
      const control = element(structured ? "textarea" : "input");
      if (typeof value === "boolean") {
        control.type = "checkbox";
        control.checked = value;
      } else if (typeof value === "number") {
        control.type = "number";
        control.step = "any";
        control.value = value;
      } else {
        control.value = structured ? JSON.stringify(value, null, 2) : value ?? "";
      }
      control.addEventListener("change", () => {
        try {
          if (structured) record[key] = JSON.parse(control.value);
          else if (control.type === "checkbox") record[key] = control.checked;
          else if (control.type === "number" || key.endsWith("_seconds")) {
            record[key] = control.value === "" ? null : Number(control.value);
          } else record[key] = control.value || null;
          control.setCustomValidity("");
          this.#candidate = undefined;
          this.#main.querySelector(".preview")?.remove();
        } catch {
          control.setCustomValidity("Enter valid JSON.");
          control.reportValidity();
        }
      });
      grid.append(field(key.replaceAll("_", " "), control));
    }
    return grid;
  }

  #settings() {
    const box = element("textarea");
    box.rows = 18;
    box.value = this.#draft ? JSON.stringify(this.#draft, null, 2) : "";
    this.#main.append(element("p", "This private configuration backup contains mapping identifiers. Use Diagnostics for a redacted report."));
    this.#main.append(field("Configuration document (v1 JSON)", box));
    const actions = element("div", null, "actions");
    actions.append(button("Copy private export", () => this.#run(async () => {
      const {document} = await this.#request("export");
      await this.#copy(JSON.stringify(document, null, 2), "Configuration");
    })));
    actions.append(button("Load current configuration", () => this.#loadDraft()));
    actions.append(button("Preview previous revision", () => this.#run(async () => {
      this.#candidate = {restore: true, details: await this.#request("previous")};
      this.#showCandidate();
    })));
    this.#main.append(actions, this.#previewActions(() => JSON.parse(box.value)));
  }

  #previewActions(document = () => this.#draft, logicalInput) {
    const actions = element("div", null, "actions");
    actions.append(button("Validate and preview changes", () => this.#run(async () => {
      if (this.#main.querySelector(":invalid")) throw new Error("Fix invalid fields before previewing.");
      const candidate = structuredClone(document());
      const tab = this.#tab;
      this.#main.querySelector(".preview")?.remove();
      this.#candidate = undefined;
      const details = await this.#request("preview", {document: candidate});
      if (tab !== this.#tab || (logicalInput && logicalInput !== this.#selectedInput)
          || JSON.stringify(candidate) !== JSON.stringify(document())) return;
      this.#candidate = {document: candidate, details, logicalInput,
        actionLabel: logicalInput ? "Save input changes" : undefined};
      this.#showCandidate();
    })));
    return actions;
  }

  #showCandidate(container = this.#main) {
    this.#main.querySelector(".preview")?.remove();
    const candidate = this.#candidate;
    const block = element("article", null, "preview");
    const {confirmation, ...preview} = candidate.details;
    const entity = preview.entity_changes?.find(item =>
      !candidate.logicalInput || item.logical_input === candidate.logicalInput);
    if (entity && candidate.logicalInput) block.append(element("p",
      `${entity.change === "existing" ? "Existing sensor will be updated" : "New sensor will be created"} · ${entity.name} · ${entity.entity_id}`,
      "sensor-preview"));
    if (container === this.#main) block.append(jsonBox(preview));
    const save = button(candidate.restore ? "Restore revision" :
      (candidate.actionLabel ?? "Activate changes"), () =>
      this.#run(async () => {
        const localStatus = container.querySelector("[role=status]");
        if (localStatus) localStatus.textContent = "Saving input…";
        if (this.#candidate !== candidate) return;
        if (candidate.keepTab && this.#entry) {
          sessionStorage.setItem("ede-tab:" + this.#entry, candidate.keepTab);
        }
        save.disabled = true;
        try {
        await this.#request(candidate.restore ? "restore" : "activate",
          {confirmation, ...(candidate.restore ? {} : {document: candidate.document})});
        if (candidate.document) {
          this.#inputsDocument = structuredClone(candidate.document);
        }
        await this.#loadDraft({render: false});
        await this.#refresh();
        this.#message.textContent = candidate.successMessage ?? "Configuration activated.";
        } catch (error) {
          if (localStatus) localStatus.textContent = error?.message || "Could not save this input.";
          else throw error;
        } finally {
          save.disabled = false;
        }
      }));
    block.append(save);
    container.append(block);
  }

  #simulation() {
    this.#main.append(element("p", "Results appear here in a separate trial. Live EDE entities and source inputs continue operating."));
    const source = element("select");
    for (const item of this.#status.sources ?? []) {
      const option = element("option", `${item.entity} · ${item.mapping}`);
      option.value = item.mapping;
      source.append(option);
    }
    const fault = element("select");
    for (const [value, label] of [
      ["unavailable", "Source unavailable"], ["delivery_stopped", "Observation delivery stopped"],
      ["stale", "Stale observation"], ["invalid_measurement", "Invalid measurement"],
      ["unexpected_category", "Unexpected categorical state"], ["contradictory_sources", "Contradictory sources"],
    ]) {
      const option = element("option", label);
      option.value = value;
      fault.append(option);
    }
    const seconds = element("input");
    seconds.type = "number";
    seconds.min = "1";
    seconds.max = "900";
    seconds.value = "60";
    const controls = element("div", null, "grid");
    controls.append(field("Exact source mapping", source), field("Fault", fault), field("Duration in seconds", seconds));
    const actions = element("div", null, "actions");
    actions.append(button("Start isolated simulation", () => this.#run(async () => {
      if (!source.value || !seconds.reportValidity()) return;
      await this._simulationRefresh("simulate", {identifier: source.value, fault: fault.value, seconds: Number(seconds.value)});
    })), button("Cancel simulation", () => this._simulationRefresh("cancel_simulation")),
    button("Refresh simulation", () => this._simulationRefresh()));
    this.#main.append(controls, actions);
  }

  async _simulationRefresh(operation = "simulation_status", args = {}) {
    await this.#run(async () => {
      const result = await this.#request(operation, args);
      if (this.#tab !== "Fault simulation") return;
      this.#main.querySelector(".simulation-status")?.remove();
      const panel = element("article", null, "simulation-status");
      panel.append(element("h3", result.active ? "Simulation active" : "No active simulation"),
        jsonBox(result.active ?? result.history));
      this.#main.append(panel);
      if (result.synthetic_lab_enabled && !this.#main.querySelector(".synthetic-lab")) {
        this.#syntheticLab();
      }
    });
  }

  #syntheticLab() {
    const lab = element("article", null, "synthetic-lab");
    const output = element("p");
    output.setAttribute("role", "status");
    const sources = element("div");
    const controls = element("div", null, "actions");
    const run = (action, source) => this.#run(async () => {
      const result = await this.#request("synthetic_lab", {lab_action: action, ...(source ? {identifier: source} : {})});
      if (!lab.isConnected) return;
      output.textContent = `${result.available ? result.value + "% available" : "Unavailable"} · Active source: ${result.active_source ?? "none"} · ${result.reason}`;
      sources.replaceChildren(dataTable(["Fixture", "Mode", "Reason", "Last observation (virtual UTC)"],
        result.sources.map(row => [row.source, row.mode, row.reason, row.observed_at])));
    });
    for (const source of ["primary", "backup"]) {
      controls.append(button(`Freeze ${source}`, () => run("freeze", source)),
        button(`Make ${source} unavailable`, () => run("unavailable", source)),
        button(`Restore ${source}`, () => run("restore", source)));
    }
    controls.append(button("Advance 15 seconds", () => run("advance")),
      button("Restore all fixtures", () => run("restore_all")));
    lab.append(element("h3", "Synthetic SOC sandbox lab"),
      element("p", "Freeze keeps the original observation. Advance the virtual clock to let it expire. Restore sends a fresh fixture. This lab does not publish entities or write history."),
      controls, output, sources);
    this.#main.append(lab);
    void run("status");
  }
}

if (!customElements.get("ede-monitoring-panel")) {
  customElements.define("ede-monitoring-panel", EDEMonitoringPanel);
}
