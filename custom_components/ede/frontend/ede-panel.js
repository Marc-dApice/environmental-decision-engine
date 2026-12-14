const TABS = [
  "Overview", "Inputs", "Input mappings", "Source health", "Resolved entities", "Reliability history",
  "Active fallback sources", "Incidents", "Diagnostics", "Settings", "Fault simulation",
];

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function numericSources(states, query = "") {
  const needle = query.trim().toLowerCase();
  return Object.entries(states).flatMap(([entity, state]) => {
    const attrs = state.attributes ?? {};
    const name = attrs.friendly_name || entity;
    const domain = entity.split(".")[0];
    const weather = domain === "weather"
      && !["unavailable", "unknown"].includes(state.state)
      && Number.isFinite(attrs.temperature)
      && ["°C", "°F", "K"].includes(attrs.temperature_unit);
    if (domain !== "sensor" && !weather) return [];
    const attribute = weather ? "temperature" : undefined;
    const label = `${name} (${entity}${weather ? " · temperature" : ""})`;
    return label.toLowerCase().includes(needle) ? [{entity, attribute, label}] : [];
  }).sort((a, b) => Number(b.entity.toLowerCase() === needle)
    - Number(a.entity.toLowerCase() === needle) || a.label.localeCompare(b.label));
}

function numericSourcePicker(states, label) {
  const wrapper = element("div");
  const search = element("input");
  search.type = "search";
  search.placeholder = "Friendly name or entity ID";
  search.autocomplete = "off";
  const select = element("select");
  wrapper.append(field(`Search ${label.toLowerCase()}`, search), field(label, select));
  let selected;
  const render = () => {
    const matches = numericSources(states, search.value);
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
  select.addEventListener("change", () => {
    const option = select.selectedOptions[0];
    selected = select.value && option
      ? {entity: select.value, attribute: option.dataset.attribute, label: option.textContent}
      : undefined;
    wrapper.dispatchEvent(new Event("input", {bubbles: true}));
  });
  render();
  return {element: wrapper, get value() { return select.value; },
    get attribute() { return select.selectedOptions[0]?.dataset.attribute; }};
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
      this.#inputsDocument = undefined;
      this.#draft = undefined;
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
    await this.#run(async () => {
      this.#status = await this.#request("status");
      if (this.#tab === "Inputs") {
        const {document} = await this.#request("export");
        this.#inputsDocument = document;
      }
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
        this.#render();
        if (tab === "Inputs") void this.#refresh();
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
        this.#inputList(inputs);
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
      if (!this.#draft.logical_inputs.some(item => item.identifier === this.#selectedInput)) {
        this.#selectedInput = this.#draft.logical_inputs[0]?.identifier;
      }
      this.#candidate = undefined;
      this.#render();
    });
  }

  #inputList(statusInputs) {
    this.#main.append(element("p",
      "A logical input groups sources for the same measurement. The active source can differ from the configured primary. Refresh to check the latest selection."));
    if (!this.#inputsDocument) return;
    this.#main.append(button("Add Input", () => this.#addInput()));
    const {logical_inputs: inputs, source_mappings: sources, revision} = this.#inputsDocument;
    if (!inputs.length) {
      const message = element("p");
      message.append("No logical inputs are configured. Use Add Input to map your first sensor.");
      this.#main.append(message);
      return;
    }
    const selectionCurrent = revision === this.#status.revision;
    this.#main.append(dataTable(["Logical input", "Primary source", "Backup sources", "Active source", "Edit"],
      inputs.map(input => {
        const mappings = sources.filter(source => source.logical_input_id === input.identifier)
          .sort((left, right) => left.priority - right.priority
            || left.identifier.localeCompare(right.identifier));
        const label = source => source.entity_id + (source.enabled === false ? " (disabled)" : "");
        const result = selectionCurrent
          ? statusInputs.find(item => item.logical_input === input.identifier) : undefined;
        const selected = mappings.filter(source => source.physical_source_id === result?.selected);
        return [
          `${input.display_name} · ${input.identifier}`,
          mappings.length ? label(mappings[0]) : "None configured",
          mappings.slice(1).map(label).join(", ") || "None configured",
          !result ? "Selection unavailable" : selected.length === 1
            ? selected[0].entity_id : result.selected ?? "No active source",
          button(`Edit ${input.display_name}`, () => {
            this.#selectedInput = input.identifier;
            this.#candidate = undefined;
            this.#tab = "Input mappings";
            this.#render();
            if (!this.#draft) void this.#loadDraft();
          }),
        ];
      })));
    this.#main.append(element("p", "Use Input mappings to review or change source configuration."));
  }

  #addInput() {
    if (this.#main.querySelector(".add-input")) return;
    const form = element("form", null, "add-input");
    const fieldInput = (type = "text") => {
      const input = element("input");
      input.type = type;
      return input;
    };
    const name = fieldInput(), identifier = fieldInput(), unit = fieldInput();
    const scope = fieldInput(), freshness = fieldInput("number");
    const verified = fieldInput("checkbox");
    for (const control of [name, identifier, scope, freshness, verified]) control.required = true;
    freshness.min = "1";
    freshness.value = "300";
    const states = this.#hass.states;
    const primary = numericSourcePicker(states, "Primary source");
    const backup = numericSourcePicker(states, "Backup source (optional)");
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
    form.addEventListener("value-changed", invalidate);
    const preview = button("Preview new input", () => {});
    preview.type = "submit";
    form.append(element("h3", "Add numeric input"),
      element("p", "Search by friendly name or full entity ID. A weather entity contributes its temperature, not its forecast state. Choose sources that measure the same thing. Number helpers are not listed."),
      field("Input name", name), field("Input ID (for example outdoor_temperature)", identifier),
      field("Measurement scope", scope), field("Output unit", unit),
      field("Fresh for seconds", freshness), primary.element, backup.element,
      field("I verified the sensors measure this input and scope", verified), preview, feedback,
      button("Cancel adding input", () => { invalidate(); form.remove(); }));
    form.addEventListener("submit", event => {
      event.preventDefault();
      void (async () => {
        invalidate();
        const attempt = version;
        status.textContent = "Preparing preview…";
        preview.disabled = true;
        try {
          if (!primary.value) throw new Error("Choose a primary sensor.");
          const result = await this.#request("preview_add_input", {
          logical_input: identifier.value, display_name: name.value, unit: unit.value,
          measurement_scope: scope.value, freshness: Number(freshness.value),
          entity: primary.value, ...(primary.attribute ? {entity_attribute: primary.attribute} : {}),
          ...(backup.value ? {backup: backup.value} : {}),
          ...(backup.attribute ? {backup_entity_attribute: backup.attribute} : {}),
          verified: verified.checked,
        });
        if (attempt !== version || !form.isConnected) return;
        this.#candidate = {document: result.document, details: result.details,
          logicalInput: result.details.added[0], actionLabel: "Save new input",
          successMessage: "Input saved."};
          status.textContent = "Preview ready.";
          this.#showCandidate(feedback);
        } catch (error) {
          if (attempt === version && form.isConnected) {
            status.textContent = error?.message || "Could not preview this input.";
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
    const guidance = element("article", null, "workflow-guidance");
    guidance.append(element("h3", "Map Home Assistant sources to one EDE sensor"),
      element("p", "EDE observes existing Home Assistant entities and publishes one stable resolved sensor for each logical input."));
    const steps = element("ol");
    for (const text of [
      "Choose an existing Home Assistant entity as the physical source.",
      "Select an existing logical input to add a fallback to the same sensor. Create a new logical input only for a different measurement.",
      "Confirm that unit, meaning and measurement scope match, then set source priority.",
      "Preview the sensor name and entity ID, then save the source.",
    ]) steps.append(element("li", text));
    guidance.append(steps);
    this.#main.append(guidance, element("p",
      "Choose a logical input below to review its primary and fallback sources in priority order."));
    if (!this.#draft) return;
    if (!this.#draft.logical_inputs.length) {
      const message = element("p");
      message.append("Create the first logical input from ",
        this.#link("Settings → Devices & services → EDE → Configure", "/config/integrations/integration/ede"),
        ". Return to EDE in the sidebar to add backup sources.");
      this.#main.append(message);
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
    this.#main.append(field("Logical input", inputPicker));
    const input = this.#draft.logical_inputs.find(item => item.identifier === this.#selectedInput);
    if (!input) return;
    const published = (this.#status.entities ?? []).find(item => item.logical_input === input.identifier);
    if (published) this.#main.append(element("p",
      `Published sensor · ${published.name} · ${published.entity_id || published.suggested_entity_id}`));
    const mappings = this.#draft.source_mappings
      .filter(source => source.logical_input_id === input.identifier)
      .sort((left, right) => left.priority - right.priority);
    mappings.forEach((mapping, index) => {
      const details = element("details", null, "source-card");
      const role = index === 0 ? "Primary source" : `Backup source ${index}`;
      details.append(element("summary", `${role} · ${mapping.entity_id} · priority ${mapping.priority}`));
      details.append(this.#editor(mapping, ["identifier", "logical_input_id", "registry_id"]));
      const actions = element("div", null, "actions");
      actions.append(button("Preview observation", () => this.#run(async () => {
        const observation = await this.#request("preview_source", {
          document: this.#draft, identifier: mapping.identifier,
        });
        details.querySelector("pre")?.remove();
        details.append(jsonBox(observation));
      })), button("Remove from draft", () => {
        if (!window.confirm(`Remove ${mapping.entity_id} from this draft?`)) return;
        this.#draft.source_mappings = this.#draft.source_mappings.filter(source => source !== mapping);
        this.#candidate = undefined;
        this.#render();
      }));
      details.append(actions);
      this.#main.append(details);
    });
    this.#main.append(this.#backupForm(input, mappings));
    this.#main.append(this.#previewActions(() => this.#draft, input.identifier));
  }

  #link(label, href) {
    const link = element("a", label);
    link.href = href;
    return link;
  }

  #backupForm(input, mappings) {
    const block = element("article", null, "source-card");
    block.append(element("h3", mappings.length ? "Add a backup source" : "Add the first source"),
      element("p", "The source must measure the same value, unit and scope as this logical input."));
    const entityPicker = element("ha-entity-picker");
    entityPicker.hass = this.#hass;
    entityPicker.setAttribute("allow-custom-entity", "");
    let entityId = "";
    entityPicker.addEventListener("value-changed", event => {
      entityId = event.detail?.value ?? "";
    });
    const sourceUnit = element("input");
    sourceUnit.value = input.unit ?? "";
    const priority = element("input");
    priority.type = "number";
    priority.min = "0";
    priority.required = true;
    priority.value = String(mappings.length ? Math.max(...mappings.map(item => item.priority)) + 100 : 100);
    const freshness = element("input");
    freshness.type = "number";
    freshness.min = "1";
    freshness.required = true;
    freshness.value = "300";
    const cadence = element("input");
    cadence.type = "number";
    cadence.min = "1";
    const recovery = element("input");
    recovery.type = "number";
    recovery.min = "1";
    recovery.required = true;
    recovery.value = "3";
    const scope = element("input");
    scope.value = input.measurement_scope ?? "";
    scope.readOnly = true;
    const verified = element("input");
    verified.type = "checkbox";
    const grid = element("div", null, "grid");
    grid.append(field("Home Assistant source entity", entityPicker),
      field("Source unit", sourceUnit), field("Priority (lower is preferred)", priority),
      field("Fresh for seconds", freshness), field("Expected delivery interval in seconds", cadence),
      field("Distinct observations before recovery", recovery), field("Measurement scope", scope),
      field("I verified this source measures the same input and scope", verified));
    const preview = button("Preview backup source", () => this.#run(async () => {
      if (!entityId) throw new Error("Choose a Home Assistant source entity.");
      if (!verified.checked) throw new Error("Confirm semantic equivalence before previewing.");
      if ([priority, freshness, recovery].some(control => !control.reportValidity())) return;
      const result = await this.#request("preview_add_source", {
        logical_input: input.identifier,
        entity: entityId,
        source_unit: sourceUnit.value,
        measurement_scope: scope.value,
        priority: Number(priority.value),
        freshness: Number(freshness.value),
        ...(cadence.value ? {cadence: Number(cadence.value)} : {}),
        recovery: Number(recovery.value),
        verified: true,
      });
      this.#candidate = {
        document: result.document,
        details: result.details,
        logicalInput: input.identifier,
        actionLabel: "Save backup source",
        successMessage: "Backup source saved.",
      };
      this.#showCandidate();
    }));
    block.append(grid, preview);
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
    if (entity) block.append(element("p",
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
