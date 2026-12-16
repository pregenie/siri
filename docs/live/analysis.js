// Local, inspectable evidence rules. No I/O, storage, account, or model dependencies.
"use strict";
const SiriAnalysis = (() => {
  const last = (s) => s.samples.at(-1);
  const units = new Map([
    ["m/s", 1],
    ["km/h", 1 / 3.6],
    ["kph", 1 / 3.6],
    ["mph", 0.44704],
  ]);
  const hint = (s) => (s.channel || s.name).trim().toLowerCase().replace(/[_-]/g, " ");
  function role(s) {
    if (s.role && s.role !== "Automatic") return s.role;
    if (["acceleration", "linear"].includes(s.adapter)) return "Acceleration";
    const key = hint(s);
    if (/^(vehicle |gps )?speed$/.test(key)) return "Speed";
    if (/^(gear (in )?park|in park|gear p)$/.test(key)) return "Gear in park";
    if (/^ignition( on)?$/.test(key)) return "Ignition on";
    if (key === "parking brake") return "Parking brake";
    return "Other";
  }
  const roles = [
    "Automatic",
    "Speed",
    "Acceleration",
    "Gear in park",
    "Ignition on",
    "Parking brake",
    "Other",
  ];
  const speed = (s, x) =>
    Math.max(Math.abs(x.value), Math.abs(x.max ?? 0), Math.abs(x.min ?? 0)) *
    units.get(s.unit.toLowerCase());
  const resetsStop = (s, x) => !(speed(s, x) <= 0.3);
  function state(channels, system, now) {
    const vehicle = system?.kind === "Vehicle";
    const active = channels.filter(
      (s) =>
        (!system?.id || s.systemId === system.id) &&
        s.adapter !== "replay" &&
        !s.closed &&
        last(s) &&
        Number.isFinite(last(s).value) &&
        (!s.until || s.until > now) &&
        !s.status?.match(/Stopped|Disconnected|Expired|Unavailable/) &&
        s.calibration !== "Expired" &&
        last(s).at <= now &&
        last(s).at >= now - 15000,
    );
    const details = [],
      result = (label, reason) => ({ label, reason: [...details, reason].join(" ") });
    if (channels.length > active.length)
      details.push(`${channels.length - active.length} inactive, expired or older than 15 s excluded.`);
    if (active.some((s) => !s.calibration || s.calibration === "Unknown"))
      details.push("Calibration unverified.");
    const acceleration = active.filter(
      (s) => role(s) === "Acceleration" && ["m/s²", "m/s2"].includes(s.unit),
    );
    const windows = acceleration
      .map((s) => s.samples.filter((x) => x.at >= now - 8000 && x.at <= now))
      .filter((w) => w.length);
    const movement = windows.some(
      (w) =>
        Math.max(...w.map((x) => x.max ?? x.value)) - Math.min(...w.map((x) => x.min ?? x.value)) > 0.65,
    );
    const calm = !movement && windows.some((w) => w.length >= 4 && w.at(-1).at - w[0].at >= 3000);
    if (movement || calm) details.push(movement ? "Device motion detected." : "Device appears still.");
    if (!vehicle) {
      if (movement || calm)
        return result(
          movement ? "Device moving" : "Device still",
          "Acceleration alone cannot determine travel speed.",
        );
      if (!active.length) return result("Unknown", "Waiting for recent readings.");
      const changed = active.filter(
        (s) => s.samples.length > 1 && last(s).value !== s.samples.at(-2).value,
      );
      return result(
        changed.length ? "Changing" : "Observing",
        changed.length
          ? changed.map((s) => s.name).join(", ") + " changed since the previous report."
          : "No change established yet.",
      );
    }
    const speeds = active.filter((s) => role(s) === "Speed" && units.has(s.unit.toLowerCase()));
    if (active.some((s) => role(s) === "Speed" && !speeds.includes(s)))
      return result("Speed units uncertain", "Use m/s, km/h or mph for all speed signals.");
    if (speeds.some((s) => now - last(s).at > 5000))
      return result("Vehicle state unknown", "Speed reporting paused. Waiting for fresh readings.");
    const moving = speeds.some((s) => speed(s, last(s)) >= 1);
    const stopped = speeds.some((s) => speed(s, last(s)) <= 0.3);
    const flag = (name, value) => active.some((s) => role(s) === name && last(s).value === value);
    const park = flag("Gear in park", 1),
      off = flag("Ignition on", 0),
      brake = flag("Parking brake", 1);
    if (park) details.push("Gear in park.");
    if (off) details.push("Ignition off.");
    if (brake) details.push("Parking brake set.");
    if (
      active.some(
        (s) =>
          ["Gear in park", "Ignition on", "Parking brake"].includes(role(s)) &&
          ![0, 1].includes(last(s).value),
      )
    )
      return result("Invalid signal", "Use 0 or 1 for gear, ignition and brake signals.");
    if (
      (moving && (park || stopped || brake)) ||
      ["Gear in park", "Ignition on", "Parking brake"].some((name) => flag(name, 0) && flag(name, 1))
    )
      return result("Conflicting signals", "Check speed, units, sensor placement and report times.");
    if (moving) return result("Moving", "Recent speed is at least 1 m/s.");
    const mark = system.mark;
    const reset = mark && speeds.some((s) => s.samples.some((x) => x.at >= mark.at && speed(s, x) > 0.3));
    if (
      mark &&
      !reset &&
      !movement &&
      !(mark.label === "Moving" && stopped) &&
      now >= mark.at &&
      now - mark.at <= 60000
    )
      return result(
        mark.label + " · reported",
        "Manually recorded for this vehicle. Valid for up to one minute.",
      );
    if (!speeds.length)
      return result(
        "Vehicle state unknown",
        "Add speed in m/s, km/h or mph. A still device may be travelling.",
      );
    if (speeds.some((s) => speed(s, last(s)) > 0.3))
      return result("Slow or uncertain", "Speed is near the stop threshold.");
    const seconds = Math.min(
      ...speeds.map((s) => {
        let begin = last(s).at;
        for (let i = s.samples.length - 2; i >= 0; i--) {
          const x = s.samples[i];
          if (speed(s, x) > 0.3 || begin - x.at > 5000 || begin < x.at) break;
          begin = x.at;
        }
        return Math.floor((last(s).at - begin) / 1000);
      }),
    );
    details.push(`Speed at or below 0.3 m/s for ${seconds} s of continuous reports.`);
    if (seconds >= 30 && (park || (off && brake)) && !movement)
      return result(
        "Likely parked",
        "Sustained stop with supporting vehicle signals. Confirm if correct.",
      );
    return result(
      seconds < 30 ? "Temporary stop" : "Stopped · parking uncertain",
      "A traffic light can cause a long stop. Check sustained speed, gear or ignition and brake.",
    );
  }

  const tokens = (text) =>
    [...new Set(text.toLowerCase().match(/[\p{L}\p{N}]{2,}/gu) || [])].filter(
      (t) =>
        !/^([a-z]|to|an|in|it|of|is|on|my|do|or|and|the|this|what|for|how|which|show|give|please|me|with|from|are|was|did|have|about|does|that|total|sum|calculate|add|up|amount|combined|altogether|rows|all|can|you|tell|please|find|value|there|line|file|document|attached|review|summarize|summary|these|readings?|system)$/.test(
          t,
        ),
    );
  const matchName = (question, name) =>
    !!name && (" " + normalize(question) + " ").includes(" " + normalize(name) + " ");
  const normalize = (x) =>
    x
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]+/gu, " ")
      .trim();
  // Rank bounded passages across the complete file, retaining exact original line numbers.
  function passages(file, question) {
    const terms = tokens(question).slice(0, 32);
    const rows = [],
      lines = file.text.split(/\r\n?|\n/);
    const sum = /\b(total|sum|add up|combined|altogether)\b/i.test(question);
    const aggregate = [];
    let count = 0,
      overflow = false;
    function keep(row) {
      if (rows.length >= 5 && row.score <= rows.at(-1).score) return;
      rows.push(row);
      rows.sort((a, b) => b.score - a.score);
      if (rows.length > 5) rows.pop();
    }
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line) continue;
      count++;
      if (sum && line.length < 500) {
        const m = line.match(
          /^["']?([^\d",:]+?)["']?\s*(?:[:,=]|\s)\s*(?:([\u0024€\u00a3])\s*)?(-?\d+(?:\.\d{1,6})?)\s*([a-zA-Z%]*)[,}]?$/,
        );
        if (m) {
          if (aggregate.length < 2000)
            aggregate.push({
              name: m[1],
              value: Number(m[3]),
              unit: m[2] || m[4],
              line: i + 1,
              quote: line,
            });
          else overflow = true;
        }
      }
      for (let j = 0; j < line.length; j += 450) {
        const quote = line.slice(j, j + 500),
          lower = quote.toLowerCase();
        const score = terms.filter((t) => lower.includes(t)).length;
        keep({ quote, line: i + 1, score });
        if (j + 500 >= line.length) break;
      }
    }
    const refs = rows.map((row) => ({ kind: "Reported", name: file.name, digest: file.digest, ...row }));
    const subtotal = typeof Inquiry !== "undefined" && Inquiry.column(file,question);
    if (subtotal) {
      refs.unshift(subtotal);
      return {refs,count};
    }
    const selected = aggregate.filter((a) => tokens(a.name).some((t) => terms.includes(t)));
    const data = selected.length
      ? selected
      : terms.some((t) => !tokens(file.name).includes(t))
        ? []
        : aggregate;
    if (
      !overflow &&
      data.length >= 2 &&
      !data.some((a) => /\b(sub[- ]?total|grand total|total|balance)\b/i.test(a.name.trim())) &&
      data.every((a) => a.unit === data[0].unit) &&
      data.every((a) => Number.isSafeInteger(Math.round(a.value * 1e6))) &&
      data.reduce((n, a) => n + Math.abs(Math.round(a.value * 1e6)), 0) < Number.MAX_SAFE_INTEGER
    ) {
      const total = data.reduce((n, a) => n + Math.round(a.value * 1e6), 0) / 1e6;
      const unit = data[0].unit;
      const display = (value) =>
        ["$", "€", "£"].includes(unit)
          ? unit +
            value.toLocaleString("en-US", {
              minimumFractionDigits: 2,
              maximumFractionDigits: 6,
              useGrouping: false,
            })
          : (value + " " + unit).trim();
      refs.unshift({
        kind: "Calculated",
        name: file.name,
        digest: file.digest,
        line: data[0].line,
        lines: data.map((a) => a.line),
        total, unit, subject:data[0].name, period:"period unknown",
        quote:
          `Subtotal of ${data.length} matching rows · ${display(total)}` +
          (data.length <= 8 ? " (" + data.map((a) => display(a.value)).join(" + ") + ")" : "")+" · period unknown",
      });
    }
    return { refs, count };
  }
  function selectSources(room, question, options = {}) {
    const terms = tokens(question);
    const compare = /\b(compare|versus|vs|contrast|both|difference between)\b/i.test(question);
    const pending = room.pending || [];
    const sources = [...new Map([...room.files, ...pending].map((f) => [f.digest, f])).values()].filter(
      (f) => f.text,
    );
    const namedFiles = sources.filter((f) => matchName(question, f.name));
    const namedSystems = room.systems.filter((s) => matchName(question, s.name));
    const documentQuery =
      /\b(files?|documents?|attachments?|attached|csv|spreadsheet|report|invoice|lines?|paragraphs?)\b/i.test(
        question,
      );
    const sensorQuery =
      /\b(sensor[s]?|readings?|channels?|system[s]?|vehicle|parked|parking|moving|stopped|speed|signals?|measurements?|changed|trend)\b/i.test(
        question,
      );
    const match = (s) => tokens(s.name).some((t) => terms.includes(t));
    const all = room.sensors.filter(
      (s) => !s.closed && last(s) && (options.preview || s.retain !== "Erase on stop"),
    );
    const matches = all.filter(match);
    const explicit = options.group || namedSystems.length || (sensorQuery && !documentQuery);
    const files =
      !options.group &&
      (pending.length || namedFiles.length || documentQuery || (!explicit && !matches.length))
        ? namedFiles.length
          ? namedFiles
          : pending.length
            ? pending
            : sources
        : [];
    const docs = [];
    for (const f of files) {
      const { refs } = passages(f, question);
      const targeted = pending.includes(f) || namedFiles.includes(f) || documentQuery;
      const relevant = refs.filter((r) => r.score > 0 || r.kind === "Calculated");
      if (!targeted && !relevant.some((r) => r.score >= Math.min(2, terms.length) && r.score > 0))
        continue;
      docs.push(...(relevant.length ? relevant : refs));
    }
    if (!compare && new Set(docs.map((r) => r.digest)).size > 1)
      return {
        docs: [],
        inputs: [],
        clarify: "Name one file, or say “compare” to review multiple files.",
      };
    if (docs.length && !(compare && explicit)) return { docs, inputs: [] };
    if (!options.group && !namedSystems.length && !matches.length && !sensorQuery && question)
      return { docs, inputs: [] };
    let groups = options.group ? [options.group] : namedSystems.map((s) => s.id);
    if (!groups.length && room.focusSystem && !compare) groups = [room.focusSystem];
    const key = (s) => s.systemId || "free";
    let inputs = groups.length ? all.filter((s) => groups.includes(key(s))) : all;
    if (!groups.length && matches.length && !compare) inputs = matches;
    if (!compare && new Set(inputs.map(key)).size > 1)
      return {
        docs: [],
        inputs: [],
        clarify:
          "Choose a system in Monitor or name one in your question. Say “compare” to use more than one.",
      };
    if (!options.group && !sensorQuery && !namedSystems.length && question) inputs = inputs.filter(match);
    return { docs, inputs };
  }

  function contextFor(refs, limit = 4000) {
    // Budget across sources so a long passage cannot crowd out a second system.
    const rows = refs.map(
      (r, j) =>
        "[" +
        (j + 1) +
        "] " +
        (r.system ? r.system + " / " : "") +
        r.name +
        (r.line ? " line " + r.line : "") +
        " · " +
        r.kind +
        " · " +
        r.quote +
        (r.calibration ? " · calibration " + r.calibration : "") +
        (r.change ? " · change " + r.change : ""),
    );
    if (!rows.length) return "";
    const share = Math.floor(limit / rows.length) - 1;
    if (share < 64) throw Error("Choose fewer channels or files for a single answer.");
    return rows.map((x) => (x.length > share ? x.slice(0, share - 1) + "…" : x)).join("\n");
  }
  function scopeOf(refs) {
    return JSON.stringify([...new Set(refs.map((r) => r.digest || r.systemId || r.binding))].sort());
  }
  function recent(room, refs) {
    if (room.memory === false) return [];
    const key = scopeOf(refs);
    return room.logs
      .slice(room.memoryStart || 0)
      .filter(
        (l) =>
          l.localAnswer && !l.usedLesson && !l.disagreement &&
          !l.pending &&
          scopeOf(l.refs) === key &&
          l.parts.some((p) => p.kind === "Interpretation" && p.model),
      )
      .slice(-4)
      .map((l) => ({
        question: l.question.slice(0, 500),
        answer: l.parts.find((p) => p.kind === "Interpretation" && p.model).text.slice(0, 700),
      }));
  }
  return {
    state,
    resetsStop,
    role,
    roles,
    tokens,
    matchName,
    passages,
    selectSources,
    contextFor,
    recent,
    scopeOf,
  };
})();
