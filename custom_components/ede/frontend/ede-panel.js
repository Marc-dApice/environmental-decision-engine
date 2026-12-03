const TABS = [
  "Overview", "Input mappings", "Source health", "Resolved entities", "Reliability history",
  "Active fallback sources", "Incidents", "Diagnostics", "Settings", "Fault simulation",
];

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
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
  p[role=status] { min-height: 1.3em; margin: 0; color: var(--secondary-text-color); }
  .table { overflow: auto; }
  table { width: 100%; border-collapse: collapse; }
  td, th { text-align: start; padding: .65rem; border-bottom: 1px solid var(--divider-color); }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; padding: 1rem;
    background: var(--card-background-color); border-radius: .5rem; max-height: 26rem; overflow: auto; }
  textarea { box-sizing: border-box; width: 100%; resize: vertical; }
  label { display: grid; margin-block: .5rem; gap: .35rem; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(17rem, 100%), 1fr)); gap: .75rem; }
  article, details { padding: .85rem; margin: .5rem 0; background: var(--card-background-color);
    border: 1px solid var(--divider-color); border-radius: .7rem; }
  summary { cursor: pointer; }
`;

class EDEMonitoringPanel extends HTMLElement {
  #hass;
  #entry;
  #loading = false;
  #tab = "Overview";
  #status = {};
  #draft;
  #candidate;
  #message;
  #main;
  #nav;
  #timer;

  constructor() {
    super();
    const root = this.attachShadow({mode: "open"});
    root.append(element("style", STYLE));
    const header = element("header");
    header.append(element("h1", "Environmental Decision Engine"));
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
      if (this.#tab === "Fault simulation" && this.#entry) void this.#simulationRefresh();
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
    if (next && next !== this.#entry) {
      this.#entry = next;
      this.#draft = undefined;
      this.#candidate = undefined;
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
    await this.#run(async () => {
      this.#status = await this.#request("status");
      this.#render();
    });
    this.#loading = false;
  }

  async #copy(value, label) {
    await this.#run(async () => {
      await navigator.clipboard.writeText(value);
      this.#message.textContent = `${label} copied.`;
    });
  }

  #render() {
    this.#nav.replaceChildren();
    for (const tab of TABS) {
      const control = button(tab, () => {
        this.#tab = tab;
        this.#render();
          if (tab === "Fault simulation") void this.#simulationRefresh();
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
        if (!inputs.length) this.#main.append(element("p",
          "Add a mapping in the integration's Configure menu using the Home Assistant entity selector."));
        break;
      case "Input mappings":
        this.#mappings();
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
      this.#candidate = undefined;
      this.#render();
    });
  }

  #mappings() {
    this.#main.append(element("p", "Use the integration's Configure menu to add a source with the native entity selector."));
    if (!this.#draft) return;
    for (const input of this.#draft.logical_inputs) {
      const group = element("details");
      group.append(element("summary", input.display_name || input.identifier));
      group.append(this.#editor(input, ["identifier", "domain"]));
      for (const mapping of this.#draft.source_mappings.filter(s => s.logical_input_id === input.identifier)
        .sort((left, right) => left.priority - right.priority)) {
        const details = element("details");
        details.append(element("summary", `${mapping.priority} · ${mapping.entity_id}`));
        details.append(this.#editor(mapping, ["identifier", "logical_input_id", "registry_id"]));
        details.append(button("Preview observation", () => this.#run(async () => {
          const observation = await this.#request("preview_source", {
            document: this.#draft, identifier: mapping.identifier,
          });
          details.querySelector("pre")?.remove();
          details.append(jsonBox(observation));
        })));
        details.append(button("Remove mapping from draft", () => {
          if (!window.confirm(`Remove ${mapping.entity_id} from this draft?`)) return;
          this.#draft.source_mappings = this.#draft.source_mappings.filter(s => s !== mapping);
          this.#candidate = undefined;
          this.#render();
        }));
        group.append(details);
      }
      this.#main.append(group);
    }
    this.#main.append(this.#previewActions());
  }

  #editor(record, locked) {
    const grid = element("div", null, "grid");
    for (const [key, value] of Object.entries(record)) {
      if (locked.includes(key)) continue;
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
          if (key === "entity_id" && "registry_id" in record) record.registry_id = null;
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

  #previewActions(document = () => this.#draft) {
    const actions = element("div", null, "actions");
    actions.append(button("Validate and preview changes", () => this.#run(async () => {
      if (this.#main.querySelector(":invalid")) throw new Error("Fix invalid fields before previewing.");
      const candidate = structuredClone(document());
      this.#candidate = {document: candidate, details: await this.#request("preview", {document: candidate})};
      this.#showCandidate();
    })));
    return actions;
  }

  #showCandidate() {
    this.#main.querySelector(".preview")?.remove();
    const candidate = this.#candidate;
    const block = element("article", null, "preview");
    const {confirmation, ...preview} = candidate.details;
    block.append(jsonBox(preview), button(candidate.restore ? "Restore revision" : "Activate changes", () =>
      this.#run(async () => {
        await this.#request(candidate.restore ? "restore" : "activate",
          {confirmation, ...(candidate.restore ? {} : {document: candidate.document})});
        await this.#loadDraft();
        await this.#refresh();
        this.#message.textContent = "Configuration activated.";
      })));
    this.#main.append(block);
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
      await this.#simulationRefresh("simulate", {identifier: source.value, fault: fault.value, seconds: Number(seconds.value)});
    })), button("Cancel simulation", () => this.#simulationRefresh("cancel_simulation")),
    button("Refresh simulation", () => this.#simulationRefresh()));
    this.#main.append(controls, actions);
  }

  async #simulationRefresh(operation = "simulation_status", args = {}) {
    await this.#run(async () => {
      const result = await this.#request(operation, args);
      if (this.#tab !== "Fault simulation") return;
      this.#main.querySelector(".simulation-status")?.remove();
      const panel = element("article", null, "simulation-status");
      panel.append(element("h3", result.active ? "Simulation active" : "No active simulation"),
        jsonBox(result.active ?? result.history));
      this.#main.append(panel);
    });
  }
}

if (!customElements.get("ede-monitoring-panel")) {
  customElements.define("ede-monitoring-panel", EDEMonitoringPanel);
}
