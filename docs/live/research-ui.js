"use strict";
// Investigation records live inside the originating conversation. There is no upload or
// background account access here. Web searches use the existing approved search flow.
const ResearchUI = (() => {
  const I = Investigation;
  const examples = [
    {
      field: "Ideas",
      method: "review",
      goal: "Would a shorter onboarding process help people get started?",
      proposal: "Too many steps cause people to leave.",
      alternative: "The first task is unclear.",
      test: "Compare accounts from people who saw fewer steps with those who saw clearer guidance.",
      protection: "Keep participants anonymous and record contrary accounts.",
    },
    {
      field: "Theory",
      method: "rule",
      goal: "Does the proposed rule hold for every case?",
      proposal: "The rule holds under the stated assumptions.",
      alternative: "A boundary case violates the rule.",
      test: "Construct a boundary case and check every assumption before evaluating the conclusion.",
      protection:
        "A single valid counterexample matters. Finite examples cannot prove a universal statement.",
    },
    {
      field: "Physics",
      method: "predict",
      goal: "Which relationship describes travel in equal time intervals?",
      proposal: "Equal distances in each interval.",
      alternative: "Distance grows with the square of elapsed time.",
      test: "Starting at zero with 1 m after one interval, compare distance at the second interval.",
      a: 2,
      b: 4,
      unit: "m",
      tolerance: 0.1,
      margin: 0.2,
      channel: "Observation",
      protection: "Keep the timing method and distance scale fixed.",
    },
    {
      field: "Biology",
      method: "review",
      goal: "Why did a bird species appear earlier in the records?",
      proposal: "Seasonal timing changed.",
      alternative: "Observers started looking earlier.",
      test: "Check dated public observations from sites with comparable observation effort across years.",
      protection: "Keep site locations private and check for missing observation days.",
    },
    {
      field: "Sociology",
      method: "review",
      goal: "What could explain a reported change in trust?",
      proposal: "Attitudes shifted within the surveyed population.",
      alternative: "The mix of people responding changed.",
      test: "Compare survey waves with the same wording, sampling frame and published aggregate weights.",
      protection: "Use aggregates only. Identify nonresponse and selection bias.",
    },
    {
      field: "Politics",
      method: "review",
      goal: "What explains a change in time to pass legislation?",
      proposal: "A procedural change altered the timeline.",
      alternative: "The mix of bills changed.",
      test: "Compare public legislative records for similar bills across sessions, including stalled bills.",
      protection:
        "Keep empirical claims separate from opinions about the policy. Check other changes in the same period.",
    },
    {
      field: "Software",
      method: "compare",
      goal: "Can a change reduce response time?",
      proposal: "Cache repeated results.",
      alternative: "Run the existing implementation.",
      test: "Compare matched requests on the same equipment and report the 95th percentile.",
      unit: "ms",
      direction: "Lower",
      target: 150,
      margin: 10,
      channel: "Observation",
      protection: "Keep correctness and access checks unchanged.",
    },
    {
      field: "Battery design",
      method: "compare",
      goal: "Which design retains more usable energy in the model?",
      proposal: "Candidate design B",
      alternative: "Reference design A",
      test: "Compare paired model runs under matching assumptions. Log model version, inputs and limitations.",
      unit: "Wh",
      direction: "Higher",
      target: 100,
      margin: 2,
      channel: "Simulation",
      protection: "Reject out-of-range parameters. Simulations cannot qualify a physical design.",
    },
    {
      field: "Forecasting",
      method: "series",
      goal: "Can past demand improve the next estimate?",
      test: "Use one total per week in chronological order. Score each prediction before updating.",
      unit: "orders",
      margin: 0,
      target: 3,
      minimum: 4,
      channel: "Historical replay",
      protection: "Use complete comparable weeks without looking ahead.",
    },
    {
      field: "Ethics",
      method: "priorities",
      goal: "What should guide the design of a public service?",
      proposal: "Give priority to ease of access.",
      alternative: "Give priority to reducing cost.",
      test: "Compare the same options under different stated values. Record who benefits and who might bear a cost.",
      protection: "Distinguish a person's stated preference from a judgment made on their behalf.",
    },
    {
      field: "Competing theories",
      method: "hypotheses",
      goal: "Why are fewer public library visits recorded?",
      proposal: "Use of the building declined.",
      alternative: "The counting method changed.",
      test: "Compare independent indicators of visits and check when counting practices changed.",
      protection: "Use aggregate records. Check independence, missing periods and changes to opening hours.",
    },
  ];
  const seriesLabels = {
    proposal: "Blend of recent mean, trend and latest value, plus any accepted site estimates",
    alternative: "Last observed value",
  };
  const button = (op, label, primary = false) =>
    btn("study:" + op, esc(label), "", primary ? "action primary" : "action");
  const row = (body) => '<div class="row wrap">' + body + "</div>";
  const pair = (body) => '<div class="pair">' + body + "</div>";
  const when = (t) => new Date(t).toLocaleString();
  const say = (label, value) => "<div><b>" + esc(label) + "</b> · " + esc(String(value)) + "</div>";
  const panel = (title, body) =>
    show(title, '<div class="stack inquiry study">' + body + "</div>", "book-open", true);
  const fieldText = (title, name, value = "", max = 800, required = true) =>
    field(title, name, value, "text", 'maxlength="' + max + '"' + (required ? " required" : ""));
  const numeric = (title, name, value = "", attrs = 'step="any"') =>
    field(title, name, value, "number", "required " + attrs);
  const studyForm = (id, body, title, back = "view") => form("study-" + id, body, title, "study:" + back);
  const entries = () => rooms.flatMap((room) => (room.studies || []).map((s) => ({ room, s })));
  const leadCache = new WeakMap();
  function leads(s, room) {
    if (!s.watch || s.state !== "Active") return [];
    const prior = leadCache.get(s);
    if (
      prior &&
      prior.files.length === room.files.length &&
      prior.files.every((file, i) => file === room.files[i])
    )
      return prior.matches;
    const matches = I.leads(s, room.files);
    leadCache.set(s, { files: room.files.slice(), matches });
    return matches;
  }
  const attention = (s, room) =>
    s.state === "Active" && (I.due(s) || s.attention || leads(s, room).length > 0);
  const dueCount = () => entries().filter((x) => attention(x.s, x.room)).length;
  let context = null;
  function clear() {
    context = null;
  }
  function active() {
    const s = R?.studies?.find((x) => x.id === context?.id);
    assert(context?.room === R && s, "Open the investigation again.");
    return s;
  }
  function all() {
    clear();
    panel(
      "Investigations",
      intro(
        "Start with a question in any field. Compare competing ideas, look for evidence that could change your mind and return to review what happened.",
      ) +
        row(
          button("new", "New investigation", true) +
            button("demo", "Try a simulation") +
            button("worker", "Answer a forecast task") +
            btn("follow:all", "My work"),
        ) +
        entries()
          .sort(
            (a, b) =>
              Number(attention(b.s, b.room)) - Number(attention(a.s, a.room)) || b.s.created - a.s.created,
          )
          .map(({ s, room }) =>
            box(
              say(s.field, s.goal) +
                say(attention(s, room) ? "Review due" : s.state, I.assess(s).finding) +
                intro(esc(room.name) + " · " + s.cases.length + " cases") +
                row(button("open:" + s.id, "Open investigation", true)),
            ),
          )
          .join("") +
        (entries().length ? "" : examplesList()),
    );
  }
  function examplesList() {
    return (
      "<h3>Start from an example</h3>" +
      intro("Edit the question and test before you begin. These are examples, with no evidence attached.") +
      row(examples.map((e, i) => button("example:" + i, e.field)).join(""))
    );
  }
  function start(plan) {
    context = { room: R, plan };
    panel(
      "How could you check it?",
      (plan ? say("Question", plan.goal) : "") +
        menu(
          Object.entries(I.methods)
            .map(([id, name], i) =>
              item(
                "study:method:" + id,
                "book-open",
                name,
                [
                  "Weigh sources, counterexamples and rival ideas",
                  "Set expectations before the result arrives",
                  "Compare a proposed change with a matched reference",
                  "Update a forecast after each new observation",
                  "Check assumptions and seek a decisive counterexample",
                  "Show how different priorities change a decision",
                  "Rank questions by how well their answers could distinguish two theories",
                ][i],
              ),
            )
            .join(""),
        ) +
        (plan ? "" : examplesList()),
    );
  }
  function setup(d, revise = false) {
    const series = d.method === "series",
      compare = d.method === "compare",
      predict = d.method === "predict";
    context.method = d.method;
    const s = revise ? active() : null;
    panel(
      I.methods[d.method],
      studyForm(
        revise ? "revise" : "create",
        (s
          ? say("Objective", s.goal) + fieldText("What did you learn that changes this test?", "reason")
          : fieldText("What do you want to find out?", "goal", context.plan?.goal || d.goal, 1200) +
            fieldText("Subject (optional)", "field", d.field, 120, false) +
            fieldText("What is already known? (optional)", "known", d.known, 1200, false)) +
          (series
            ? intro(
                "The local forecast combines recent trends, averages and the latest value. Each estimate is checked against repeating the previous value.",
              )
            : fieldText("Proposal or explanation", "proposal", d.proposal) +
              fieldText("Alternative or reference", "alternative", d.alternative)) +
          fieldText("What evidence would distinguish them?", "test", d.test) +
          (s
            ? say("Protected", d.protection)
            : fieldText(
                "What must remain true?",
                "protection",
                d.protection || "Record contrary evidence and keep sources traceable.",
              )) +
          select(
            "Kind of evidence",
            "channel",
            series ? I.channels.slice(1) : I.channels,
            d.channel || (I.qualitative(d.method) ? "Source review" : "Observation"),
          ) +
          (predict
            ? pair(numeric("Proposal predicts", "a", d.a) + numeric("Alternative predicts", "b", d.b)) +
              numeric("Allowed error", "tolerance", d.tolerance ?? 0)
            : "") +
          (compare
            ? pair(
                select("Better result", "direction", ["Higher", "Lower"], d.direction) +
                  numeric("Target", "target", d.target),
              )
            : "") +
          (series ? numeric("Target mean absolute error", "target", d.target) : "") +
          (!I.qualitative(d.method)
            ? pair(
                fieldText("Unit", "unit", d.unit, 50) +
                  numeric("Minimum useful gain", "margin", d.margin ?? 0),
              )
            : "") +
          numeric(
            series
              ? "Forecast tests after three starting values"
              : ["rule", "priorities", "hypotheses"].includes(d.method)
                ? "Planned coverage (distinct origins)"
                : "Distinct supporting origins required",
            "minimum",
            d.minimum ?? 2,
            'min="1" max="100"',
          ) +
          (s
            ? ""
            : '<details><summary>Schedule and limits · daily, up to 100 cases</summary><div class="stack">' +
              pair(
                numeric("Review every (minutes)", "interval", 1440, 'min="1" max="525600"') +
                  numeric("Total case budget", "limit", 100, 'min="1" max="1000"'),
              ) +
              field("Stop by (optional)", "deadline", "", "datetime-local") +
              "</div></details>") +
          intro(
            "Saved with this chat. Reviews run while the workspace is open and check again on return. Only explicitly connected inputs can add readings automatically.",
          ),
        revise ? "Record new test" : "Start investigation",
        revise ? "view" : "all",
      ),
    );
  }
  function renderPlan(p) {
    return (
      say("Proposal", p.proposal) +
      say("Alternative", p.alternative) +
      say("Test", p.test) +
      say("Protected", p.protection) +
      (p.method === "predict"
        ? say("Predictions", p.a + " vs " + p.b + " " + p.unit + " ± " + p.tolerance)
        : "") +
      (p.target != null
        ? say(
            p.method === "series" ? "Target error" : "Target",
            p.target + " " + p.unit + " · " + (p.direction || "Lower") + " is better",
          )
        : "") +
      (p.unit ? say("Minimum gain", p.margin + " " + p.unit) : "") +
      say("Required coverage", p.minimum + (p.method === "series" ? " forecast tests" : " distinct origins"))
    );
  }
  function details(c, index, readOnly) {
    return (
      "<details><summary>" +
      esc(c.key + " · " + (c.withdrawn ? "Withdrawn" : c.verdict)) +
      "</summary>" +
      say("Source", c.source) +
      say("Origin", c.origin) +
      say("Recorded", when(c.at)) +
      (c.observedAt ? say("Observed", when(c.observedAt)) : "") +
      say("Record", c.detail) +
      (c.value != null ? say("Outcome", c.value + (c.baseline != null ? " vs " + c.baseline : "")) : "") +
      (c.probe ? say("Question " + c.probe, c.answer) : "") +
      (c.forecast ? say("Estimate", I.fmt(c.forecast.value) + " vs " + I.fmt(c.forecast.baseline)) : "") +
      (c.loss != null ? say("Absolute errors", I.fmt(c.loss) + " vs " + I.fmt(c.baseLoss)) : "") +
      (c.withdrawn
        ? say("Reason", c.withdrawn.reason)
        : readOnly
          ? ""
          : button("withdraw:" + index, "Withdraw this record")) +
      "</details>"
    );
  }
  function view() {
    const s = active(),
      p = I.current(s),
      a = I.assess(s),
      series = p.method === "series",
      running = s.state === "Active",
      closed = s.state === "Retired";
    const roomLeft = s.cases.length < s.limit && (!s.deadline || Date.now() < s.deadline);
    const canRecord =
      (running || s.state === "Resolved") &&
      roomLeft &&
      !s.binding &&
      !a.held &&
      (!a.questions || a.questions.length);
    const review = attention(s, R)
      ? "Review due"
      : s.next
        ? "Next check " + when(s.next)
        : s.history.at(-1).reason;
    panel(
      "Investigation",
      '<div id="studyView" class="stack">' +
        row(
          button("all", "All investigations") +
            (s.planId && R.logs.some((l) => l.plan?.id === s.planId)
              ? btn("follow:visit:" + s.planId, "Original plan")
              : ""),
        ) +
        "<h3>" +
        esc(s.goal) +
        "</h3>" +
        intro(esc(s.field + " · " + s.state + " · " + review)) +
        box(
          "<strong>" +
            esc(p.channel + " · " + a.finding) +
            "</strong>" +
            (a.summary ? intro(esc(a.summary)) : "") +
            (a.next.startsWith("Next question") ? "<div>" + esc(a.next) + "</div>" : say("Next", a.next)) +
            intro(
              a.tested +
                (a.tested === 1 ? " test" : " tests") +
                " · " +
                a.origins +
                (a.origins === 1 ? " reported origin" : " reported origins") +
                " · " +
                a.excluded +
                " excluded · " +
                s.cases.length +
                " of " +
                s.limit +
                " cases",
            ) +
            (a.tested && !series && p.method !== "rule"
              ? say(
                  "Reported origins",
                  a.yes +
                    " favor the proposal · " +
                    a.no +
                    " favor the alternative · " +
                    a.both +
                    " fit both · " +
                    a.neither +
                    " challenge both",
                )
              : "") +
            (p.channel === "Simulation" || p.channel === "Historical replay"
              ? note(
                  "This finding is limited to " +
                    p.channel.toLowerCase() +
                    ". Check it against fresh observations.",
                )
              : intro(
                  "This is a comparison under the recorded assumptions. Check independence, bias and other explanations before drawing causal conclusions.",
                )) +
            row(
              (running && a.questions ? button("probe", "Register question", !canRecord) : "") +
                (canRecord
                  ? button("add", s.state === "Resolved" ? "Reopen with evidence" : "Add evidence", true)
                  : "") +
                (canRecord && series && ["Simulation", "Historical replay"].includes(p.channel)
                  ? button("replay", "Run a sequence")
                  : "") +
                (running && s.binding ? button("unbind", "Disconnect input") : "") +
                (canRecord && running && p.channel === "Observation" && (series || p.method === "predict")
                  ? button("bind", "Connect input")
                  : "") +
                (running && series && a.forecast && !s.binding
                  ? button("combine", "Combine predictions")
                  : "") +
                (running && I.qualitative(p.method)
                  ? button("watch", s.watch ? "Change source check" : "Watch saved sources")
                  : "") +
                (running ? button("review", "Record review") + btn("follow:research", "Search the web") : ""),
            ),
        ) +
        (a.questions
          ? box(
              intro(
                "The explanations start with equal weight. Questions with greater expected information gain come first. Use independent sources. These weights depend on your inputs and cannot rule out other explanations.",
              ) +
                a.questions
                  .map((t) =>
                    say(
                      "Question " + t.id,
                      t.question +
                        " · Yes under proposal " +
                        t.a +
                        "% vs alternative " +
                        t.b +
                        "% · " +
                        I.fmt(t.gain) +
                        " bits",
                    ),
                  )
                  .join(""),
            )
          : "") +
        (running && s.watch
          ? say("Checking saved files for", s.watch.query) +
            leads(s, R)
              .map(({ file, quote }, i) =>
                box(
                  say("Possible evidence", file.name) +
                    intro(esc(quote)) +
                    row(
                      (canRecord ? button("lead:" + i, "Review passage") : "") +
                        button("skip:" + i, "Set aside"),
                    ),
                ),
              )
              .join("")
          : "") +
        (a.forecast
          ? "<details><summary>How the next estimate was calculated</summary>" +
            a.forecast.model
              .map((m) =>
                say(
                  m.name,
                  I.fmt(m.value) +
                    " " +
                    p.unit +
                    " · " +
                    (100 * m.weight).toFixed(1) +
                    "% weight · " +
                    m.trials +
                    " recent tests",
                ),
              )
              .join("") +
            "</details>"
          : "") +
        "<details><summary>Test " +
        s.versions.length +
        " · " +
        esc(I.methods[p.method]) +
        "</summary>" +
        (s.known ? say("Starting knowledge", s.known) : "") +
        renderPlan(p) +
        say("Review interval", s.interval + " min") +
        (s.deadline ? say("Deadline", when(s.deadline)) : "") +
        (s.binding ? say("Connected", s.binding.id + " · every " + s.binding.interval + " min") : "") +
        "</details>" +
        (s.cases.length
          ? "<details><summary>Evidence and corrections (" +
            s.cases.length +
            ")</summary>" +
            s.cases
              .map((c, i) => details(c, i, closed))
              .reverse()
              .join("") +
            "</details>"
          : "") +
        "<details><summary>Decisions and earlier tests</summary>" +
        s.probes
          .map((t) => say("Question " + t.id, t.question + " · " + t.a + "% vs " + t.b + "%"))
          .join("") +
        s.versions
          .slice(0, -1)
          .map((v, i) =>
            box("<strong>Test " + (i + 1) + " · " + esc(v.channel) + "</strong>" + renderPlan(v)),
          )
          .join("") +
        s.history
          .slice()
          .reverse()
          .map((h) =>
            box(say(h.action, when(h.at)) + say("Test " + h.version, h.reason) + say(h.finding, h.next)),
          )
          .join("") +
        "</details>" +
        row(button("report", "Save Markdown") + button("export", "Save record")) +
        (closed
          ? ""
          : row(
              (roomLeft ? button("revise", "Revise test") : "") +
                (running
                  ? button("state:Paused", "Pause")
                  : roomLeft && !a.held
                    ? button("state:Active", "Resume")
                    : "") +
                (s.state !== "Resolved" ? button("state:Resolved", "Resolve") : "") +
                button("state:Retired", "Retire"),
            )) +
        "</div>",
    );
  }

  const files = () => [
    ...new Map([...R.files, ...R.pending].filter((f) => f.text).map((f) => [f.digest, f])).values(),
  ];
  function add(source, quote = "") {
    const s = active(),
      p = I.current(s);
    context.source = source;
    panel(
      "Record evidence",
      studyForm(
        "add",
        say("Test", p.test) +
          say("Check", p.protection) +
          (!source && files().length ? row(button("find", "Find in attached sources")) : "") +
          (source ? say("Attachment", source.name) : fieldText("Source or record reference", "source")) +
          pair(
            fieldText("Unique case ID", "key", "case-" + (s.cases.length + 1), 160) +
              fieldText("Original study, group or data source", "origin", source?.digest, 160),
          ) +
          intro(
            "Use the same origin for reports from one underlying source. Copied reports do not add independent support.",
          ) +
          fieldText("What happened, and how does it bear on the test?", "detail", quote, 2000) +
          (p.method === "hypotheses"
            ? say("Question", I.inquiry(s).pending[0].question) +
              '<input type="hidden" name="probe" value="' +
              I.inquiry(s).pending[0].id +
              '">' +
              select("Observed answer", "answer", ["Choose an answer", "Yes", "No"])
            : I.qualitative(p.method)
              ? select(
                  "How does it compare?",
                  "verdict",
                  p.method === "rule" ? I.ruleChecks : I.judgments,
                  "Inconclusive",
                )
              : pair(
                  (p.method === "compare"
                    ? numeric("Matched reference (" + esc(p.unit) + ")", "baseline")
                    : "") +
                    numeric(
                      (p.method === "compare" ? "Proposed outcome" : "Observed value") +
                        " (" +
                        esc(p.unit) +
                        ")",
                      "value",
                    ),
                )) +
          select(
            "Quality and protected condition",
            "quality",
            ["Usable", "Uncertain", "Protection failed"],
            "Usable",
          ) +
          intro("Choose Uncertain to exclude a result. A failed protection pauses this investigation."),
        "Record and reconsider",
      ),
    );
    const quality = $("study-add").elements.quality;
    quality.onchange = () => {
      for (const name of ["value", "baseline"]) {
        const control = $("study-add").elements.namedItem(name);
        if (control) control.disabled = quality.value !== "Usable";
      }
    };
  }
  function find() {
    panel(
      "Search this chat",
      studyForm(
        "find",
        fieldText("Word or phrase in attached files", "query", "", 120),
        "Find passages",
        "add",
      ) + '<div id="studyHits" class="stack"></div>',
    );
  }
  function hits(query) {
    const found = [];
    for (const f of files()) {
      const text = f.text,
        at = text.toLowerCase().indexOf(query.trim().toLowerCase());
      if (at < 0) continue;
      found.push({ f, quote: text.slice(Math.max(0, at - 120), at + 280) });
      if (found.length === 20) break;
    }
    context.hits = found;
    $("studyHits").innerHTML =
      found
        .map(({ f, quote }, i) => box(say(f.name, quote) + button("quote:" + i, "Use this passage")))
        .join("") || intro("No matching passages. Try another phrase.");
  }
  function replayForm() {
    panel(
      "Run a sequence",
      studyForm(
        "replay",
        intro(
          "Use one complete, evenly spaced sequence, oldest first. Each estimate is scored before the next value becomes available.",
        ) +
          fieldText("Dataset and revision", "source", "", 120) +
          '<label class="field">Values separated by spaces or commas<textarea name="values" required maxlength="32000" rows="5"></textarea></label>' +
          intro(
            "You can also paste one numeric column from a spreadsheet. Exclude headers. Missing values must be resolved first.",
          ),
        "Run tests",
      ),
    );
  }
  function bind() {
    const p = I.current(active());
    const options = R.sensors.filter(
      (x) => x.id && x.unit === p.unit && !x.closed && canRetain(x) && x.retain === "Private history",
    );
    panel(
      "Connect an observation",
      intro(
        "Each scheduled review copies the latest fresh reading into the investigation. A gap or revoked permission pauses the test. Measurements already copied remain part of the evidence until this chat is removed.",
      ) +
        say("Required unit", p.unit) +
        (options.length
          ? studyForm(
              "bind",
              '<label class="field">Retained input<select name="sensor">' +
                options
                  .map(
                    (x) => '<option value="' + esc(x.id) + '">' + esc(x.name + " · " + x.unit) + "</option>",
                  )
                  .join("") +
                "</select></label>" +
                numeric("Minutes between readings while connected", "interval", 1, 'min="1" max="525600"') +
                check("I approve retaining these scheduled measurements with this investigation.", "approve"),
              "Connect input",
            )
          : note("There are no eligible inputs in this chat. Use a matching unit and Private history.") +
            row(btn("sensors", "Open sensors") + button("view", "Back"))),
    );
  }
  function combine() {
    const s = active(),
      t = I.task(s);
    panel(
      "Combine predictions",
      intro(
        "Send a task file to a device you trust. It contains the study ID, test and step numbers, evidence kind, unit and deadline. Agree separately on the quantity, horizon and cutoff. Keep the outcome hidden until estimates are in.",
      ) +
        say("Next step", t.step + " · " + t.unit) +
        row(button("task", "Save task file") + button("worker", "Make a prediction on this device")) +
        s.offers
          .map((o) => say(o.site, o.value + " " + t.unit + " · " + o.count + " earlier records"))
          .join("") +
        studyForm(
          "offer",
          intro(
            "Include a prediction only if you trust the source. Site names and training counts are self-reported. This is local analysis and grants no access to a device.",
          ) +
            '<label class="field">Prediction file<input type="file" name="prediction" accept=".json" required></label>' +
            check("I checked the source, cutoff and measurement definition.", "approve"),
          "Include estimate",
        ),
    );
    previewFile("study-offer", (data) => {
      const next = I.transition(s, { type: "offer", offer: data });
      const estimate = next.offers.at(-1);
      return estimate.site + " · " + estimate.value + " " + t.unit + " · " + estimate.count + " prior values";
    });
  }
  function previewFile(id, describe) {
    const f = $(id),
      file = f.querySelector('input[type="file"]'),
      approval = f.elements.approve;
    const summary = document.createElement("small");
    summary.setAttribute("role", "status");
    file.parentElement.after(summary);
    approval.disabled = true;
    file.onchange = async () => {
      const selected = file.files[0];
      approval.checked = false;
      approval.disabled = true;
      summary.textContent = "";
      if (!selected) return;
      try {
        const data = await readFile(selected);
        if (!f.isConnected || file.files[0] !== selected) return;
        summary.textContent = describe(data);
        approval.disabled = false;
      } catch (e) {
        if (f.isConnected && file.files[0] === selected) summary.textContent = e.message;
      }
    };
  }
  function worker() {
    panel(
      "Make a local prediction",
      studyForm(
        "worker",
        intro(
          "Choose an invitation from the coordinating device. Only the resulting estimate, count, site label and task details will be saved in the reply. Do not share sensitive predictions.",
        ) +
          '<label class="field">Task file<input type="file" name="invitation" accept=".json" required></label>' +
          fieldText("Site label", "site", "", 80) +
          '<label class="field">Earlier values in order<textarea name="values" maxlength="32000" required rows="5"></textarea></label>' +
          check("I checked the agreed unit, case and cutoff, and can share this estimate.", "approve"),
        "Save prediction",
        "all",
      ),
    );
    previewFile("study-worker", (data) => {
      const t = I.invitation(data);
      return (
        t.channel +
        " · " +
        t.id +
        " · Test " +
        t.version +
        " · Step " +
        t.step +
        " · " +
        t.unit +
        (t.deadline ? " · Due " + when(t.deadline) : "")
      );
    });
  }
  function commit(s) {
    const list = (R.studies ??= []);
    const index = list.findIndex((study) => study.id === s.id);
    if (index < 0) list.push(s);
    else list[index] = s;
    context = { room: R, id: s.id };
    view();
    FollowUp.refresh();
    save().catch(error);
  }
  function act(op, k) {
    if (op === "all") return all();
    if (op === "new") return start();
    if (op === "worker") return worker();
    if (op === "from") {
      const plan = R.logs.find((l) => l.plan?.id === k)?.plan;
      assert(plan, "Reopen the original plan.");
      return start(plan);
    }
    if (op === "method") return setup({ method: k });
    if (op === "example") {
      context = { room: R };
      return setup(examples[+k]);
    }
    if (op === "demo") {
      const s = I.create({
        ...examples.find((e) => e.method === "series"),
        ...seriesLabels,
        channel: "Simulation",
        interval: 1440,
        limit: 100,
        id: random(12),
      });
      return commit(I.replay(s, [10, 12, 14, 16, 18, 20, 22, 24, 26, 19, 16, 13], "Synthetic demand"));
    }
    if (op === "open") {
      const record = entries().find((e) => e.s.id === k);
      assert(record, "Investigation unavailable.");
      if (record.room !== R) {
        if (S() || currentTask) return confirmLeaving("study:open:" + k);
        switchRoom(record.room);
      }
      context = { room: R, id: k };
      return view();
    }
    const s = active(),
      p = I.current(s);
    switch (op) {
      case "view":
        return view();
      case "report":
        return download("Investigation.md", I.report(s), "text/markdown");
      case "export":
        return download("Investigation.json", s);
      case "add":
        return add();
      case "probe":
        return panel(
          "Register a question",
          studyForm(
            "probe",
            say("Proposal", p.proposal) +
              say("Alternative", p.alternative) +
              fieldText("What yes or no question could you check?", "question", "", 400) +
              intro(
                "Before checking the outcome, enter how often you expect Yes under each explanation, from 1% to 99%. Add several questions to compare their expected information gain.",
              ) +
              pair(
                numeric("If the proposal holds (%)", "chanceA") +
                  numeric("If the alternative holds (%)", "chanceB"),
              ),
            "Register question",
          ),
        );
      case "watch":
        return panel(
          "Check for new sources",
          studyForm(
            "watch",
            intro(
              "Look for this phrase in existing and future files saved with this chat. New matches appear under My work for you to assess. Draft attachments are excluded. Nothing is sent to a search provider.",
            ) +
              fieldText("Word or phrase", "query", s.watch?.query, 120, false) +
              intro("Leave blank to stop watching."),
            "Save source check",
          ),
        );
      case "lead": {
        const hit = leads(s, R)[+k];
        return add(hit.file, hit.quote);
      }
      case "skip": {
        const { file } = leads(s, R)[+k];
        context.change = { type: "skip", digest: file.digest };
        return panel(
          "Set this source aside",
          studyForm(
            "decision",
            say("File", file.name) + fieldText("Why exclude this source?", "reason"),
            "Set aside",
          ),
        );
      }
      case "find":
        return find();
      case "quote": {
        const hit = context.hits[+k];
        return add(hit.f, hit.quote);
      }
      case "bind":
        return bind();
      case "unbind":
        return commit(I.transition(s, { type: "unbind", reason: "Disconnected by user" }));
      case "combine":
        return combine();
      case "task":
        return download("Forecast-task.json", I.task(s));
      case "replay":
        return replayForm();
      case "revise":
        return setup(p, true);
      case "review":
        context.change = { type: "review" };
        return panel(
          "Review the finding",
          studyForm(
            "decision",
            say("Current finding", I.assess(s).finding) +
              fieldText("What remains open, and what would change the decision?", "reason", "", 1200),
            "Save review",
          ),
        );
      case "state":
      case "withdraw": {
        context.change = op === "state" ? { type: op, state: k } : { type: op, key: s.cases[+k].key };
        const title = op === "state" ? k : "Withdraw record";
        return panel(
          title,
          studyForm(
            "decision",
            intro(
              k === "Retired"
                ? "Retirement is permanent. Your record remains readable."
                : op === "withdraw"
                  ? "This pauses the test. Dependent later forecasts are excluded. The original evidence remains in the history."
                  : "Record your reasoning, uncertainty and any conditions for reopening.",
            ) + fieldText("Reason or conclusion", "reason", "", 1200),
            "Confirm",
          ),
        );
      }
    }
  }
  const values = (text) => {
    assert(!/(^,|,$|,\s*,)/.test(text.trim()), "Resolve missing values first.");
    return text.trim().split(/[\s,]+/);
  };
  async function submit(f) {
    const d = Object.fromEntries(new FormData(f));
    const room = R;
    if (f.id === "study-worker") {
      assert(d.approve, "Review the sharing conditions.");
      const t = await readFile(d.invitation);
      if (!f.isConnected || R !== room) return;
      const response = I.offer(t, d.site, values(d.values));
      download("Prediction.json", response);
      return all();
    }
    assert(context?.room === R, "The active chat changed.");
    if (f.id === "study-create" || f.id === "study-revise") {
      const args = { ...d, method: context.method, ...(context.method === "series" ? seriesLabels : {}) };
      if (f.id === "study-create") {
        const s = I.create({ ...args, id: random(12), deadline: d.deadline ? Date.parse(d.deadline) : null });
        if (context.plan) s.planId = context.plan.id;
        return commit(s);
      }
      const s = active();
      return commit(I.transition(s, { ...args, type: "revise", protection: I.current(s).protection }));
    }
    const s = active(),
      p = I.current(s);
    switch (f.id) {
      case "study-find":
        return hits(d.query);
      case "study-probe":
        return commit(I.transition(s, { ...d, type: "probe" }));
      case "study-watch":
        return commit(I.transition(s, { type: "watch", query: d.query.trim() }));
      case "study-decision":
        return commit(I.transition(s, { ...context.change, reason: d.reason }));
      case "study-add": {
        const f = context.source;
        return commit(
          I.transition(s, {
            ...d,
            type: "observe",
            unit: p.unit,
            source: f?.name || d.source,
            digest: f?.digest,
          }),
        );
      }
      case "study-replay":
        return commit(I.replay(s, values(d.values), d.source));
      case "study-bind": {
        const x = R.sensors.find((x) => x.id === d.sensor);
        assert(
          d.approve && x && canRetain(x) && !x.closed && x.retain === "Private history",
          "Check the selected input and approve retention.",
        );
        assert(
          !x.until || Date.now() + Number(d.interval) * 60000 < x.until,
          "Choose an interval within the input lifetime or renew the input.",
        );
        return commit(
          I.transition(s, { type: "bind", id: x.id, sequence: x.count, unit: x.unit, interval: d.interval }),
        );
      }
      case "study-offer": {
        assert(d.approve, "Check the source and case first.");
        const offer = await readFile(d.prediction);
        if (!f.isConnected || R !== room) return;
        assert(active() === s, "Test changed. Reopen the investigation.");
        return commit(I.transition(s, { type: "offer", offer }));
      }
    }
  }
  function refresh() {
    if (!$("nextWork")) return;
    let changed = false;
    for (const { room, s } of entries()) {
      if (!I.due(s)) continue;
      const sensor = room.sensors.find((x) => x.id === s.binding?.id);
      try {
        const next = I.tick(s, sensor);
        room.studies[room.studies.indexOf(s)] = next;
        changed = true;
        if (context?.id === s.id && $("studyView") && modal.open && !modal.querySelector("details[open]"))
          view();
      } catch (e) {
        error(e);
      }
    }
    if (changed) save().catch(error);
  }
  return { act, submit, clear, refresh, dueCount };
})();
