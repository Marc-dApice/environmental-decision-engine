const TABS = [
  "Overview", "Inputs", "Input mappings", "Decision trace", "Source health", "Resolved entities", "Reliability history",
  "Active fallback sources", "Incidents", "Diagnostics", "Settings", "Fault simulation",
];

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
        observed: evidence?.last_observation,
        freshness: mapping.freshness_seconds,
      };
    });
  const decisions = (status.shadow_decisions ?? []).filter(item =>
    item.schema_version === 1 && item.output === output.logical_input
    && item.revision === document.revision && item.mode === "shadow"
    && item.action_sent === false && typeof item.evaluated_at === "string");
  return {output, resolved, mappings, decisions};
}

const RULE_REASONS = {
  matched_clause: "Matched clause",
  unresolved_clause: "A condition could not be evaluated",
  missing_required_inputs: "Required readings were unavailable",
  no_matching_clause: "No clause matched",
};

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
  header, main { max-width: 78rem; margin: auto; padding: 1rem; }
  h1, h2, h3 { line-height: 1.25; }
  nav, .actions { display: flex; flex-wrap: wrap; gap: .5rem; margin-block: .75rem; }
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
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(17rem, 100%), 1fr)); gap: .75rem; }
  article, details { padding: .85rem; margin: .5rem 0; background: var(--card-background-color);
    border: 1px solid var(--divider-color); border-radius: .7rem; }
  summary { cursor: pointer; }
  a { color: var(--primary-color); }
  .source-card h3 { margin-block: 0 .35rem; }
  .sensor-preview { border-inline-start: .3rem solid var(--primary-color); }
  .add-input, .input-preview { overflow-wrap: anywhere; min-width: 0; }
`;

class EDEMonitoringPanel extends HTMLElement {
  #hass;
  #entry;
  #loading = false;
  #tab = "Overview";
  #status = {};
  #inputsDocument;
  #draft;
  #traceDocument;
  #traceOutput;
  #candidate;
  #selectedInput;
  #message;
  #main;
  #nav;
  #versions;
  #timer;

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
    header.append(this.#nav);
    this.#message = element("p");
    this.#message.setAttribute("role", "status");
    header.append(this.#message);
    this.#main = element("main");
    root.append(header, this.#main);
    this.#render();
  }

  connectedCallback() {
    if (!this.#timer) this.#timer = window.setInterval(() => {
      if (this.#tab === "Fault simulation" && this.#entry) void this._simulationRefresh();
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
  }

  set panel(value) {
    const next = value?.config?.entry_id;
    this.#renderVersions(value?.config?.versions);
    if (next && next !== this.#entry) {
      this.#entry = next;
      const previousTab = sessionStorage.getItem(`ede-tab:${next}`);
      if (TABS.includes(previousTab)) this.#tab = previousTab;
      this.#status = {};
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
    if (this.#loading) return;
    this.#loading = true;
    const entry = this.#entry;
    let viewedTab;
    await this.#run(async () => {
      const status = await this.#request("status");
      if (entry !== this.#entry) return;
      this.#status = status;
      viewedTab = this.#tab;
      if (this.#tab === "Inputs") {
        const {document} = await this.#request("export");
        if (entry !== this.#entry) return;
        this.#inputsDocument = document;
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
      this.#render();
    });
    this.#loading = false;
    if (entry !== this.#entry || (viewedTab && viewedTab !== this.#tab && this.#tab === "Decision trace")) {
      void this.#refresh();
    }
  }

  async #copy(value, label) {
    await this.#run(async () => {
      await navigator.clipboard.writeText(value);
      this.#message.textContent = `${label} copied.`;
    });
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

  #render() {
    this.#nav.replaceChildren();
    for (const tab of TABS) {
      const control = button(tab, () => {
        this.#tab = tab;
        if (this.#entry) sessionStorage.setItem(`ede-tab:${this.#entry}`, tab);
        this.#render();
        if (["Inputs", "Decision trace"].includes(tab)) void this.#refresh();
          if (tab === "Fault simulation") void this._simulationRefresh();
        if ((tab === "Settings" || tab === "Input mappings") && !this.#draft) {
          void this.#loadDraft();
        }
      });
      if (tab === this.#tab) control.setAttribute("aria-current", "page");
      this.#nav.append(control);
    }
    this.#main.replaceChildren(element("h2", this.#tab));
    if (this.#status.error) this.#main.append(element("p", this.#status.error));
    if (!["Input mappings", "Settings"].includes(this.#tab)) {
      this.#main.append(button("Refresh", () => this.#refresh()));
    }
    const {sources = [], inputs = [], entities = [], incidents = [], diagnostics = []} = this.#status;
    switch (this.#tab) {
      case "Overview":
        this.#main.append(element("p",
          `${inputs.length} logical inputs • ${sources.length} sources • ${incidents.length} active incidents`));
        if (!inputs.length) {
          const empty = element("p");
          empty.append("No inputs are configured. Create the first input from ",
            this.#link("Settings → Devices & services → EDE → Configure", "/config/integrations/integration/ede"),
            ", then return here to add its fallback source.");
          this.#main.append(empty);
        } else {
          this.#main.append(element("p",
            "Open Input mappings to review source priority, add a fallback and preview the published sensor before saving."));
        }
        break;
      case "Inputs":
        this.#inputList();
        break;
      case "Input mappings":
        this.#mappings();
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

  async #loadDraft() {
    await this.#run(async () => {
      const {document} = await this.#request("export");
      this.#draft = document;
      this.#inputsDocument = structuredClone(document);
      if (!this.#draft.logical_inputs.some(item => item.identifier === this.#selectedInput)) {
        this.#selectedInput = this.#draft.logical_inputs[0]?.identifier;
      }
      this.#candidate = undefined;
      this.#render();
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
      const model = outputTrace(this.#status, this.#traceDocument,
        outputs.find(item => item.logical_input === select.value));
      diagram.replaceChildren();
      if (!model) {
        diagram.append(element("p", "Waiting for matching configuration and monitoring data. Refresh if needed."));
        return;
      }
      const {output: active, resolved, mappings, decisions} = model;
      const state = active.state?.available ? (active.state.value ?? "Unknown") : "Unavailable";
      const outputNode = element("div", null, "trace-node");
      outputNode.append(element("strong", "Output: " + active.name), element("p", "Value: " + state));
      diagram.append(outputNode);
      const declarations = (this.#traceDocument.rules ?? []).filter(item => item.output === active.logical_input);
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
        branch.append(mappingNode, arrow, inputNode);
        branches.append(branch);
      }
      diagram.append(branches);
    };
    select.addEventListener("change", () => {
      this.#traceOutput = select.value;
      draw();
    });
    draw();
  }

  #inputList() {
    this.#main.append(element("p",
      "Register one Home Assistant reading per input. Use Input mappings to assign primary and backup roles."));
    if (!this.#inputsDocument) return;
    this.#main.append(button("Add Input", () => this.#addInput()));
    const {registered_inputs: inputs = []} = this.#inputsDocument;
    if (!inputs.length) {
      this.#main.append(element("p", "No readings are registered yet."));
      return;
    }
    this.#main.append(dataTable(["Input name", "Input ID", "Home Assistant reading", "Type", "Unit"],
      inputs.map(input => [
        input.display_name || input.entity_id,
        input.identifier,
        input.entity_id + (input.entity_attribute ? ` · ${input.entity_attribute}` : " · state"),
        input.data_type ?? "Set in mapping",
        input.source_unit ?? "Set in mapping",
      ])));
  }

  #addInput() {
    if (this.#main.querySelector(".add-input")) return;
    const form = element("form", null, "add-input");
    const name = element("input");
    name.required = true;
    const source = numericSourcePicker(() => this.#hass.states, "Home Assistant reading");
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
      element("p", "New registrations get an internal ede_input. ID. They do not create a Home Assistant sensor."),
      field("Input name", name), source.element, preview, feedback,
      button("Cancel adding input", () => { invalidate(); form.remove(); }));
    form.addEventListener("submit", event => {
      event.preventDefault();
      void (async () => {
        invalidate();
        const attempt = version;
        preview.disabled = true;
        try {
          if (!source.value) throw new Error("Choose one Home Assistant reading.");
          const result = await this.#request("preview_register_input", {
            display_name: name.value, entity: source.value,
            ...(source.attribute ? {entity_attribute: source.attribute} : {}),
          });
          if (attempt !== version || !form.isConnected) return;
          this.#candidate = {document: result.document, details: result.details,
            actionLabel: "Register input", successMessage: "Input registered. Open Input mappings to use it."};
          const inputs = result.document.registered_inputs ?? [];
          const id = inputs.at(-1)?.identifier;
          status.textContent = id
            ? "Input ID: " + id + ". This does not create or change a mapped sensor."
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
    this.#main.append(button("New mapped input", () => {
      if (!this.#main.querySelector(".new-mapping")) {
        const form = this.#mappingForm(undefined, []);
        form.classList.add("new-mapping");
        this.#main.prepend(form);
      }
    }));
    if (!this.#draft.logical_inputs.length) {
      this.#main.append(element("p", "No mapped inputs yet. Register a reading in Inputs, then choose New mapped input."));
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
    this.#main.append(this.#mappingForm(input, mappings));
    this.#main.append(this.#previewActions(() => this.#draft, input.identifier));
  }

  #link(label, href) {
    const link = element("a", label);
    link.href = href;
    return link;
  }

  #mappingForm(input, mappings) {
    const block = element("article", null, "source-card");
    const creating = !input;
    const makeInput = (label, value = "", type = "text", required = true) => {
      const control = element("input");
      control.type = type;
      control.value = value;
      control.required = required;
      block.append(field(label, control));
      return control;
    };
    block.append(element("h3", creating ? "New mapped input" :
      mappings.length ? "Add a backup source" : "Add the first source"));
    const inputs = this.#draft.registered_inputs ?? [];
    const used = new Set(mappings.map(item => item.registered_input_id));
    const choices = inputs.filter(item => !used.has(item.identifier));
    if (!choices.length) {
      block.append(element("p", "No unused registered readings. Add a reading from Inputs first."));
      return block;
    }
    const source = element("select");
    source.setAttribute("aria-label", "Registered input");
    const placeholder = element("option", "Choose a registered input");
    placeholder.value = "";
    source.append(placeholder);
    for (const reading of choices) {
      const label = reading.display_name
        ? `${reading.display_name} (${reading.entity_id})` : reading.entity_id;
      const option = element("option", label + (reading.entity_attribute ? ` · ${reading.entity_attribute}` : ""));
      option.value = reading.identifier;
      source.append(option);
    }
    block.append(field("Registered input", source));
    const name = creating ? makeInput("Mapped input name") : undefined;
    const identifier = creating ? makeInput("Mapped input ID") : undefined;
    const scope = makeInput("Measurement scope", input?.measurement_scope ?? "");
    scope.readOnly = !creating;
    const unit = creating ? makeInput("Output unit", "", "text", false) : undefined;
    const sourceUnit = makeInput("Source unit", input?.unit ?? "", "text", false);
    const priority = makeInput("Priority (lower is preferred)",
      String(mappings.length ? Math.max(...mappings.map(item => item.priority)) + 10 : 10), "number");
    priority.min = "0";
    const freshness = makeInput("Fresh for seconds", "300", "number");
    const cadence = makeInput("Expected delivery interval in seconds", "", "number", false);
    const recovery = makeInput("Distinct observations before recovery", "3", "number");
    for (const control of [freshness, cadence, recovery]) control.min = "1";
    const verified = makeInput("I verified this source measures the same input and scope", "", "checkbox");
    const invalidate = () => {
      this.#candidate = undefined;
      this.#main.querySelector(".preview")?.remove();
    };
    block.addEventListener("input", invalidate);
    block.addEventListener("change", invalidate);
    source.addEventListener("change", () => {
      const reading = choices.find(item => item.identifier === source.value);
      sourceUnit.value = reading?.source_unit ?? input?.unit ?? "";
      sourceUnit.readOnly = Boolean(reading?.source_unit);
      if (unit && !unit.value) unit.value = sourceUnit.value;
    });
    block.append(button(creating ? "Preview mapped input" : "Preview backup source", () => this.#run(async () => {
      if (!source.value) throw new Error("Choose a registered input.");
      if (!verified.checked) throw new Error("Confirm the measurement and scope before previewing.");
      if (Array.from(block.querySelectorAll("input")).some(control => !control.reportValidity())) return;
      const payload = () => ({
        registered_input_id: source.value, new_mapping: creating,
        logical_input: input?.identifier ?? identifier.value,
        ...(creating ? {display_name: name.value, unit: unit.value} : {}),
        source_unit: sourceUnit.value,
        measurement_scope: scope.value,
        priority: Number(priority.value),
        freshness: Number(freshness.value),
        ...(cadence.value ? {cadence: Number(cadence.value)} : {}),
        recovery: Number(recovery.value), verified: verified.checked,
      });
      const request = payload();
      const result = await this.#request("preview_map_registered", request);
      if (!block.isConnected || JSON.stringify(request) !== JSON.stringify(payload())) return;
      this.#candidate = {document: result.document, details: result.details,
        logicalInput: input?.identifier ?? result.details.added[0],
        actionLabel: creating ? "Save mapped input" : "Save backup source",
        successMessage: creating ? "Mapped input saved." : "Backup source saved."};
      this.#showCandidate(block);
    })));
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
        save.disabled = true;
        try {
        await this.#request(candidate.restore ? "restore" : "activate",
          {confirmation, ...(candidate.restore ? {} : {document: candidate.document})});
        if (candidate.document) {
          this.#inputsDocument = structuredClone(candidate.document);
        }
        await this.#loadDraft();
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
