"use strict";
// Workspace adapter for the shared catalog. Keep snapshots on the form so a
// moving stream, a chat switch or a change of assignment cannot retarget a label.
const CapabilityPanel = (() => {
  const cap = SiriCapabilities;
  const pending = new WeakMap();
  const time = (at) => new Date(at).toLocaleString();
  const labelable = (s) => cap.eligible(s) && s.samples.length;
  const history = () => R.annotations || [];
  const last = (e) => e.revisions.at(-1);
  const detail = (x) => x.name + " · " + x.sample.value + " " + x.unit + " · " + time(x.sample.at);
  const trend = (s) =>
    cap.settings(R, s.adapter).changes ? cap.trend(s.samples, s.samples.length - 1) : null;
  function badge(s) {
    const result = trend(s);
    if (!result) return "";
    return (
      '<small class="mint">' + result.direction + " recent range · " + result.count + " reports</small>"
    );
  }
  function labelButton(s, j, x) {
    if (!labelable(s) || !x) return "";
    const known = history().find((e) => e.id === s.id + ":" + x.sequence);
    return btn(
      "annotate:" + j + ":" + x.sequence,
      known ? "Review label" : "Label event",
      "tag",
      "action quiet",
      'aria-label="' + esc("Label " + s.name + " report " + (x.sequence + 1)) + '"',
    );
  }
  function edit(event) {
    const existing = history().find((v) => v.id === event.id);
    const target = existing || event;
    const revisions = target.revisions || [];
    const prior = revisions.at(-1);
    show(
      prior ? "Review event label" : "What just happened?",
      form(
        "eventLabel",
        note("Frozen report · " + esc(detail(target.evidence[0]))) +
          (target.change
            ? intro(
                target.change.direction +
                  " the previous " +
                  target.change.count +
                  " reports’ range of " +
                  target.change.low +
                  " to " +
                  target.change.high +
                  ".",
              )
            : "") +
          (target.evidence.length > 1
            ? "<details><summary>Also kept with this event · " +
              (target.evidence.length - 1) +
              "</summary>" +
              target.evidence
                .slice(1)
                .map((x) => intro(esc(detail(x))))
                .join("") +
              "</details>"
            : "") +
          field(
            "What did you observe?",
            "eventText",
            prior?.label || "",
            "text",
            'maxlength="160" autofocus required placeholder="For example, the pump started"',
          ) +
          select(
            "How certain are you?",
            "certainty",
            prior ? ["Observed", "Unsure", "Retracted"] : ["Observed", "Unsure"],
            prior?.certainty || "Observed",
          ) +
          intro(
            "Saved in this chat as a human report with the readings shown. No recording, model update or automatic sharing.",
          ) +
          (revisions.length
            ? "<details><summary>Revision history · " +
              revisions.length +
              "</summary>" +
              revisions
                .map((r) => intro(esc(time(r.at) + " · " + r.certainty + " · " + r.label)))
                .join("") +
              "</details>"
            : ""),
        prior ? "Save revision" : "Save label",
        "labelHistory",
      ),
      "tag",
    );
    pending.set($("eventLabel"), { room: R, target, existing });
  }
  async function saveLabel(f, d) {
    const draft = pending.get(f);
    assert(draft && draft.room === R && modal.contains(f), "Reopen the event.");
    const { target, existing } = draft;
    const old = history();
    assert(old.find((v) => v.id === target.id) === existing, "Reopen the latest revision.");
    assert(existing || old.length < 500, "This chat has 500 protected events. Start a new chat.");
    const event = cap.annotate(target, d.eventText, d.certainty, ownerKey || "guest");
    const updated = existing ? old.map((v) => (v === existing ? event : v)) : [...old, event];
    R.annotations = updated;
    try {
      await save();
    } catch (e) {
      if (draft.room.annotations === updated) draft.room.annotations = old;
      throw e;
    }
    if (R === draft.room && modal.contains(f)) {
      dismiss();
      render();
      tell("Human report saved · Unverified");
    }
  }
  function labels() {
    const events = history(),
      stats = cap.evaluation(events);
    const latest = R.sensors
      .flatMap((s, j) => {
        if (!inGroup(s, R.focusSystem) || !labelable(s)) return [];
        const x = s.samples.at(-1);
        return [{ s, x, j }];
      })
      .sort((a, b) => b.x.at - a.x.at);
    show(
      "Event labels",
      intro(
        "Select a retained reading to describe it. Use the observation log for an earlier report. For a preview, choose Assign sensor and Private history to label future reports. Replays and location stay excluded.",
      ) +
        (latest.length
          ? menu(
              latest
                .map(({ s, x, j }) =>
                  item(
                    "annotate:" + j + ":" + x.sequence,
                    "tag",
                    s.name + " · " + x.value + " " + s.unit,
                    time(x.at),
                  ),
                )
                .join(""),
            )
          : "") +
        "<h3>Local comparison</h3>" +
        kv(
          info("Later changes compared", stats.scored) +
            info("Matching direction · agreements", stats.matches) +
            info("Most common label · agreements", stats.baseline) +
            info("Withheld", stats.withheld),
        ) +
        intro(
          "Compares observed labels on later changes with earlier sessions of the same input. A tie or fewer than two supporting sessions withholds a guess. Agreement measures consistency only.",
        ) +
        "<h3>Reports in this chat · " +
        events.length +
        "</h3>" +
        menu(
          events
            .map((event, index) =>
              item(
                "revision:" + index,
                "tag",
                last(event).label,
                last(event).certainty + " · " + detail(event.evidence[0]),
              ),
            )
            .reverse()
            .join(""),
        ),
      "tag",
      true,
    );
  }
  async function open() {
    show("Sensor capabilities", '<p id="catalogState">Checking device information…</p>', "layers");
    const token = $("catalogState");
    const inventory = deviceSensors.discovery;
    await inventory?.refresh();
    if (!modal.contains(token)) return;
    const list = [...sources, { name: "manual", title: "External instrument" }];
    show(
      "Sensor capabilities",
      intro(
        "Choose how this chat analyzes each input. Starting a sensor and keeping its history are separate choices.",
      ) +
        menu(
          item(
            "packStorage",
            "hard-drive",
            "Models and storage",
            "Browser packs, budget and automatic cleanup",
          ) +
            item(
              "capPlacement",
              "network",
              "Processing location",
              "This device · Check your other computers",
            ) +
            item(
              "labelHistory",
              "tag",
              "Event labels",
              history().length + " local reports · Review and correct",
            ),
        ) +
        "<h3>On this device</h3>" +
        menu(
          list
            .map(({ name, title, available }) => {
              const options = cap.settings(R, name);
              return item(
                "capInput:" + name,
                "activity",
                title,
                (name === "manual"
                  ? "Manual"
                  : active.has(name)
                    ? "In use"
                    : inventory?.state(name).detail ??
                      (available ? "API available · Hardware unverified" : "Unsupported here")) +
                  " · " +
                  (options.changes ? "Changes on" : "Readings only") +
                  " · " +
                  options.reports +
                  " reports",
              );
            })
            .join(""),
        ),
      "layers",
      true,
    );
  }
  function placement() {
    const access = node && me && session && allowed("resources.offer");
    show(
      "Processing location",
      kv(
        info("Sensor analysis", "This device") +
          info("Sensor data sent by this check", "None") +
          info("Automatic remote fallback", "Off"),
      ) +
        intro(
          "The private site check compares one pack with the declared offers on your enrolled devices. Your verified node receives a signed request with the pack name and site. Processing stays here.",
        ) +
        (access
          ? form(
              "checkPlacement",
              select(
                "Analysis",
                "taskTitle",
                cap.tasks.map((id) => cap.packs[id].title),
              ) +
                field("Site ID", "requestedSite", "", "text", 'maxlength="128" required') +
                '<div id="placementResult" role="status"></div>',
              "Check site",
              "capPanel",
            )
          : note(
              "Site checks require your verified node, an unlocked profile and permission to manage compute.",
            ) + btn("devices", "Devices and compute", "network")) +
        btn("capPanel", "Sensor capabilities", "layers"),
      "network",
    );
  }
  async function checkPlacement(f, d) {
    const task = cap.tasks.find((id) => cap.packs[id].title === d.taskTitle);
    const site = d.requestedSite.trim();
    const result = await call("capability-plan", { task, site });
    if (!modal.contains(f)) return;
    $("placementResult").innerHTML =
      intro(esc(site + " · " + d.taskTitle)) +
      (result.candidates.length
        ? kv(
            result.candidates.map((v) => info(v.device, "Declared offer · " + time(v.updated))).join(""),
          )
        : note("No matching offers. Processing stays here.")) +
      intro("Declared capacity and cached files only. Runtime and physical performance are untested.") +
      "<details><summary>Required pack</summary>" +
      dump({ workload: result.workload, ref: result.ref, bytes: result.bytes }) +
      "</details>";
  }
  function input(id) {
    const title = id === "manual" ? "External instrument" : sources.find((v) => v.name === id).title;
    const config = cap.settings(R, id);
    const catalog = cap.catalog(id);
    show(
      title,
      note("Device private · Works offline · No additional model for numeric readings") +
        form(
          "capSettings",
          check("Flag readings outside the recent range", "changes", config.changes) +
            intro(
              "Compares each new reading with the previous 5–20 reports. A change alone does not identify its cause.",
            ) +
            select(
              "Rolling report limit per new channel",
              "reports",
              ["30", "120", "300", "600"],
              String(config.reports),
            ) +
            intro(
              "Applies to future series in this chat. Existing histories, saved labels and preview rules stay intact.",
            ) +
            '<input name="adapter" type="hidden" value="' +
            esc(id) +
            '">',
          "Apply settings",
          "capPanel",
        ) +
        "<h3>Optional models</h3>" +
        menu(
          catalog
            .filter((v) => v.model)
            .map((v) =>
              item(
                "packStorage",
                "box",
                v.title,
                v.model + (v.input === "live media" ? " · Open Live to use" : " · Uses summaries"),
              ),
            )
            .join(""),
        ) +
        (id === "mic" || id === "camera" ? liveLink() : "") +
        go(id === "manual" ? "define:manual" : "sensors", "Choose input", "activity"),
      "activity",
    );
  }
  function apply(d) {
    assert(
      (d.adapter === "manual" || sources.some((s) => s.name === d.adapter)) &&
        ["30", "120", "300", "600"].includes(d.reports),
      "Unknown input settings.",
    );
    (R.capabilitySettings ??= {})[d.adapter] = { changes: !!d.changes, reports: Number(d.reports) };
    update();
    return open();
  }
  async function storage() {
    show("Models and storage", '<p id="checkingPacks">Checking browser files…</p>', "hard-drive");
    const token = $("checkingPacks");
    const state = await cap.inventory();
    if (!modal.contains(token)) return;
    const rows = cap.tasks
      .map((id) => {
        const g = state.groups[id],
          pack = cap.packs[id];
        return box(
          '<div class="between wrap"><strong>' +
            pack.title +
            "</strong>" +
            pill(!g.need ? "Ready" : g.used ? "Incomplete" : "Available") +
            "</div>" +
            intro(
              pack.model +
                " · " +
                cap.mb(g.used) +
                " stored" +
                (g.need ? " · " + cap.mb(g.need) + " more to install" : ""),
            ) +
            check("Allow automatic removal", "cache-" + id, state.disposable.includes(id)) +
            '<div class="row wrap">' +
            (g.need ? btn("importCapability:" + id, "Import files", "download") : "") +
            (g.used && state.disposable.includes(id) ? btn("removePack:" + id, "Remove", "trash") : "") +
            "</div>",
        );
      })
      .join("");
    show(
      "Models and storage",
      kv(
        info("Managed files", cap.mb(state.used) + " of " + state.limit + " MB") +
          info("Shared runtime · counted once", cap.mb(state.groups.runtime.used)),
      ) +
        intro(
          "Applies across chats in this browser. Packs stay pinned unless you allow removal. An import or a smaller limit can evict unpinned packs in the order shown. You will need the files again to restore them.",
        ) +
        form(
          "packBudget",
          field(
            "Browser pack limit · MB",
            "packLimitMB",
            state.limit,
            "number",
            'required min="0" max="100000" step="1"',
          ) + rows,
          "Save budget",
          "capPanel",
        ) +
        intro(
          "Storage covers the current model manifest. Chat history and separately installed desktop models are managed independently.",
        ) +
        liveLink() +
        btn("models", "Chat models", "bot"),
      "hard-drive",
      true,
    );
  }
  async function refresh() {
    setReady(await localReady());
    return storage();
  }
  async function budget(d) {
    const disposable = cap.tasks.filter((id) => d["cache-" + id]);
    const limit = Number(d.packLimitMB);
    const state = await cap.inventory();
    const groups = cap.plan(state, null, limit, disposable);
    if (
      groups.length &&
      !confirm(
        "Free these browser files now? " +
          groups.map((id) => cap.packs[id]?.title || "Shared runtime").join(", "),
      )
    )
      return;
    await cap.configure(limit, disposable, groups);
    await refresh();
    tell("Browser budget saved");
  }
  async function remove(id) {
    if (
      !confirm(
        "Remove " + cap.packs[id].title + " from this browser? Your saved observations will remain.",
      )
    )
      return;
    await cap.remove(id);
    return refresh();
  }
  async function files(id) {
    show(cap.packs[id].title, intro("Checking required files…"), "download");
    const dialog = modal.firstElementChild;
    const state = await cap.inventory();
    if (!modal.open || dialog !== modal.firstElementChild) return;
    const needed = state.groups[id].missing;
    const cleanup = cap.plan(state, id, state.limit, state.disposable);
    show(
      cap.packs[id].title,
      form(
        "importCapability",
        intro(
          'Choose the model and runtime files from the <a href="./live/assets.json" target="_blank" rel="noopener">verified file list</a>. Installation never starts a sensor.',
        ) +
          (cleanup.length
            ? note(
                "This import will remove " +
                  cleanup.map((name) => cap.packs[name].title).join(", ") +
                  ".",
              )
            : "") +
          "<details><summary>Files needed · " +
          needed.length +
          "</summary>" +
          kv(
            needed
              .map((v) => info(v.name.split("/").at(-1), v.size.toLocaleString() + " bytes"))
              .join(""),
          ) +
          "</details>" +
          '<input type="hidden" name="task" value="' +
          esc(id) +
          '">' +
          '<input type="file" multiple required name="packFiles" id="packFiles">',
        "Verify and import",
        "packStorage",
      ),
      "download",
    );
  }
  async function load(f, d) {
    assert(navigator.serviceWorker?.controller, "Wait for offline storage to start, then retry.");
    if (d.task === "language")
      assert(!(await packLimit()), "Check available memory and browser storage before importing");
    await cap.importFiles(d.task, [...f.elements.packFiles.files]);
    if (modal.contains(f)) return refresh();
  }
  return {
    open,
    input,
    placement,
    checkPlacement,
    apply,
    storage,
    budget,
    remove,
    files,
    load,
    labelButton,
    labels,
    saveLabel,
    badge,
    annotate: (s, seq) => edit(cap.freeze(R, s, Number(seq))),
    revise: (index) => edit(history()[index]),
  };
})();
