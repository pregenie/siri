"use strict";
// Shared by Workspace and Live. Discovery, acquisition, retention and model use are
// separate decisions. These local executors have no peer or provider transport.
const SiriCapabilities = (() => {
  const packs = {
    speech: { title: "English transcription", model: "Whisper Tiny English", source: "mic" },
    vision: { title: "Text and scenes", model: "MobileViT + Tesseract", source: "camera" },
    language: { title: "Local explanations", model: "SmolLM2 135M", source: "*" },
  };
  const tasks = Object.keys(packs);
  const base = new URL("./assets/", document.currentScript.src).href;
  const key = "siri-models-" + base;
  const policyKey = key + ":policy-1";
  const require = (ok, message) => {
    if (!ok) throw Error(message);
  };
  const mb = (bytes) => (bytes / 1e6).toFixed(1) + " MB";
  function policy() {
    const data = JSON.parse(localStorage.getItem(policyKey) || "{}");
    const limit = data.limit ?? 256;
    require(Number.isSafeInteger(limit) && limit >= 0 && limit <= 100000, "Invalid pack budget.");
    return { limit, disposable: tasks.filter((id) => data.disposable?.includes(id)) };
  }
  // Exclusive mutations across all tabs. Active inference has a shared lease.
  async function locked(mode, fn) {
    if (!navigator.locks) {
      require(mode === "shared", "This browser cannot coordinate model changes across tabs.");
      return fn();
    }
    const outcome = await navigator.locks.request(key, { mode, ifAvailable: true }, async (lock) => {
      if (!lock) return null;
      try {
        return { value: await fn() };
      } catch (error) {
        return { error };
      }
    });
    require(outcome, "A model is busy in this browser. Try again when it finishes.");
    if ("error" in outcome) throw outcome.error;
    return outcome.value;
  }
  function use(task, fn) {
    require(tasks.includes(task), "Unknown model pack.");
    return locked("shared", fn);
  }
  async function inventory() {
    const response = await fetch(new URL("../assets.json", base), { credentials: "omit" });
    require(response.ok, "Model inventory unavailable.");
    const manifest = await response.json();
    const cache = await caches.open(key);
    const files = [];
    for (const [name, spec] of Object.entries(manifest)) {
      require(["runtime", ...tasks].includes(spec.group) &&
        Number.isSafeInteger(spec.size) &&
        spec.size > 0 &&
        /^[a-f0-9]{64}$/.test(spec.sha256) &&
        new URL(name, base).href === base + name, "Invalid model manifest.");
      const hit = await cache.match(base + name);
      files.push({ ...spec, name, present: hit?.headers.get("X-Checksum") === spec.sha256 });
    }
    const sum = (list) => list.reduce((n, f) => n + f.size, 0);
    const groups = {};
    for (const id of ["runtime", ...tasks]) {
      const own = files.filter((f) => f.group === id);
      require(own.length, "Incomplete model manifest.");
      const missing = files.filter((f) => !f.present && [id, "runtime"].includes(f.group));
      groups[id] = { used: sum(own.filter((f) => f.present)), need: sum(missing), missing };
    }
    return { cache, files, groups, used: sum(files.filter((f) => f.present)), ...policy() };
  }
  function plan(state, requested, limit, disposable) {
    let total = state.used + (requested ? state.groups[requested].need : 0);
    const remove = [];
    // Never evict the requested pack, shared runtime of a remaining pack,
    // an unrecognized file, or anything outside the current versioned manifest.
    for (const id of disposable) {
      if (total <= limit * 1e6) break;
      if (id !== requested && state.groups[id].used) {
        total -= state.groups[id].used;
        remove.push(id);
      }
    }
    if (
      !requested &&
      state.groups.runtime.used &&
      (remove.length || total > limit * 1e6) &&
      tasks.every((id) => !state.groups[id].used || remove.includes(id))
    ) {
      total -= state.groups.runtime.used;
      remove.push("runtime");
    }
    require(total <= limit * 1e6, "Pack limit reached. Free more packs or change the budget.");
    return remove;
  }
  async function discard(state, groups) {
    for (const f of state.files) {
      if (f.present && groups.includes(f.group)) await state.cache.delete(base + f.name);
    }
    if (groups.length) localStorage.setItem(key + ":changed", crypto.randomUUID());
  }
  async function configure(limit, disposable, approved) {
    require(Number.isSafeInteger(limit) && limit >= 0 && limit <= 100000, "Invalid pack budget.");
    return locked("exclusive", async () => {
      const state = await inventory();
      const selected = tasks.filter((id) => disposable.includes(id));
      const groups = plan(state, null, limit, selected);
      require(!groups.length ||
        JSON.stringify(groups) ===
          JSON.stringify(approved), "Files changed. Review the current storage plan.");
      await discard(state, groups);
      localStorage.setItem(policyKey, JSON.stringify({ limit, disposable: selected }));
      return groups;
    });
  }
  function remove(id) {
    return locked("exclusive", async () => {
      const state = await inventory();
      require(tasks.includes(id) && state.disposable.includes(id), "Unpin this pack first.");
      const groups = [id];
      if (tasks.every((t) => t === id || !state.groups[t].used)) groups.push("runtime");
      await discard(state, groups);
    });
  }
  async function install(task, prepare) {
    require(tasks.includes(task), "Unknown model pack.");
    return locked("exclusive", async () => {
      const state = await inventory();
      const group = state.groups[task];
      if (!group.need) return;
      const groups = plan(state, task, state.limit, state.disposable);
      const free = await navigator.storage?.estimate?.().catch(() => null);
      const reclaimed = groups.reduce((n, id) => n + state.groups[id].used, 0);
      if (free && Number.isFinite(free.quota - free.usage))
        require(free.quota - free.usage + reclaimed >=
          group.need * 1.25, "Insufficient free browser storage, including temporary space.");
      const write = await prepare(group.missing, state.cache);
      await discard(state, groups);
      await write();
      localStorage.setItem(key + ":changed", crypto.randomUUID());
    });
  }
  // The starter files travel with Sifris. Only the same origin can serve these
  // immutable chunks. The existing capacity, user limits and digest checks apply.
  async function starterFile(file, signal, progress) {
    const chunk = 8 * 1024 * 1024;
    const data = new Uint8Array(file.size);
    for (let offset = 0; offset < data.length; offset += chunk) {
      const name = file.sha256 + "." + offset / chunk + ".bin";
      const response = await fetch(new URL("../../downloads/core/" + name, base), {
        mode:"same-origin", credentials:"omit", redirect:"error", cache:"no-store", signal
      });
      const size = Math.min(chunk, data.length - offset);
      require(response.status === 200 && response.body,
        "The starter download is unavailable. Try again or use the guide.");
      // Pages may gzip a chunk. Content-Length then counts compressed bytes.
      // Bound the decoded stream before checking the whole file's SHA-256.
      const reader = response.body.getReader();
      let received = 0;
      try {
        while (true) {
          const {done, value} = await reader.read();
          if (done) break;
          if (received + value.length > size) {
            await reader.cancel();
            throw Error("The starter file exceeds the expected size.");
          }
          data.set(value, offset + received);
          received += value.length;
        }
      } finally {
        reader.releaseLock();
      }
      require(received === size, "The starter file is incomplete.");
      progress(size);
    }
    return data.buffer;
  }
  function importFiles(task, selection, starter) {
    return install(task, async (missing, cache) => {
      const pending = [];
      for (const file of missing) {
        let bytes;
        if (starter) {
          require(task === "language" && file.size <= 160000000, "Unexpected starter file.");
          bytes = await starterFile(file, starter.signal, starter.progress);
        } else {
          const source = selection.find(
            (f) => f.name === file.name.split("/").at(-1) && f.size === file.size,
          );
          require(source, "Missing or wrong size · " + file.name);
          bytes = await source.arrayBuffer();
        }
        const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
        require(Array.from(digest, (b) => b.toString(16).padStart(2, "0")).join("") ===
          file.sha256, "Incorrect file digest · " + file.name);
        if (starter?.signal.aborted) throw Error("Setup stopped.");
        pending.push([file, bytes]);
      }
      return async () => {
        for (const [f, bytes] of pending) {
          const type = f.name.endsWith("js")
            ? "text/javascript"
            : f.name.endsWith("wasm")
              ? "application/wasm"
              : f.name.endsWith("json")
                ? "application/json"
                : "application/octet-stream";
          await cache.put(
            base + f.name,
            new Response(bytes, {
              headers: {
                "X-Checksum": f.sha256,
                "Content-Type": type,
                "Content-Length": String(f.size),
              },
            }),
          );
        }
      };
    });
  }
  function changed(callback) {
    window.addEventListener("storage", (e) => {
      if (e.key === key + ":changed") callback();
    });
  }

  // Every hardware adapter and manual instrument has the same scalar capabilities.
  // An RMS report cannot be used in place of waveform or pixel data.
  function catalog(adapter) {
    return [
      { id: "measure", title: "Readings", input: "scalar", location: "device" },
      { id: "changes", title: "Change detection", input: "scalar", location: "device" },
      { id: "labels", title: "Event labels", input: "retained", location: "device" },
      ...tasks
        .filter((id) => ["*", adapter].includes(packs[id].source))
        .map((id) => ({
          id,
          ...packs[id],
          input: id === "language" ? "summary" : "live media",
          location: "device",
          dependencies: ["runtime", id],
        })),
    ];
  }
  function settings(room, adapter) {
    return room.capabilitySettings?.[adapter] ?? { changes: true, reports: 600 };
  }
  function trend(samples, index) {
    if (index < 5) return null;
    const x = samples[index];
    const prior = samples.slice(Math.max(0, index - 20), index);
    if (
      prior.some(
        (v, j) =>
          !Number.isFinite(v.value) || v.at > x.at || v.sequence !== x.sequence - prior.length + j,
      )
    )
      return null;
    const values = prior.map((v) => v.value);
    const low = Math.min(...values),
      high = Math.max(...values);
    const margin = (high - low) / 2;
    const direction = x.value > high + margin ? "Above" : x.value < low - margin ? "Below" : "";
    return direction ? { direction, low, high, count: prior.length } : null;
  }
  function eligible(s) {
    return s.retain === "Private history" && !["location", "replay"].includes(s.adapter);
  }
  function freeze(room, sensor, seq) {
    require(sensor && eligible(sensor), "Only retained observations can be labeled.");
    const index = sensor.samples.findIndex((x) => x.sequence === seq);
    require(index >= 0, "This observation has left the history window.");
    const sample = sensor.samples[index];
    const readings = [
      sensor,
      ...room.sensors.filter(
        (s) =>
          s !== sensor && eligible(s) && sensor.systemId && sensor.systemId === s.systemId && !s.closed,
      ),
    ];
    const evidence = [];
    for (const s of readings) {
      const x =
        s === sensor ? sample : s.samples.findLast((v) => v.at <= sample.at && sample.at - v.at <= 1000);
      if (!x) continue;
      evidence.push({
        binding: s.id,
        session: s.session,
        name: s.name,
        source: s.adapter,
        unit: s.unit,
        instrument: s.instrument,
        site: s.site,
        channel: s.channel,
        origin: s.origin,
        calibration: s.calibration,
        method: s.method,
        clockToleranceMs: Number(s.tolerance) || 0,
        sample: { ...x },
      });
      if (evidence.length === 16) break;
    }
    return {
      id: sensor.id + ":" + seq,
      system: sensor.system,
      systemId: sensor.systemId,
      evidence,
      change: settings(room, sensor.adapter).changes ? trend(sensor.samples, index) : null,
    };
  }
  function annotate(event, text, certainty, author, at = Date.now()) {
    const label = text.trim();
    require(label && label.length <= 160, "Enter a description of 1–160 characters.");
    require(["Observed", "Unsure", "Retracted"].includes(certainty), "Unknown label type.");
    const revisions = event.revisions || [];
    require(revisions.length < 100, "This event has reached its revision limit.");
    return { ...event, revisions: [...revisions, { label, certainty, author, at }] };
  }
  // Compare an earlier human report against a later one without showing the user
  // the predicted label first. Only use prior, separate sessions of this instrument.
  function prior(events, event) {
    const signature = (e) => {
      const x = e.evidence[0];
      return JSON.stringify([
        e.systemId,
        x.source,
        x.name,
        x.channel,
        x.instrument,
        x.site,
        x.unit,
        x.method,
        x.calibration,
      ]);
    };
    const target = event.evidence[0];
    const history = events.filter(
      (e) =>
        e.id !== event.id &&
        signature(e) === signature(event) &&
        e.evidence[0].session !== target.session &&
        e.revisions.at(-1).certainty === "Observed" &&
        e.revisions.at(-1).at < target.sample.at,
    );
    const votes = (list) => {
      const groups = new Map();
      for (const e of list) {
        const label = e.revisions.at(-1).label.toLowerCase();
        if (!groups.has(label)) groups.set(label, new Set());
        groups.get(label).add(e.evidence[0].session);
      }
      const top = [...groups].sort((a, b) => b[1].size - a[1].size);
      return top.length && top[0][1].size >= 2 && top[0][1].size > (top[1]?.[1].size || 0)
        ? top[0][0]
        : null;
    };
    if (!event.change) return null;
    const matched = votes(history.filter((e) => e.change?.direction === event.change.direction));
    const baseline = votes(history);
    return matched && baseline ? { matched, baseline } : null;
  }
  function evaluation(events) {
    const usable = events.filter((e) => e.revisions.at(-1).certainty === "Observed" && e.change);
    let scored = 0,
      matches = 0,
      baseline = 0;
    for (const e of usable) {
      const prediction = prior(events, e);
      if (!prediction) continue;
      const answer = e.revisions.at(-1).label.toLowerCase();
      scored++;
      matches += Number(prediction.matched === answer);
      baseline += Number(prediction.baseline === answer);
    }
    return { scored, matches, baseline, withheld: usable.length - scored };
  }
  return {
    packs,
    tasks,
    inventory,
    plan,
    configure,
    remove,
    importFiles,
    install,
    use,
    changed,
    catalog,
    settings,
    trend,
    freeze,
    annotate,
    eligible,
    evaluation,
    mb,
  };
})();
