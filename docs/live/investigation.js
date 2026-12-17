"use strict";
// One decision engine for the workspace, offline replay and cooperating local workers.
// Pure transitions. Only the caller can read a file, schedule a timer or grant access.
const Investigation = (() => {
  const methods = {
    review: "Compare explanations",
    predict: "Test two predictions",
    compare: "Measure an improvement",
    series: "Learn from a sequence",
    rule: "Check a universal claim",
    priorities: "Explore a value judgment",
    hypotheses: "Choose the next question to test",
  };
  const channels = ["Source review", "Observation", "Historical replay", "Simulation"];
  const judgments = [
    "Favors proposal",
    "Favors alternative",
    "Consistent with both",
    "Challenges both",
    "Inconclusive",
  ];
  const ruleChecks = ["Fits the rule", "Counterexample", "Outside the assumptions", "Inconclusive"];
  const qualitative = (method) => ["review", "rule", "priorities", "hypotheses"].includes(method);
  const states = ["Active", "Paused", "Resolved", "Retired"];
  const ensure = (ok, why) => {
    if (!ok) throw Error(why);
  };
  function label(value, name, max = 800) {
    ensure(
      typeof value === "string" && value.trim() && value.trim().length <= max,
      "Supply " + name + " (up to " + max + " characters).",
    );
    return value.trim();
  }
  function number(value, name, min = -1e12, max = 1e12, integer = false) {
    ensure(
      (typeof value === "number" ||
        (typeof value === "string" &&
          value.trim() &&
          /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value.trim()))) &&
        Number.isFinite(+value) &&
        +value >= min &&
        +value <= max &&
        (!integer || Number.isSafeInteger(+value)),
      "Check " + name + " (" + min + " to " + max + ").",
    );
    return +value;
  }
  const code = (v) => label(v, "an identifier", 160).normalize("NFKC").toLowerCase().replace(/\s+/g, " ");
  const fmt = (v) => String(Number(v.toPrecision(6)));
  function choose(value, choices) {
    ensure(choices.includes(value), "Choose one of " + choices.join(", ") + ".");
    return value;
  }
  function design(d, at) {
    const method = choose(d.method, Object.keys(methods));
    const plan = {
      at,
      method,
      channel: choose(d.channel, channels),
      proposal: label(d.proposal, "a proposal"),
      alternative: label(d.alternative, "an alternative"),
      test: label(d.test, "a distinguishing test"),
      protection: label(d.protection, "a condition to protect"),
      minimum: number(d.minimum, "required coverage", 1, 100, true),
    };
    ensure(
      plan.proposal.toLowerCase() !== plan.alternative.toLowerCase(),
      "Describe two distinct alternatives.",
    );
    if (!qualitative(method)) {
      plan.unit = label(d.unit, "a common unit", 50);
      plan.margin = number(d.margin, "minimum improvement", 0);
    }
    if (method === "predict") {
      plan.a = number(d.a, "proposal prediction");
      plan.b = number(d.b, "alternative prediction");
      ensure(plan.a !== plan.b, "The two predictions must differ.");
      plan.tolerance = number(d.tolerance, "acceptable error", 0);
    }
    if (method === "compare") {
      plan.direction = choose(d.direction, ["Higher", "Lower"]);
      plan.target = number(d.target, "the target");
    }
    if (method === "series") {
      plan.target = number(d.target, "target average error", 0);
      ensure(plan.minimum >= 2, "Require at least two forecast tests.");
      ensure(d.channel !== "Source review", "Use observations, replay or simulation for a sequence.");
    }
    return plan;
  }
  function create(d, at = Date.now()) {
    const plan = design(d, at);
    const study = {
      schema: 1,
      id: label(d.id, "a study ID", 100),
      goal: label(d.goal, "a question", 1200),
      field: label(d.field || "Open inquiry", "a subject", 120),
      created: at,
      known: (d.known || "").trim().slice(0, 1200),
      state: "Active",
      interval: number(d.interval, "minutes between reviews", 1, 525600, true),
      limit: number(d.limit, "case budget", 1, 1000, true),
      deadline: d.deadline ? number(d.deadline, "deadline", at + 1, 8640000000000000, true) : null,
      versions: [plan],
      cases: [],
      history: [],
      offers: [],
      probes: [],
      binding: null,
    };
    ensure(
      study.limit >= plan.minimum + (plan.method === "series" ? 3 : 0),
      "Budget too small for this test.",
    );
    return record(study, at, "Plan recorded", plan.test);
  }
  const current = (s) => s.versions.at(-1);
  const rows = (s) => s.cases.filter((c) => c.version === s.versions.length && !c.withdrawn);
  const capacity = (s, at) => s.cases.length < s.limit && (!s.deadline || at < s.deadline);
  const due = (s, at = Date.now()) => s.state === "Active" && s.next <= at;
  const mean = (a) => a.reduce((n, v) => n + v, 0) / a.length;

  // Two competing explanations. Each registered question has a conditional probability
  // of a "yes" under each explanation. Start at equal odds. A shared source cannot vote twice.
  function inquiry(s) {
    const cases = rows(s).filter((c) => c.quality === "Usable");
    const used = new Set(cases.map((c) => c.probe));
    const logOdds = cases.reduce((n, c) => n + Math.log(c.likelihoodA / c.likelihoodB), 0);
    const a = 1 / (1 + Math.exp(-logOdds)),
      b = 1 / (1 + Math.exp(logOdds));
    const entropy = (q) => -q * Math.log2(q) - (1 - q) * Math.log2(1 - q);
    const pending = s.probes
      .filter((t) => t.version === s.versions.length && !used.has(t.id))
      .map((t) => {
        const x = t.a / 100,
          y = t.b / 100;
        const gain = Math.max(0, entropy(a * x + b * y) - a * entropy(x) - b * entropy(y));
        return { ...t, gain };
      })
      .sort((u, v) => v.gain - u.gain || u.id - v.id);
    return { a, b, pending };
  }

  // Prequential evaluation. The next outcome is deliberately absent from this interface.
  // Refitting uses only the latest 8 observations and the last 12 finished tests.
  function forecast(cases, offers = []) {
    const window = cases.slice(-8).map((r) => r.value);
    if (window.length < 3) return null;
    const last = window.at(-1),
      middle = (window.length - 1) / 2,
      average = mean(window);
    const slope =
      window.reduce((n, v, i) => n + (i - middle) * (v - average), 0) /
      window.reduce((n, _, i) => n + (i - middle) ** 2, 0);
    const predictions = [
      ["Last", last],
      ["Mean", average],
      ["Trend", average + slope * (window.length - middle)],
      ...offers.map((o) => ["Site " + o.site, o.value]),
    ];
    const recent = cases.slice(-12);
    const model = predictions.map(([name, value]) => {
      const errors = recent.flatMap((c) => {
        const previous = c.forecast?.model.find((m) => m.name === name);
        return previous ? [Math.abs(previous.value - c.value)] : [];
      });
      const loss = errors.length ? mean(errors) : null;
      return { name, value, loss, trials: errors.length };
    });
    const reference = model[0].loss ?? 1;
    const weights = model.map(
      (m) => 1 / (1e-9 + (reference + (m.loss ?? reference) * m.trials) / (m.trials + 1)),
    );
    const sum = weights.reduce((a, b) => a + b, 0);
    model.forEach((m, i) => (m.weight = weights[i] / sum));
    return { model, value: model.reduce((n, m) => n + m.value * m.weight, 0), baseline: last };
  }
  // A single output from each site may join the next forecast. No raw training series,
  // arbitrary model code, grants, or asserted performance scores enter the study.
  function task(s) {
    const p = current(s);
    ensure(
      p.method === "series" && rows(s).filter((c) => c.quality === "Usable").length >= 3,
      "Record three starting values first.",
    );
    return {
      format: "sifris.forecast.1",
      id: s.id,
      version: s.versions.length,
      step: s.cases.length + 1,
      unit: p.unit,
      channel: p.channel,
      deadline: s.deadline,
      revision: s.revision || 0,
    };
  }
  function invitation(t, at = Date.now()) {
    ensure(t?.format === "sifris.forecast.1", "Choose a Sifris forecast task.");
    return {
      format: t.format,
      id: label(t.id, "a study ID", 100),
      version: number(t.version, "version", 1, 5000, true),
      step: number(t.step, "step", 4, 1000, true),
      unit: label(t.unit, "the measurement unit", 50),
      channel: choose(t.channel, channels.slice(1)),
      deadline: t.deadline === null ? null : number(t.deadline, "deadline", at + 1, 8640000000000000, true),
      revision: number(t.revision, "revision", 0, 5000, true),
    };
  }
  function offer(t, site, data) {
    const task = invitation(t);
    ensure(
      Array.isArray(data) && data.length >= 3 && data.length <= 10000,
      "Use 3 to 10,000 earlier values.",
    );
    let history = [];
    for (const value of data) {
      const f = forecast(history);
      history.push({ value: number(value, "a training value"), forecast: f });
      if (history.length > 12) history.shift();
    }
    return { task, site: code(site), value: forecast(history).value, count: data.length };
  }
  function addOffer(s, o) {
    const required = task(s);
    ensure(
      o && Object.entries(required).every(([k, v]) => o.task?.[k] === v),
      "Prediction is for a different test.",
    );
    const site = code(o.site);
    ensure(
      s.offers.length < 8 && !s.offers.some((x) => x.site === site),
      "Duplicate site or eight-site limit reached.",
    );
    return {
      ...s,
      offers: [
        ...s.offers,
        {
          site,
          value: number(o.value, "prediction"),
          count: number(o.count, "history size", 3, 10000, true),
        },
      ],
    };
  }

  function observe(s, d, at) {
    const p = current(s),
      previous = rows(s);
    const c = {
      at,
      version: s.versions.length,
      key: code(d.key),
      origin: code(d.origin),
      source: label(d.source, "a source or record"),
      detail: label(d.detail, "what happened", 2000),
      quality: choose(d.quality, ["Usable", "Uncertain", "Protection failed"]),
    };
    ensure(
      !s.cases.some((r) => r.key === c.key),
      "That case is already recorded. Use a fresh case identifier.",
    );
    if (d.digest) {
      c.digest = label(d.digest, "a source fingerprint", 160);
      ensure(
        !previous.some((r) => r.digest === c.digest && r.origin !== c.origin),
        "Use the same origin for copies of one record.",
      );
    }
    if (d.observedAt != null) c.observedAt = number(d.observedAt, "measurement time", 0, at, true);
    if (c.quality !== "Usable") return { ...c, verdict: "Excluded" };
    if (p.method === "hypotheses") {
      const probe = inquiry(s).pending[0];
      ensure(
        probe && probe.id === Number(d.probe),
        "Record a new question and its predictions before observing the result.",
      );
      ensure(
        !previous.some((r) => r.origin === c.origin && r.quality === "Usable"),
        "This origin has already contributed. Choose an independent record.",
      );
      c.probe = probe.id;
      c.answer = choose(d.answer, ["Yes", "No"]);
      c.likelihoodA = (c.answer === "Yes" ? probe.a : 100 - probe.a) / 100;
      c.likelihoodB = (c.answer === "Yes" ? probe.b : 100 - probe.b) / 100;
      c.verdict =
        Math.max(c.likelihoodA, c.likelihoodB) <= 0.1
          ? judgments[3]
          : c.likelihoodA > c.likelihoodB
            ? judgments[0]
            : judgments[1];
      return c;
    }
    if (qualitative(p.method)) {
      c.verdict = choose(d.verdict, p.method === "rule" ? ruleChecks : judgments);
      return c;
    }
    ensure(d.unit === p.unit, "Measurement units differ from the plan.");
    c.unit = p.unit;
    c.value = number(d.value, "observed value");
    if (p.method === "compare") {
      c.baseline = number(d.baseline, "matched reference");
      const sign = p.direction === "Higher" ? 1 : -1;
      c.gain = sign * (c.value - c.baseline);
      c.hit = sign * (c.value - p.target) >= 0;
    } else {
      if (p.method === "series") {
        const usable = previous.filter((x) => x.quality === "Usable");
        c.forecast = forecast(usable, s.offers);
        if (!c.forecast) return { ...c, verdict: "Starting value" };
        if (s.offers.length) c.contributions = s.offers;
      }
      c.loss = Math.abs(c.value - (c.forecast?.value ?? p.a));
      c.baseLoss = Math.abs(c.value - (c.forecast?.baseline ?? p.b));
      c.gain = c.baseLoss - c.loss;
      if (p.method === "predict") {
        if (Math.min(c.loss, c.baseLoss) > p.tolerance) return { ...c, verdict: judgments[3] };
        if (Math.max(c.loss, c.baseLoss) <= p.tolerance) return { ...c, verdict: judgments[2] };
      }
    }
    c.verdict =
      c.gain > 0 && c.gain >= p.margin
        ? judgments[0]
        : c.gain < 0 && -c.gain >= p.margin
          ? judgments[1]
          : judgments[4];
    return c;
  }

  function assess(s) {
    const p = current(s),
      active = rows(s),
      usable = active.filter((c) => c.quality === "Usable");
    const tests = usable.filter((c) => c.verdict !== "Starting value");
    const origins = new Set(tests.map((c) => c.origin)).size;
    const failed = active.some((c) => c.quality === "Protection failed");
    const count = (verdict) => new Set(tests.filter((c) => c.verdict === verdict).map((c) => c.origin)).size;
    const [yes, no, both, neither] = judgments.map(count);
    const missing = Math.max(0, p.minimum - (p.method === "series" ? tests.length : yes + no));
    const outcome = {
      origins,
      tested: tests.length,
      excluded: active.length - usable.length,
      yes,
      no,
      both,
      neither,
      missing,
      held: failed,
    };
    const result = (finding, next, summary = "") => ({ ...outcome, finding, next, summary });
    if (failed)
      return result("Protection failed", "Check the failed requirement before starting a revised test.");
    if (p.method === "hypotheses") {
      const { a, b, pending } = inquiry(s);
      outcome.questions = pending;
      const summary =
        "Relative weights under your assumptions · proposal " +
        fmt(a * 100) +
        "% · alternative " +
        fmt(b * 100) +
        "%.";
      const next = pending.length
        ? "Next question · " + pending[0].question
        : !tests.length
          ? "Register two questions that the explanations would answer differently."
          : "Register another question or review the finding.";
      return result(
        neither
          ? "Unexpected under both explanations"
          : !tests.length
            ? "Equal starting weights"
            : tests.length < p.minimum
              ? "More independent tests needed"
              : Math.abs(a - b) < 0.001
                ? "No clear preference between hypotheses"
                : a > b
                  ? "Proposal has greater relative support"
                  : "Alternative has greater relative support",
        neither ? "Review both explanations and look for a missing factor. " + next : next,
        summary,
      );
    }
    if (p.method === "rule") {
      const counter = tests.find((c) => c.verdict === "Counterexample");
      const fits = count("Fits the rule");
      outcome.missing = Math.max(0, p.minimum - fits);
      if (counter)
        return result(
          "Reported counterexample · " + counter.key,
          "Verify that the case meets every premise. If valid, narrow or reject the universal claim and test the revision.",
        );
      return result(
        fits ? "No counterexample in the checked cases" : "Rule untested",
        "Try a boundary case or seek a deductive proof. Finite examples alone cannot establish a universal rule.",
        fits +
          " reported origins fit the rule. " +
          count("Outside the assumptions") +
          " are outside its assumptions.",
      );
    }
    if (p.method === "priorities") {
      const next =
        "Make the trade-off explicit. Try a different ordering of priorities and test factual assumptions separately.";
      return result(
        yes && no
          ? "Preference depends on priorities"
          : neither
            ? "Neither option meets these priorities"
            : yes
              ? "Proposal preferred under stated priorities"
              : no
                ? "Alternative preferred under stated priorities"
                : "No clear preference",
        next,
        "These are judgments under the recorded values. No population preference or factual truth follows.",
      );
    }
    if (p.method === "series") {
      outcome.forecast = forecast(usable, s.offers);
      if (!outcome.forecast)
        return result(
          "Building a reference",
          "Add " + (3 - usable.length) + " more starting value(s) in order.",
        );
      const next =
        "Estimate " +
        fmt(outcome.forecast.value) +
        " " +
        p.unit +
        ". Record the next unseen value. Check for a change in conditions.";
      if (!tests.length) return result("Ready for a fresh outcome", next);
      const loss = mean(tests.map((c) => c.loss)),
        base = mean(tests.map((c) => c.baseLoss));
      const gain = base - loss;
      const summary =
        "Mean absolute error · combined " +
        fmt(loss) +
        " · last value " +
        fmt(base) +
        " " +
        p.unit +
        ". Lower is better. Target at most " +
        p.target +
        " " +
        p.unit +
        ".";
      return result(
        missing
          ? "More forecast tests needed"
          : gain > 0 && gain >= p.margin
            ? loss <= p.target
              ? "Forecast target met in this sequence"
              : "Lower error, target still open"
            : gain < 0
              ? "Reference forecast has lower error"
              : "No clear forecast gain",
        next,
        summary,
      );
    }
    if (neither)
      return result(
        "Evidence challenges both explanations",
        "Look for a missing assumption or a third explanation. Test it on new evidence.",
      );
    if (yes && no)
      return result(
        "Conflicting evidence",
        "Check the differences in context, sampling and method. Seek a discriminating case.",
      );
    if (!yes && !no) return result(both ? "Both explanations fit" : "Open question", p.test);
    if (missing)
      return result(
        "Preliminary evidence",
        "Seek " + missing + " more distinct origin(s). Look for a counterexample.",
      );
    if (no)
      return result(
        "Evidence favors the alternative",
        "Test the strongest objection to the alternative on a new case.",
      );
    if (p.method === "compare") {
      const complete = tests.every((c) => c.hit && c.verdict === judgments[0]);
      return result(
        complete ? "Target met on the tested cases" : "Some improvement, target still open",
        complete
          ? "Try a different setting and check that the benefit persists."
          : "Study the cases that missed the target and try a revision.",
        tests.filter((c) => c.hit).length +
          " of " +
          tests.length +
          " reached " +
          p.target +
          " " +
          p.unit +
          ".",
      );
    }
    return result("Evidence favors the proposal", "Seek the strongest counterexample in another setting.");
  }
  function record(s, at, action, reason, reschedule = true) {
    const result = assess(s);
    const entry = {
      at,
      version: s.versions.length,
      action,
      reason,
      state: s.state,
      finding: result.finding,
      next: result.next,
      summary: result.summary,
      cases: s.cases.length,
    };
    ensure(s.history.length < 5000, "History full. Export the record before continuing in a new study.");
    return {
      ...s,
      attention: false,
      history: [...s.history, entry],
      next:
        s.state !== "Active"
          ? null
          : reschedule
            ? Math.min(at + (s.binding?.interval ?? s.interval) * 60000, s.deadline ?? Infinity)
            : s.next,
    };
  }
  function transition(s, d, at = Date.now()) {
    ensure(s?.schema === 1 && s.state !== "Retired", "Retired investigations are read-only.");
    ensure(at >= s.history.at(-1).at, "Check the local clock before recording evidence.");
    const reason = () => label(d.reason, "a reason or conclusion", 1200);
    if (d.type === "state") {
      const state = choose(d.state, states);
      ensure(state !== s.state, "Choose a different state.");
      if (state === "Active")
        ensure(capacity(s, at) && !assess(s).held, "Check the budget, deadline or failed protection.");
      return record(
        { ...s, state, binding: null, offers: [], revision: (s.revision || 0) + 1 },
        at,
        state,
        reason(),
      );
    }
    if (d.type === "withdraw") {
      const index = s.cases.findIndex((c) => c.key === code(d.key) && !c.withdrawn);
      ensure(index >= 0, "Choose an active record.");
      const cases = s.cases.slice();
      const version = cases[index].version;
      for (let i = index; i < cases.length; i++) {
        // Later predictions were trained on this value. Keep their records but discard the dependent scores.
        if (i !== index && (s.versions[version - 1].method !== "series" || cases[i].version !== version))
          continue;
        if (!cases[i].withdrawn) cases[i] = { ...cases[i], withdrawn: { at, reason: reason() } };
      }
      return record(
        { ...s, cases, offers: [], binding: null, state: "Paused", revision: (s.revision || 0) + 1 },
        at,
        "Withdrawn · " + d.key,
        reason(),
      );
    }
    if (d.type === "revise") {
      ensure(capacity(s, at), "The case budget or deadline has been reached.");
      const plan = design(d, at),
        old = current(s);
      ensure(old.protection === plan.protection, "Keep the original protected requirement.");
      ensure(
        s.limit - s.cases.length >= plan.minimum + (plan.method === "series" ? 3 : 0),
        "Too few cases left for this plan.",
      );
      return record(
        { ...s, versions: [...s.versions, plan], offers: [], binding: null, watch: null, state: "Active" },
        at,
        "Revised test",
        reason(),
      );
    }
    if (d.type === "observe" && s.state === "Resolved") s = { ...s, state: "Active" };
    ensure(s.state === "Active", "Resume the investigation first.");
    if (d.type === "check" && !capacity(s, at))
      return record(
        { ...s, state: "Paused", binding: null, offers: [] },
        at,
        "Limit reached",
        "Deadline or case budget reached.",
      );
    ensure(capacity(s, at), "Deadline or case budget reached.");
    if (d.type === "probe") {
      ensure(
        current(s).method === "hypotheses" && s.probes.length < 1000,
        "Check the method and question budget.",
      );
      const question = label(d.question, "a new yes or no question", 400);
      ensure(
        !s.probes.some((t) => t.question.toLowerCase() === question.toLowerCase()),
        "That question is already registered.",
      );
      const a = number(d.chanceA, "proposal chance in percent", 1, 99),
        b = number(d.chanceB, "alternative chance in percent", 1, 99);
      ensure(a !== b, "Use a question with different expectations for each explanation.");
      const probe = { id: s.probes.length + 1, version: s.versions.length, at, question, a, b };
      return record(
        { ...s, probes: [...s.probes, probe] },
        at,
        "Registered test " + probe.id,
        question,
        false,
      );
    }
    if (d.type === "review") return record(s, at, "Reviewed", reason(), !s.binding);
    if (d.type === "watch") {
      ensure(qualitative(current(s).method), "Choose a qualitative test to monitor text.");
      const watch = d.query ? { query: label(d.query, "a search phrase", 120), ignored: [] } : null;
      return record(
        { ...s, watch },
        at,
        watch ? "Watching saved sources" : "Stopped source checks",
        watch?.query || "By request",
      );
    }
    if (d.type === "skip") {
      ensure(s.watch, "Open the source check first.");
      const ignored = [...new Set([...s.watch.ignored, label(d.digest, "a file identifier", 160)])];
      return record({ ...s, watch: { ...s.watch, ignored } }, at, "Source set aside", reason());
    }
    if (d.type === "offer") {
      ensure(!s.binding, "Disconnect the stream before adding predictions.");
      return record(addOffer(s, d.offer), at, "Added prediction", code(d.offer.site), false);
    }
    if (d.type === "bind") {
      const p = current(s);
      ensure(
        ["series", "predict"].includes(p.method) &&
          p.channel === "Observation" &&
          !s.binding &&
          !s.offers.length &&
          d.unit === p.unit,
        "Use an unbound observation plan with matching units.",
      );
      const binding = {
        id: label(d.id, "input ID"),
        unit: p.unit,
        interval: number(d.interval ?? s.interval, "minutes between readings", 1, 525600, true),
        sequence: number(d.sequence, "sequence", 0, 1e12, true),
        since: at,
      };
      return record({ ...s, binding }, at, "Connected", binding.id + " · every " + binding.interval + " min");
    }
    if (d.type === "unbind") return record({ ...s, binding: null }, at, "Disconnected", reason());
    if (d.type === "check") {
      ensure(due(s, at), "Review is not due yet.");
      // A clock tick alone never contributes evidence or creates extra training cases.
      return {
        ...s,
        next: Math.min(at + s.interval * 60000, s.deadline ?? Infinity),
        lastCheck: at,
        attention: true,
      };
    }
    ensure(d.type === "observe", "Unknown investigation action.");
    if (s.binding) {
      ensure(
        d.input === s.binding.id && d.sequence >= s.binding.sequence && d.observedAt > s.binding.since,
        "Use a new reading from the connected input.",
      );
    }
    const c = observe(s, d, at),
      cases = [...s.cases, c];
    const pause = c.quality === "Protection failed" || cases.length >= s.limit;
    const binding = s.binding && !pause ? { ...s.binding, sequence: d.sequence + 1, since: at } : null;
    return record(
      { ...s, cases, offers: [], binding, attention: false, state: pause ? "Paused" : "Active" },
      at,
      "Case " + c.key + " · " + c.verdict,
      c.detail + (cases.length >= s.limit ? " · Case limit reached." : ""),
    );
  }
  // A match is a lead for review. No label or independent vote is inferred from matching text.
  function leads(s, files) {
    if (!s.watch || s.state !== "Active") return [];
    const seen = new Set([...s.watch.ignored, ...rows(s).map((c) => c.digest)]);
    const phrase = s.watch.query.toLowerCase();
    const matches = [];
    for (const file of files) {
      if (!file.digest || seen.has(file.digest) || !file.text) continue;
      seen.add(file.digest);
      const at = file.text.toLowerCase().indexOf(phrase);
      if (at >= 0)
        matches.push({ file, quote: file.text.slice(Math.max(at - 120, 0), at + phrase.length + 180) });
      if (matches.length === 20) break;
    }
    return matches;
  }
  // The browser calls this only when a retained stream is due for a sample.
  // Missing windows do not become fabricated zeros or repeated historical observations.
  function tick(s, input, at = Date.now()) {
    if (!due(s, at)) return s;
    const b = s.binding;
    if (!b || !capacity(s, at)) return transition(s, { type: "check" }, at);
    const stop = (reason) => transition(s, { type: "state", state: "Paused", reason }, at);
    if (
      !input ||
      input.id !== b.id ||
      input.closed ||
      (input.until && at >= input.until) ||
      input.unit !== b.unit ||
      input.retain !== "Private history" ||
      ["location", "replay"].includes(input.adapter)
    )
      return stop("Input permission, identity or unit changed.");
    const sample = input.samples.at(-1);
    if (
      !sample ||
      !Number.isSafeInteger(sample.sequence) ||
      !Number.isSafeInteger(sample.at) ||
      sample.sequence < b.sequence ||
      sample.at <= b.since ||
      sample.at > at ||
      sample.at < at - b.interval * 60000 ||
      !Number.isFinite(sample.value) ||
      Math.abs(sample.value) > 1e12 ||
      sample.error ||
      sample.valid === false
    )
      return stop("No fresh usable reading. Review the gap and reconnect.");
    return transition(
      s,
      {
        type: "observe",
        key: b.id + "-" + sample.sequence,
        origin: b.id,
        source: input.name,
        detail: "Most recent reading in the review window · " + sample.value + " " + b.unit,
        quality: "Usable",
        unit: b.unit,
        observedAt: sample.at,
        input: b.id,
        sequence: sample.sequence,
        value: sample.value,
      },
      at,
    );
  }
  function replay(s, values, source, at = Date.now()) {
    const p = current(s);
    ensure(
      p.method === "series" && ["Simulation", "Historical replay"].includes(p.channel) && !s.offers.length,
      "Use a simulation or historical sequence without pending predictions.",
    );
    ensure(
      Array.isArray(values) && values.length && values.length <= s.limit - s.cases.length,
      "Check the number of values against the remaining budget.",
    );
    const origin = code(source);
    ensure(!s.cases.some((c) => c.origin === origin), "This series has already been used.");
    const runs = s.replays || [];
    ensure(
      !runs.some(
        (r) => r.count === values.length && values.every((v, i) => s.cases[r.start + i].value === Number(v)),
      ),
      "That sequence was already replayed under another name.",
    );
    const result = values.reduce(
      (study, value, i) =>
        transition(
          study,
          {
            type: "observe",
            key: origin + "-" + (i + 1),
            origin,
            source,
            detail: "Step " + (i + 1) + " · " + value + " " + p.unit,
            unit: p.unit,
            value,
            quality: "Usable",
          },
          at,
        ),
      s,
    );
    return { ...result, replays: [...runs, { start: s.cases.length, count: values.length }] };
  }
  function report(s) {
    const a = assess(s),
      when = (t) => new Date(t).toISOString();
    return (
      [
        "# " + s.goal,
        s.field + " · " + s.state,
        "Starting knowledge · " + (s.known || "Unspecified"),
        "## Current assessment",
        a.finding,
        a.summary,
        a.next,
        "Reported origins · " + a.origins + ". Independence and causal attribution require review.",
        "Review every " +
          s.interval +
          " minutes · " +
          s.limit +
          " cases allowed" +
          (s.deadline ? " · Deadline " + when(s.deadline) : ""),
        ...s.versions.flatMap((p, i) => [
          "## Test " + (i + 1) + " · " + p.channel,
          ...Object.entries(p).map(([k, v]) => "- " + k + " · " + v),
          ...s.probes
            .filter((t) => t.version === i + 1)
            .map((t) => "- Question " + t.id + " · " + t.question + " · " + t.a + "% vs " + t.b + "%"),
          ...s.cases
            .filter((c) => c.version === i + 1)
            .flatMap((c) => [
              "### " + c.key + " · " + (c.withdrawn ? "Withdrawn" : c.verdict),
              "Source · " + c.source + " · " + c.origin,
              when(c.at) + " · " + c.detail,
              ...[
                "quality",
                "probe",
                "answer",
                "value",
                "unit",
                "baseline",
                "loss",
                "baseLoss",
                "gain",
                "digest",
              ]
                .filter((k) => c[k] != null)
                .map((k) => k + " · " + c[k]),
              c.forecast ? "Forecast · " + fmt(c.forecast.value) + " vs " + fmt(c.forecast.baseline) : "",
              c.withdrawn ? "Withdrawn · " + c.withdrawn.reason : "",
            ]),
        ]),
        "## Decision history",
        ...s.history.map(
          (h) => "- " + when(h.at) + " · " + h.action + " · " + h.reason + " · " + h.finding + " · " + h.next,
        ),
      ]
        .filter(Boolean)
        // Imported evidence is text. Keep embedded links, images and HTML inert in reports.
        .map((line) =>
          line
            .replace(/[\r\n]+/g, " ")
            .replaceAll("&", "&amp;")
            .replaceAll("<", "&lt;")
            .replaceAll(">", "&gt;")
            .replaceAll("[", "&#91;")
            .replaceAll("]", "&#93;"),
        )
        .join("\n\n") + "\n"
    );
  }
  return {
    report,
    methods,
    channels,
    judgments,
    qualitative,
    ruleChecks,
    create,
    current,
    rows,
    due,
    assess,
    transition,
    forecast,
    task,
    invitation,
    offer,
    tick,
    replay,
    leads,
    fmt,
    inquiry,
  };
})();
if (typeof module !== "undefined") module.exports = Investigation;
