"use strict";
// Pure checks shared by the answer, plan review, and correction workflow.
const Inquiry = (() => {
  const number = (v) => v != null && String(v).trim() !== "" && Number.isFinite(Number(v));
  const round = (n) => Number(n.toFixed(6));
  const normalized = (s) =>
    String(s || "")
      .trim()
      .toLowerCase()
      .replace(/\s+/g, " ");
  function csv(line, sep) {
    const values = [];
    let part = "",
      quoted = false;
    for (let j = 0; j < line.length; j++) {
      const c = line[j];
      if (c === '"') {
        if (quoted && line[j + 1] === '"') {
          part += '"';
          j++;
        } else quoted = !quoted;
      } else if (!quoted && c === sep) {
        values.push(part.trim());
        part = "";
      } else part += c;
    }
    if (quoted) return [];
    return [...values, part.trim()];
  }
  // Accept a column only if the question identifies it, and every selected row is usable.
  function column(file, question) {
    if (!/\b(sum|total|altogether|combined|add up)\b/i.test(question)) return null;
    const lines = file.text.split(/\r\n?|\n/);
    if (lines.length > 10001 || lines.some((l) => l.length > 4096)) return null;
    const book = /\.xlsx?$/i.test(file.name);
    const sheet = lines[0].split(" · ")[0];
    const sep = /\.tsv$/i.test(file.name) ? "\t" : ",";
    function split(line) {
      if (!book) return csv(line, sep);
      const [title, cells] = line.split(" · ");
      if (title !== sheet || !cells) return [];
      const out = [];
      for (const cell of cells.split(" | ")) {
        const match = cell.match(/^([A-Z]{1,2})\d+=(.*)$/);
        if (!match) return [];
        const col = [...match[1]].reduce((n, c) => n * 26 + c.charCodeAt(0) - 64, 0);
        out[col - 1] = match[2];
      }
      return out;
    }
    const header = split(lines[0]);
    const candidates = [];
    header.forEach((h, i) => {
      const m = h.match(/^(.+?)(?:\s*[\[(]([A-Za-z%/]+)[\])]|[_ ](mg|g|kg|mL|L|kcal|kJ|oz|lb|%))?$/i);
      if (
        m &&
        m[1].length >= 2 &&
        normalized(question).includes(normalized(m[1])) &&
        !/^(date|time|day|food|name|unit)$/i.test(m[1])
      )
        candidates.push({ i, name: m[1], unit: m[2] || m[3] || "" });
    });
    if (candidates.length !== 1) return null;
    const { i, name, unit } = candidates[0];
    const dates = question.match(/\b\d{4}-\d\d-\d\d\b/g) || [];
    const dateIndex = header.findIndex((h) => /^(date|day)$/i.test(h));
    const unitIndex = header.findIndex((h) => /^units?$/i.test(h));
    if (dates.length > 1 || (dates.length && dateIndex < 0)) return null;
    const entries = [],
      days = new Set();
    for (let j = 1; j < lines.length; j++) {
      const line = lines[j].trim();
      if (!line) continue;
      const row = split(line);
      if (row.length !== header.length || /\b(subtotal|total|balance)\b/i.test(line)) return null;
      const day = row[dateIndex];
      if (dateIndex >= 0 && !day) return null;
      if (dates.length && day !== dates[0]) continue;
      if (day) days.add(day);
      const m = row[i]?.match(/^(-?\d+(?:\.\d{1,6})?)\s*([a-zA-Z%/]*)$/);
      if (!m) return null;
      const u = m[2] || row[unitIndex] || unit;
      if (
        (unit && unit !== u) ||
        (unitIndex >= 0 && u !== row[unitIndex]) ||
        (entries.length && entries[0].unit !== u)
      )
        return null;
      entries.push({ value: +m[1], unit: u, line: j + 1 });
    }
    if (!entries.length) return null;
    const scope = days.size
      ? Array.from(days).slice(0, 8).join(", ") +
        (days.size > 8 ? " and " + (days.size - 8) + " more dates" : "")
      : "period unknown";
    return computed(file, name, entries, scope);
  }
  function computed(file, name, entries, scope) {
    if (entries.reduce((a, e) => a + Math.abs(Math.round(1e6 * e.value)), 0) > Number.MAX_SAFE_INTEGER)
      return null;
    const total = entries.reduce((a, e) => a + Math.round(1e6 * e.value), 0) / 1e6;
    const unit = entries[0].unit;
    return {
      kind: "Calculated",
      name: file.name,
      digest: file.digest,
      line: entries[0].line,
      lines: entries.map((e) => e.line),
      total,
      unit,
      subject: name,
      period: scope,
      quote:
        name +
        " · " +
        scope +
        " · " +
        (entries.length <= 12
          ? entries.map((e) => e.value).join(" + ")
          : "Sum of " + entries.length + " rows") +
        " = " +
        total +
        " " +
        (unit || "(unit unknown)") +
        ". File subtotal only. Check coverage.",
    };
  }
  function urlKey(s) {
    try {
      const u = new URL(s);
      for (const k of [...u.searchParams.keys()])
        if (/^utm_|^(gclid|fbclid)$/i.test(k)) u.searchParams.delete(k);
      return u.hostname.replace(/^www\./, "") + u.pathname.replace(/\/$/, "") + u.search;
    } catch {
      return normalized(s);
    }
  }
  const doi = (s) =>
    s.match(/\b10\.\d{4,9}\/[-._;()/:a-z0-9]+/gi)?.map((v) => normalized(v).replace(/[.)]+$/, "")) || [];
  function compare(sources) {
    const out = [];
    const parsed = sources.map((s) => {
      const content = normalized(s.text);
      const keys = [urlKey(s.original), urlKey(s.url), ...doi((s.original || "") + " " + content)].filter(
        Boolean,
      );
      const claims = new Map();
      for (const line of s.text.split(/\n|[.!?]\s+/).slice(0, 200)) {
        const m = line
          .trim()
          .match(
            /^([a-zA-Z ,()-]{2,70}?)\s*(?:[=:]| is | was | of | )\s*(-?\d+(?:\.\d+)?)\s*([a-zA-Z%/]+)(?:\.|$)/,
          );
        if (m) claims.set(normalized(m[1]) + " · " + m[3], Number(m[2]));
        const b = line.trim().match(/^(.{2,70}?) (increased|decreased|rose|fell|did not change)\.?$/i);
        if (b) claims.set(normalized(b[1]), normalized(b[2]));
      }
      return { keys, content, claims, host: urlKey(s.url).split("/")[0] };
    });
    parsed.forEach((a, i) => {
      const source = sources[i],
        when = Date.parse(source.published);
      if (!Number.isFinite(when))
        out.push("Source " + (i + 1) + " has no usable publication date. Check the original.");
      else if (when > Date.now() + 86400000)
        out.push("Source " + (i + 1) + " has a future date. Confirm publication.");
      for (let j = 0; j < i; j++) {
        const b = parsed[j],
          label = "Sources " + (j + 1) + " and " + (i + 1);
        const shared = a.keys.find((k) => b.keys.includes(k));
        const copy = a.content.length > 15 && a.content === b.content;
        out.push(
          label +
            (shared || copy
              ? " share " + (shared || "identical text") + ". Count once pending provenance review."
              : a.host === b.host
                ? " share a publisher. Verify independent origins."
                : " have distinct hosts. Verify underlying samples and methods before assuming independence."),
        );
        if ((source.kind === "food" || sources[j].kind === "food") && source.url !== sources[j].url) {
          out.push(label + " describe different records. Match food, preparation and nutrient basis before comparing values.");
          continue;
        }
        for (const [key, v] of a.claims) {
          if (b.claims.has(key) && b.claims.get(key) !== v)
            out.push(
              label +
                " disagree on " +
                key +
                " (" +
                b.claims.get(key) +
                " vs " +
                v +
                "). Check time period, population, unit basis and method. Unresolved.",
            );
        }
      }
    });
    return out;
  }
  function due(p, room, now = Date.now()) {
    if (p.state !== "Active") return "";
    if (p.flag) return p.flag;
    if (p.watch && room.files.some((f) => !p.seen.includes(f.digest))) return "New evidence in this chat";
    if (
      p.binding &&
      room.sensors.some(
        (s) => s.id === p.binding && s.retain !== "Erase on stop" && s.samples.at(-1)?.at > p.checked,
      )
    )
      return "New reading";
    if (p.steps.some((s) => !s.done && s.by <= now)) return "Action due";
    if (p.next <= now) return "Check-in due";
    if (
      p.selected != null &&
      p.horizon != null && p.horizon <= now &&
      !p.reviews?.some((r) => r.observed >= p.horizon && r.verified)
    )
      return "Prediction due";
    return "";
  }
  function progress(p, value) {
    if (![value, p.start, p.target].every(number)) return "Missing measurement or target.";
    const delta = round(+value - p.start),
      gap = round(p.target - value);
    const gain = round((p.target - p.start) * delta);
    const met = +p.target === +p.start ? gap === 0 : +p.target > +p.start ? gap <= 0 : gap >= 0;
    return (
      "From " +
      p.start +
      " to " +
      value +
      " " +
      p.unit +
      " · change " +
      delta +
      " · target " +
      p.target +
      " · " +
      (met
        ? "target reached"
        : "gap " + Math.abs(gap) + " " + p.unit + (gain < 0 ? " · moved away from target" : ""))
    );
  }
  function rank(p) {
    return p.options
      .map((o, index) => {
        const margin = Math.sign(p.target - p.start) || 1;
        const gap =
          p.target === p.start
            ? Math.abs(o.expected - p.target)
            : Math.max(0, margin * (p.target - o.expected));
        const fits = (p.budget == null || p.budget === "" || o.cost <= p.budget) && o.meets && o.test?.verdict !== "Refuted";
        const verified = o.test?.verdict === "Supported";
        return { ...o, index, fits, verified, gap: round(gap) };
      })
      .sort(
        (a, b) =>
          Number(b.fits) - Number(a.fits) ||
          Number(b.verified) - Number(a.verified) ||
          a.gap - b.gap ||
          a.cost - b.cost,
      );
  }
  // The tested assertion is the numeric result in the identified record, never its cause.
  function validate(actual, expected, unit, source) {
    if (
      !source ||
      !number(actual) ||
      !number(expected) ||
      !unit ||
      source.unit !== unit ||
      !number(source.total) ||
      round(+actual) !== round(+source.total)
    )
      return "Unresolved";
    return round(+actual) === round(+expected) ? "Supported" : "Refuted";
  }
  function audit(text, refs) {
    const flags = [];
    if (!refs.length)
      flags.push(
        "No cited records. Supply an independent source or a test before relying on factual claims.",
      );
    const corpus = refs.map((r) => r.quote).join(" ");
    const amounts = (s) =>
      [...s.matchAll(/-?\d+(?:\.\d+)?\s*(?:mg|kg|kcal|g|ml|mm|cm|mph|psi|hours?|days?|%)(?![a-z])/gi)].map(
        (m) => m[0].replace(/\s/g, ""),
      );
    const available = new Set(amounts(corpus));
    for (const amount of new Set(amounts(text)))
      if (!available.has(amount))
        flags.push("Untraced quantity " + amount + ". Show the inputs and calculation.");
    for (const m of text.matchAll(/\[(\d+)\]/g))
      if (!refs[Number(m[1]) - 1]) flags.push("No matching source for " + m[0] + ". Check attribution.");
    if (/\b(always|guarantee[ds]?|proves?|caused by|certainly)\b/i.test(text))
      flags.push("Check the scope and alternative explanations for strong claims.");
    return flags.slice(0, 6);
  }

  // Recompute from the selected, numbered rows, not the model answer. Keep a replayable
  // disagreement record so a later correction is scoped to the same document and question.
  function checkedAnswer(text, refs) {
    const totals = refs.filter((r) => r.kind === "Calculated" && number(r.total) && r.lines?.length);
    if (totals.length !== 1 || !/\b(sum|total|combined|altogether|adds? up|subtotal)\b/i.test(text))
      return null;
    const ref = totals[0];
    const amounts = [...text.matchAll(/([$€£]?)\s*(-?\d+(?:\.\d+)?)\s*([a-zA-Z%]*)/g)]
      .map((m) => ({ value: Number(m[2]), unit: m[1] || m[3] }))
      .filter((x) => !ref.unit || !x.unit || x.unit === ref.unit);
    if (!amounts.length || amounts.some((v) => v.value === ref.total)) return null;
    const location =
      ref.name + " · lines " + ref.lines.slice(0, 16).join(", ") + (ref.lines.length > 16 ? "…" : "");
    const first = refs.find(
      (r) => r.digest === ref.digest && r.line === ref.lines[0] && r.kind === "Reported",
    );
    const oneRow = first && amounts.some((x) => first.quote.includes(String(x.value)));
    return {
      answer: location + " · " + ref.quote + ". Check whether the recorded period is complete.",
      original: text,
      reason: oneRow
        ? "The proposed total matches one entry and omits other matching rows."
        : "The proposed total differs from the source calculation. Check extraction, units and row selection.",
      digest: ref.digest,
      lines: ref.lines,
      total: ref.total,
      unit: ref.unit,
    };
  }
  // Freeze the reference sums before either rule runs. Use fresh, held-out records,
  // plus controls for a correct answer, unrelated fees, missing values and mixed units.
  function qualify(evaluate, seed) {
    let fixed = 0,
      lost = 0,
      missed = 0,
      protectedCases = 0;
    for (let j = 0; j < 12; j++) {
      const a = 1 + (seed[2 * j] % 98),
        b = 1 + (seed[2 * j + 1] % 98);
      const data = "Freight: $" + a + ".00\nFreight: $" + b + ".00\nTax: $3.00";
      const refs = evaluate(data);
      for (const proposed of [a, a + b]) {
        const baseline = proposed === a + b;
        const change = checkedAnswer("The total freight is $" + proposed + ".00", refs);
        const passes = change
          ? change.total === a + b && change.lines.join() === "1,2" && change.unit === "$"
          : baseline;
        if (!baseline && passes) fixed++;
        if (baseline && (!passes || change)) lost++;
        if (!passes) missed++;
      }
      for (const invalid of [
        data.replace("$" + b + ".00\nTax", "€" + b + ".00\nTax"),
        "Freight: unknown\nFreight: $1.00",
      ]) {
        if (evaluate(invalid).some((r) => r.kind === "Calculated")) lost++;
        protectedCases++;
      }
    }
    return { fixed, lost, missed, protectedCases, pass: fixed === 12 && !lost && !missed };
  }

  return {
    checkedAnswer,
    qualify,
    number,
    round,
    column,
    compare,
    due,
    progress,
    rank,
    validate,
    audit,
    normalized,
  };
})();
