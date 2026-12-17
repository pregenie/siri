"use strict";
// Plans belong to the originating turn in the current workspace. Existing save/lock/delete
// behavior applies to all of the evidence, decisions and review history.
const FollowUp = (() => {
  const { due, rank, progress, number, normalized, validate } = Inquiry;
  const day = 86400000,
    stamp = (t) => new Date(t).toLocaleString(),
    local = (t) => new Date(t - new Date(t).getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const list = () =>
    rooms.flatMap((room) =>
      room.logs.flatMap((log, j) => (log.plan ? [{ room, log, j, p: log.plan }] : [])),
    );
  const pending = () => list().filter((x) => due(x.p, x.room));
  const byReview = (a, b) =>
    Number(!!due(b.p, b.room)) - Number(!!due(a.p, a.room)) ||
    Number(b.p.state === "Active") - Number(a.p.state === "Active") ||
    a.p.next - b.p.next;
  function upcoming() {
    const next = list()
      .filter((x) => x.p.state === "Active")
      .sort(byReview)[0];
    if (!next) return "";
    return item(
      "follow:visit:" + next.p.id,
      "clock",
      next.p.goal,
      due(next.p, next.room) || "Review " + new Date(next.p.next).toLocaleDateString(),
    );
  }
  const notified = new WeakMap();
  let context = null;
  function refresh() {
    if (!$("nextWork")) return;
    ResearchUI.refresh();
    const queue = pending();
    const total = queue.length + ResearchUI.dueCount();
    document.querySelectorAll(".workDue").forEach((el) => {
      el.textContent = total ? total + " due" : "";
    });
    const upcomingWork = $("nextWork");
    if (!upcomingWork.contains(document.activeElement)) upcomingWork.innerHTML = upcoming();
    for (const { p, room } of queue) {
      const reason = due(p, room),
        key = p.next + reason + p.history.length;
      if (notified.get(p) === key) continue;
      notified.set(p, key);
      if (p.notify && window.Notification?.permission === "granted") {
        try {
          new Notification("Sifris · A saved question needs review");
        } catch {
          /* in-app indicator remains */
        }
      }
      if (!modal.open && !document.hidden) tell("A saved question needs review. Open My work.");
    }
  }
  window.addEventListener("pageshow", refresh);
  document.addEventListener("visibilitychange", refresh);
  setInterval(refresh, 15000);
  const action = (op, label, icon = "", primary = false) =>
    btn("follow:" + op, esc(label), icon, primary ? "action primary" : "action");
  const row = (content) => '<div class="row wrap">' + content + "</div>";
  const msg = (text) => intro(esc(text));
  const line = (label, text) => "<div><b>" + esc(label) + "</b> · " + esc(text) + "</div>";
  const text = (label, id, v = "", required = true) =>
    field(label, id, v, "text", 'maxlength="900"' + (required ? " required" : ""));
  const num = (label, id, v = "", required = true) =>
    field(
      label,
      id,
      v,
      "number",
      'step="any" min="-1000000000000" max="1000000000000"' + (required ? " required" : ""),
    );
  const when = (label, id, t) => field(label, id, local(t), "datetime-local", "required");
  const history = (p, entry) => p.history.push({ at: Date.now(), entry });
  const allFiles = () => [...new Map([...R.files, ...R.pending].map((f) => [f.digest, f])).values()];
  const record = (f, label) => ({
    name: f.name,
    digest: f.digest,
    quote: label || f.text.slice(0, 360),
    at: f.at,
  });
  function files(label, id, includeNone = true) {
    return (
      '<label class="field">' +
      esc(label) +
      '<select name="' +
      id +
      '" ' +
      (includeNone ? "" : "required") +
      '><option value="">' +
      (includeNone ? "None" : "Choose a record") +
      "</option>" +
      allFiles()
        .map(
          (f) =>
            '<option value="' +
            esc(f.digest) +
            '">' +
            esc(f.name + " · " + f.digest.slice(0, 8)) +
            "</option>",
        )
        .join("") +
      "</select></label>"
    );
  }
  function keep(digest) {
    const f = allFiles().find((x) => x.digest === digest);
    if (f && !R.files.some((x) => x.digest === digest)) R.files.push(f);
    return f;
  }
  function active() {
    assert(context && context.room === R && R.logs.includes(context.log), "Reopen the original chat.");
    return context;
  }
  function panel(title, html) {
    show(title, '<div class="stack inquiry">' + html + "</div>", "layers", true);
  }
  function formPage(title, id, content, label, back = "home") {
    panel(title, form("follow-" + id, content, label, "follow:" + back));
  }
  function clear() {
    context = null;
  }
  function all() {
    context = null;
    const entries = list().sort(byReview);
    panel(
      "My work",
      msg("Choose Follow up under an answer to keep working on it. Due reviews appear first.") +
        row(
          action("research", "Research a question", "book-open") +
            btn("study:all", "Investigations" + (ResearchUI.dueCount() ? " · review due" : ""), "layers", "action primary") +
            action("library", "Review learning", "layers"),
        ) +
        (entries
          .map((x) =>
            box(
              (x.room.name === x.p.goal
                ? "<strong>" + esc(x.p.goal) + "</strong>"
                : line(x.room.name, x.p.goal)) +
                (x.p.reviews.length ? line("Latest review", x.p.reviews.at(-1).summary) : "") +
                (x.p.state === "Active"
                  ? line(
                      "Next",
                      x.p.steps.find((s) => !s.done)?.what || gaps(x.log, x.p)[0] || "Review progress",
                    )
                  : "") +
                line(
                  x.p.state,
                  due(x.p, x.room) || (x.p.state === "Active" ? stamp(x.p.next) : x.p.reason),
                ) +
                action("visit:" + x.p.id, "Open question", "message-square", !!due(x.p, x.room)),
            ),
          )
          .join("") || note("No saved questions yet.")),
    );
  }
  function open(j) {
    const log = R.logs[j];
    assert(log && !log.pending && !privateReply(log), "Choose a completed, non-account answer.");
    context = { room: R, j, log, p: log.plan };
    if (!log.plan) return setup();
    home();
  }
  function setup() {
    const { log, p } = active();
    const defaultDue = Date.now() + 7 * day;
    const bindings = R.sensors.filter(
      (s) => s.retain !== "Erase on stop" && !s.closed && s.adapter !== "replay",
    );
    formPage(
      p ? "Revise the objective" : "How can I help next?",
      "setup",
      (p ? line("Original question", log.question) : btn("dismiss", "I only needed the answer", "check")) +
        select(
          "Next step",
          "purpose",
          ["Investigate a question", "Improve an outcome"],
          p?.purpose ||
            (/^help me improve\b/i.test(log.question) ? "Improve an outcome" : "Investigate a question"),
        ) +
        text("What would you like to accomplish?", "goal", p?.goal || log.question.slice(0, 900)) +
        when("Review in Sifris on", "next", p?.next || defaultDue) +
        msg(
          "Sifris will flag this question here when you return. A reminder never starts an external search.",
        ) +
        '<details class="planDetails"' +
        (p ? " open" : "") +
        '><summary>Success criteria, limits and reminders</summary><div class="stack">' +
        text("How will you know it worked?", "success", p?.success, false) +
        text("Which limits must hold? Include time or resources.", "limits", p?.limits, false) +
        '<div class="pair">' +
        num("Starting point", "start", p?.start, false) +
        num("Target", "target", p?.target, false) +
        "</div>" +
        text("What are you measuring, and in what unit?", "metric", p?.metric, false) +
        text("Unit for comparing records, such as g", "unit", p?.unit, false) +
        num("Maximum cost per option, if limited", "budget", p?.budget ?? "", false) +
        field("Target date, if known", "horizon", p?.horizon ? local(p.horizon) : "", "datetime-local") +
        text("Which missing evidence could change the answer?", "missing", p?.missing, false) +
        check("Also review when new files enter this chat", "watch", p?.watch ?? true) +
        (bindings.length
          ? '<label class="field">Also follow a retained sensor<select name="binding"><option value="">None</option>' +
            bindings
              .map(
                (s) =>
                  '<option value="' +
                  esc(s.id) +
                  '" ' +
                  (s.id === p?.binding ? "selected" : "") +
                  ">" +
                  esc(s.name + " · " + s.unit) +
                  "</option>",
              )
              .join("") +
            "</select></label>"
          : "") +
        check("Also allow a generic browser notification while Sifris is running", "notify", p?.notify) +
        "</div></details>",
      p ? "Save changes" : "Add to My work",
      p ? "home" : "all",
    );
  }
  function gaps(log, p) {
    const missing = [p.missing].filter(Boolean);
    if (!p.success) missing.push("How will you know this is solved?");
    if (!p.evidence.length)
      missing.push(
        "What original record can you supply? The answer cannot be checked against its inputs yet.",
      );
    if (p.purpose === "Improve an outcome" && ![p.start, p.target].every(number))
      missing.push(
        "What starting value and target define progress? A recommendation cannot be measured yet.",
      );
    if (p.purpose === "Improve an outcome" && p.options.length < 2)
      missing.push(
        "What alternative could satisfy the same limits? A comparison needs at least two options.",
      );
    if (p.options.some((o) => !o.test || o.test.verdict !== "Supported"))
      missing.push("Which separate test could check each prediction? Untested options remain provisional.");
    if (p.selected != null && !p.steps.length) missing.push("Who will try the selected option, and when?");
    if (log.concerns?.length) missing.push(...log.concerns);
    return missing;
  }
  function home() {
    const { p, log } = active();
    if (!p) return setup();
    const why = due(p, R),
      running = p.state === "Active",
      sorted = rank(p);
    const winner = sorted.find((o) => o.fits && o.verified);
    const latest = p.reviews.at(-1);
    const observed = R.sensors
      .find((s) => s.id === p.binding && s.retain !== "Erase on stop")
      ?.samples.at(-1);
    panel(
      "Question and plan",
      row(action("all", "All questions") + action("export", "Save Markdown", "file-down") +
        btn("study:from:" + p.id, "Investigate", "book-open")) +
        (R.studies || []).filter(s => s.planId === p.id).map(s =>
          item("study:open:" + s.id, "book-open", s.goal, s.state + " · " + Investigation.assess(s).finding)
        ).join("") +
        line("Question", log.question) +
        line("Objective", p.goal) +
        "<details><summary>Original answer and sources</summary>" +
        log.parts.map((x) => line(x.kind, x.text)).join("") +
        "</details>" +
        (log.disagreement
          ? box(
              line("Original disputed response", log.disagreement.original) +
                line("Evidence check", log.disagreement.reason) +
                line(
                  "Fresh arithmetic controls",
                  log.disagreement.score.fixed +
                    " corrected · " +
                    log.disagreement.score.lost +
                    " previously correct lost · " +
                    log.disagreement.score.missed +
                    " still wrong",
                ) +
                action("replay", "Repeat evidence check"),
            )
          : "") +
        (why ? note(esc(why) + " · " + action("review", "Review now", "activity", true)) : "") +
        line(
          p.state,
          running
            ? "Next review " + stamp(p.next) + " · in Sifris" + (p.notify ? " and browser" : "")
            : p.reason,
        ) +
        (running && !p.success
          ? form(
              "follow-success",
              text("How will you know this is solved?", "success"),
              "Save answer",
              "follow:all",
            )
          : "") +
        (p.success ? line("Success", p.success + (p.horizon ? " by " + stamp(p.horizon) : "")) : "") +
        (p.limits ? line("Constraints", p.limits) : "") +
        (p.budget != null && p.budget !== "" ? line("Cost ceiling", p.budget) : "") +
        (p.unit ? line(p.metric, p.start + " → " + p.target + " " + p.unit) : "") +
        (latest ? line("Latest review", latest.summary) : "") +
        (observed ? line("Retained reading", observed.value + " · " + stamp(observed.at)) : "") +
        row(
          (running
            ? action("setup", "Revise or reschedule") + action("review", "Log a result", "activity", true)
            : "") + action("state", running ? "Pause or retire" : "Change status"),
        ) +
        box(
          "<b>What we know</b>" +
            (p.evidence.map((e) => line(e.name, e.quote)).join("") || msg("No source linked yet.")) +
            (p.sources.length ? sourceView(p.sources) : "") +
            "<b>What could change the decision</b>" +
            gaps(log, p).map(msg).join("") +
            (running
              ? row(action("add", "Add evidence") + action("search", "Research options", "book-open"))
              : ""),
        ) +
        box(
          "<b>Possible solutions</b>" +
            msg(
              "First check the baseline against a second record. If the records cover comparable periods, try one reversible change and hold the other conditions steady. If they differ, investigate coverage before acting.",
            ) +
            (p.suggestion ? line("Proposed alternatives · unverified", p.suggestion) : "") +
            (running
              ? row(
                  ((localEngine(p.goal) || (hosted && R.mode !== "Evidence")) && R.mode !== "Node"
                    ? action("suggest", "Generate alternatives", "bot")
                    : btn("models", "Choose local AI for suggestions", "bot")) +
                    (number(p.start) && number(p.target) && p.unit
                      ? action("option", "Add an option")
                      : action("setup", "Set a baseline and target to compare options")) +
                    action("attach", "Attach record", "paperclip"),
                )
              : "") +
            (sorted.length
              ? msg(
                  "Options that meet the limits come first, then supported predictions, smaller projected gap and lower cost. Recheck assumptions before choosing.",
                ) +
                line(
                  "Recommendation",
                  winner
                    ? winner.name + " has the strongest eligible result under these criteria."
                    : "Gather a separate test before committing to a solution.",
                )
              : "") +
            sorted
              .map((o, n) =>
                box(
                  line(n + 1 + ". " + o.name, o.how) +
                    line("Needs and trade-offs", o.trade) +
                    line(
                      "Expected",
                      o.expected +
                        " " +
                        p.unit +
                        " · gap " +
                        o.gap +
                        " · cost " +
                        o.cost +
                        " · " +
                        (o.fits
                          ? "within declared limits"
                          : o.test?.verdict === "Refuted"
                            ? "prediction refuted"
                            : "outside limits"),
                    ) +
                    line("Basis", o.basis?.name || "Assumption only") +
                    line("Test", o.test ? o.test.verdict + " · " + o.test.reason : "Unverified") +
                    (p.selected === o.index ? note("Selected") : "") +
                    (running
                      ? row(
                          action("test:" + o.index, "Check prediction") +
                            (o.fits && o.test?.verdict !== "Refuted"
                              ? action("choose:" + o.index, "Select for trial")
                              : ""),
                        )
                      : ""),
                ),
              )
              .join(""),
        ) +
        box(
          "<b>Action plan</b>" +
            (p.selected != null
              ? line("Selected", p.options[p.selected].name)
              : msg("Select an eligible option to plan a trial.")) +
            p.steps
              .map(
                (s, j) =>
                  line(s.what, s.how + " · " + s.who + " · " + s.resources + " · " + stamp(s.by)) +
                  (s.done
                    ? msg("Completed " + stamp(s.done))
                    : running
                      ? action("done:" + j, "Mark done")
                      : ""),
              )
              .join("") +
            (running && p.selected != null ? action("step", "Add step") : ""),
        ) +
        row(
          action("learn", "Check a claim or remember a preference") + action("library", "Review learning"),
        ) +
        "<b>What changed</b>" +
        [...p.history]
          .reverse()
          .map((h) => line(stamp(h.at), h.entry))
          .join(""),
    );
  }
  function sourceView(sources) {
    return (
      sources
        .map((s, i) =>
          box(
            line("Source " + (i + 1), s.title) +
              msg(s.url) +
              (s.kind === "wiby"
                ? '<p>Search by <a href="https://wiby.me/" target="_blank" rel="noreferrer noopener">wiby.me</a></p>'
                : "") +
              line("Published", s.published || "Unknown") +
              line("Retrieved", s.retrieved) +
              (s.original ? line("Original", s.original) : "") +
              msg(s.text.slice(0, 800)),
          ),
        )
        .join("") + Inquiry.compare(sources).map(msg).join("")
    );
  }
  const canResearch = () =>
    hosted ? hosted.research() : node && !!session && sessionUntil > now() && !!me && allowed("inputs.send") && allowed("research.read");
  function research(inPlan, index) {
    if (!inPlan) context = null;
    const log = inPlan ? active().log : R.logs[index];
    if (log) assert(!privateReply(log), "Account records stay private.");
    if (!canResearch()) {
      return panel(
        "Research a question",
        note(
          hosted ? "This public service has not enabled external research." : !node
            ? "Web research is available on your local node. You can work with saved sources here."
            : !session || sessionUntil <= now() || !me
              ? "Unlock your Sifris ID on this node to approve a search."
              : "Allow input and research access under Devices & permissions to search.",
        ) +
          row(
            (inPlan
              ? action("add", "Link local evidence", "paperclip", true)
              : go("attach", "Attach a local source", "paperclip")) +
              (node
                ? btn("owner", "My Sifris ID", "shield-check")
                : btn("workspaceHelp", "Open local workspace", "hard-drive")) +
              (inPlan ? action("home", "Back to plan") : btn("focus", "Ask locally")),
          ),
      );
    }
    formPage(
      "Research a question",
      "search",
      msg(
        "Send only the public query or URL you enter. No conversation or attachment is included. The node also checks the approved provider session for each request.",
      ) +
        select("Source", "kind", [
          "Web · Wiby",
          "Web · DuckDuckGo",
          "Website · HTTPS address",
          "Studies · Europe PMC",
          "Food · USDA FoodData Central",
          "Journals · Crossref",
          "Encyclopedia · Wikipedia",
          "Web · Brave Search",
        ]) +
        field(
          "Public search terms or HTTPS URL",
          "query",
          (log?.question ?? R.draft).slice(0, 1800),
          "text",
          'required maxlength="1800"',
        ) +
        note("Edit out private details. Approve only what you want sent to this service."),
      "Approve and search once",
      inPlan ? "home" : "all",
    );
  }
  function compareSources(rows) {
    const prior = context?.p?.sources || [];
    panel(
      "Review research",
      note("Search excerpts may omit important context. Read the original before applying a claim.") +
        sourceView([...prior, ...rows]) +
        form(
          "follow-sources",
          rows.map((s, j) => check("Keep " + esc(s.title), "result" + j, true)).join(""),
          context ? "Link selected evidence" : "Attach to Chat",
          "follow:" + (context ? "home" : "all"),
        ),
    );
  }
  const results = new WeakMap();
  function trial(id) {
    const { p } = active();
    const o = p.options[id];
    formPage(
      "Test a prediction",
      "test",
      field("Index", "idx", id, "hidden") +
        line("Prediction", o.expected + " " + p.unit + " · " + o.name) +
        msg(
          "Use a separate test record. Sifris recalculates the column and compares the result to the prediction. A matching trial checks that trial only.",
        ) +
        files("Separate test record", "file", false) +
        text("Column or quantity to total", "column", p.metric) +
        text("How was the test run? Include coverage and limitations.", "method") +
        check(
          "The test is independent of the option’s source and uses the same unit and period",
          "independent",
        ),
      "Check record",
    );
  }
  function step() {
    const { p } = active();
    formPage(
      "Plan a step",
      "step",
      line("Trial", p.options[p.selected].name) +
        text("What will happen?", "what") +
        text("How?", "how") +
        text("Who will do it?", "who") +
        text("Resources needed", "resources") +
        when("Due", "by", p.next),
      "Save step",
    );
  }
  function review() {
    const { p } = active();
    const sensor = R.sensors.find((s) => s.id === p.binding && !s.closed && s.retain !== "Erase on stop");
    const sample = sensor?.samples.at(-1);
    const fresh = sample && sample.at > p.checked && sensor.unit === p.unit;
    formPage(
      "Review the original objective",
      "review",
      line("Objective", p.goal) +
        line("Success", p.success) +
        line("Investigation", p.missing) +
        (p.selected != null ? line("Trial", p.options[p.selected].name) : "") +
        (sample
          ? line(
              sensor.name,
              sample.value +
                " " +
                sensor.unit +
                " · " +
                stamp(sample.at) +
                (fresh ? " · confirm below" : " · check time and units"),
            )
          : "") +
        num("Observed result " + esc(p.unit), "value", fresh ? sample.value : "", false) +
        when("Observed at", "observed", fresh ? sample.at : Date.now()) +
        files("Supporting record", "file") +
        text("Column to recalculate, if applicable", "column", p.metric, false) +
        text("What worked, what changed or what is missing?", "result") +
        text("Obstacles and possible explanations, if known", "obstacles", "", false) +
        check("I checked this observation against the source and success criteria", "verified") +
        select("Decision", "decision", ["Continue", "Revise", "Investigate alternatives", "Resolve"]) +
        text("What should be checked next?", "missing", p.missing, false) +
        when("Next review if still open", "next", Date.now() + 7 * day),
      "Record review",
    );
  }
  function state() {
    const { p } = active();
    formPage(
      "Follow-up status",
      "state",
      msg(
        "Resolution requires an evidence review. Suspending or retiring stops reminders. Record the condition for resuming.",
      ) +
        select("Status", "state", p.state === "Active" ? ["Suspended", "Retired"] : ["Active", "Retired"]) +
        text("Why, and what would prompt a return?", "reason") +
        when("Next review if resuming", "next", Date.now() + 7 * day),
      "Save status",
    );
  }
  function recalc(f, column) {
    if (!f || !column) return null;
    return SiriAnalysis.passages(f, "total " + column).refs.find((x) => x.kind === "Calculated");
  }
  function savePlan(entry) {
    const { p } = active();
    if (entry) history(p, entry);
    update();
    home();
  }
  function invalidate(p, reason) {
    p.flag = reason;
    for (const o of p.options) if (o.test) o.test = { verdict: "Unresolved", reason };
    history(p, reason);
  }

  // Only explicit opt-ins are recalled. Factual lessons remain tied to their exact digest.
  function lessons() {
    return rooms.flatMap((room) =>
      room.logs.flatMap((log, j) => {
        const p = log.plan || log.notes;
        return (p?.learning || []).map((lesson) => ({ room, log, j, p, lesson }));
      }),
    );
  }
  function matching(q, lesson) {
    return !!normalized(lesson.scope) && normalized(q).includes(normalized(lesson.scope));
  }
  function recall(question, refs) {
    if (R.memory === false) return [];
    return lessons()
      .filter(
        ({ lesson: a }) =>
          a.reuse && matching(question, a) && (!a.digest || refs.some((r) => r.digest === a.digest)),
      )
      .slice(-3)
      .map(({ lesson: a }) => ({
        name: "Saved " + a.kind,
        kind: a.verdict,
        lesson: a.id,
        digest: a.digest || a.id,
        quote:
          a.verdict === "Refuted"
            ? "Do not repeat the disputed total. " + a.reason
            : a.verdict === "Unresolved"
              ? "Open question. " + a.falsifier
              : a.claim + " · " + a.reason,
      }));
  }
  function qualify() {
    const seed = crypto.getRandomValues(new Uint32Array(24));
    const score = Inquiry.qualify(
      (text) => SiriAnalysis.passages({ text, name: "fresh.txt", digest: "control" }, "total freight").refs,
      seed,
    );
    return { ...score, seed: [...seed] };
  }
  function audit(l, text) {
    const check = Inquiry.checkedAnswer(text, l.refs);
    if (check) {
      const score = qualify();
      l.disagreement = { ...check, score, at: Date.now() };
      const generated = l.parts.at(-1);
      generated.text = score.pass
        ? check.answer
        : "The proposed answer conflicts with the calculation. Review the source lines.";
      generated.kind = score.pass ? "Recalculated" : "Unresolved";
      l.concerns = [check.reason];
      l.parts.push({
        kind: "Evidence correction",
        text: check.reason + " Review the original under Follow up.",
      });
      return;
    }
    const flags = Inquiry.audit(text, l.refs);
    if (flags.length) {
      l.concerns = flags;
      l.parts.push({ kind: "Evidence check", text: flags.join(" ") });
    }
  }
  function learn(id) {
    const { p, log } = active();
    const a = p.learning?.find((x) => x.id === id);
    formPage(
      "Learn from this conversation",
      "learn",
      line("From", log.question) +
        msg(
          "A preference is a personal instruction. A file total can be checked against the original rows. Other factual claims stay unresolved until there is a test. No sharing or model training is enabled here.",
        ) +
        field("Editing", "edit", id || "", "hidden") +
        select(
          "Type",
          "kind",
          ["File total", "Quoted source", "Open factual claim", "Preference", "Goal"],
          a?.kind || (!log.plan ? "Preference" : undefined),
        ) +
        text(
          "Claim, exact quotation, preference or goal",
          "claim",
          a?.claim || log.correction?.proposal || "",
        ) +
        text("Use only for questions containing this phrase", "scope", a?.scope) +
        text("Source and conditions", "source", a?.source || "This conversation") +
        text("What observation could disprove or change it?", "falsifier", a?.falsifier) +
        files("Source record for a total or quotation", "file") +
        files("Original publication if the quotation was copied", "original") +
        text("Column or quantity to total", "column", a?.column, false) +
        num("Claimed total", "expected", a?.expected, false) +
        text("Claimed unit", "unit", a?.unit, false) +
        (a ? text("What caused the error? Include the original source.", "cause") : "") +
        check("Reuse this lesson in matching local chats in this workspace", "reuse", a?.reuse),
      "Save and check",
      log.plan ? "home" : "library",
    );
    const fields = $("follow-learn").elements;
    const configure = () => {
      const kind = fields.kind.value;
      const total = kind === "File total",
        quote = kind === "Quoted source";
      const personal = ["Preference", "Goal"].includes(kind);
      for (const key of ["file", "original", "column", "unit", "expected", "source", "falsifier"]) {
        const visible =
          key === "file"
            ? total || quote
            : key === "original"
              ? quote
              : ["source", "falsifier"].includes(key)
                ? !personal
                : total;
        const input = fields.namedItem(key);
        input.closest("label").hidden = !visible;
        input.disabled = !visible;
      }
    };
    fields.kind.addEventListener("change", configure);
    configure();
  }
  function library() {
    panel(
      "What Sifris learned",
      msg(
        "Review the evidence before reuse. Forget removes the saved lesson and its recall links. Original conversations, sources and any previously generated answers remain in their chats.",
      ) +
        action("all", "All questions") +
        (lessons()
          .map(({ lesson: a, log }) =>
            box(
              line(a.kind, a.claim) +
                line(a.verdict, a.reason) +
                line("Original question", log.question) +
                line("Scope", a.scope + " · " + (a.reuse ? "local reuse enabled" : "this answer only")) +
                line("Source", a.source + " · " + stamp(a.at)) +
                line("Revisit if", a.falsifier) +
                (a.cause ? line("Correction", a.cause) : "") +
                a.revisions.map((r) => line(stamp(r.at), r.claim + " · " + r.reason)).join("") +
                row(action("edit:" + a.id, "Correct") + action("forget:" + a.id, "Forget")),
            ),
          )
          .join("") || note("No saved lessons.")),
    );
  }
  function propagate(a, forget = false) {
    for (const room of rooms)
      for (const l of room.logs) {
        const affected =
          l.refs.some((r) => r.lesson === a.id || (a.digest && r.digest === a.digest)) ||
          l.plan?.evidence.some((e) => a.digest && e.digest === a.digest);
        if (!affected || privateReply(l)) continue;
        if (forget) {
          const ids = new Map(),
            refs = [];
          l.refs.forEach((r, j) => {
            if (r.lesson !== a.id) {
              ids.set(j, refs.length);
              refs.push(r);
            }
          });
          l.refs = refs;
          l.parts = l.parts.filter((x) => x.lesson !== a.id && (x.index == null || ids.has(x.index)));
          for (const part of l.parts) if (part.index != null) part.index = ids.get(part.index);
        } else {
          l.parts = l.parts.filter((part) => part.lesson !== a.id);
          l.parts.push({ kind: "Evidence revision", text: a.verdict + " · " + a.reason, lesson: a.id });
          for (const r of l.refs)
            if (r.lesson === a.id) {
              r.quote = a.reason;
              r.kind = a.verdict;
            }
          if (l.plan) {
            const plan = l.plan;
            invalidate(plan, "A linked finding changed. Recheck assumptions and trial results.");
            if (plan.state === "Resolved") {
              plan.state = "Active";
              plan.next = Date.now();
              history(plan, "Reopened because the evidence changed.");
            }
          }
        }
      }
  }
  function learnFrom(d) {
    const { p, log } = active(),
      personal = ["Preference", "Goal"].includes(d.kind);
    if (personal) {
      d.source = "This conversation";
      d.falsifier = "When you change this " + d.kind.toLowerCase();
    }
    assert(normalized(d.scope).length, "Choose a phrase with letters or numbers for this lesson.");
    const prev = p.learning?.find((a) => a.id === d.edit);
    if (prev) assert(d.cause, "Record why the correction is needed.");
    const a = {
      ...d,
      at: Date.now(),
      id: prev?.id || random(12),
      reuse: !!d.reuse,
      verdict: personal ? "Personal" : "Unresolved",
      reason: personal ? "Reported by you" : "Independent evidence needed",
      revisions: prev
        ? [...prev.revisions, { claim: prev.claim, reason: prev.reason, at: prev.at, source: prev.source }]
        : [],
    };
    if (d.kind === "File total") {
      const f = keep(d.file);
      assert(
        f && d.column && number(d.expected) && d.unit,
        "Select the record, quantity, claimed total and unit.",
      );
      const result = recalc(f, d.column);
      a.digest = f.digest;
      a.claim = d.column + " file total = " + d.expected + " " + d.unit;
      a.source = f.name + " · " + f.digest + " · " + d.source;
      a.verdict = validate(result?.total, d.expected, d.unit, result);
      a.reason =
        result && a.verdict !== "Unresolved"
          ? f.name + " · lines " + result.lines.join(", ") + " · " + result.quote
          : "Check row labels, coverage and units. No comparable calculation.";
      if (result && a.verdict === "Refuted")
        a.reason += " Recomputed from source rows. This does not establish actual intake or a cause.";
    }
    if (d.kind === "Quoted source") {
      const cited = keep(d.file);
      const original = keep(d.original);
      assert(cited && d.claim.length >= 8, "Select the cited file and provide the exact quotation.");
      const match = (f) => f?.text.split(/\r\n?|\n/).findIndex((x) => x.includes(d.claim)) + 1;
      const citedLine = match(cited),
        actual = original || cited,
        line = match(actual);
      a.digest = cited.digest;
      a.originalDigest = actual.digest;
      a.claim = "Quotation in " + actual.name + " · " + d.claim;
      a.verdict = line ? "Supported" : "Unresolved";
      a.reason = line
        ? actual.name + " · line " + line + " · " + d.claim + ". Only the wording is verified."
        : "No exact quotation in the supplied original. Check the edition and extraction.";
      if (original && line && original.digest !== cited.digest) {
        a.reason += citedLine
          ? " Also in " + cited.name + " at line " + citedLine + ". One underlying quotation."
          : " Earlier attribution to " + cited.name + " is unconfirmed.";
      }
    }
    if (prev) propagate(prev, true);
    p.learning = [...(p.learning || []).filter((x) => x !== prev), a];
    if (a.digest || prev) propagate(a);
    if (log.plan && a.verdict === "Unresolved") {
      p.flag = "Unresolved finding · " + a.falsifier;
      p.missing = a.falsifier;
    }
    if (!log.plan) log.notes = p;
    update();
    library();
  }
  function exportPlan() {
    const { p, log } = active();
    const sections = [
      "# " + log.question,
      "## Objective",
      p.goal,
      p.success,
      p.limits,
      p.budget != null && p.budget !== "" ? "Cost ceiling · " + p.budget : "",
      "Status · " + p.state + " · " + (p.state === "Active" ? stamp(p.next) : p.reason),
      "## Original answer",
      ...log.parts.map((x) => x.kind + " · " + x.text),
      "## Evidence",
      ...p.evidence.map((e) => e.name + " · " + (e.digest || "") + " · " + e.quote),
      ...p.sources.map(
        (s) =>
          s.title +
          " · " +
          s.url +
          " · " +
          (s.published || "undated") +
          " · retrieved " +
          s.retrieved +
          "\n" +
          s.text,
      ),
      ...Inquiry.compare(p.sources),
      "## Saved learning",
      ...(p.learning || []).map((a) =>
        [a.kind, a.claim, a.verdict, a.reason, a.scope, a.source, stamp(a.at), a.falsifier].join(" · "),
      ),
      "## Open questions",
      ...gaps(log, p),
      "## Alternatives",
      p.suggestion,
      ...rank(p).map(
        (o) =>
          o.name +
          " · " +
          o.how +
          " · " +
          o.trade +
          " · projected " +
          o.expected +
          " " +
          p.unit +
          " · cost " +
          o.cost +
          " · " +
          (o.test?.verdict || "Unverified"),
      ),
      "## Plan",
      ...p.steps.map(
        (s) =>
          "- [" +
          (s.done ? "x" : " ") +
          "] " +
          s.what +
          " · " +
          s.how +
          " · " +
          s.resources +
          " · " +
          s.who +
          " · " +
          stamp(s.by),
      ),
      "## Reviews",
      ...p.history.map((h) => "- " + stamp(h.at) + " · " + h.entry),
    ];
    const a = document.createElement("a");
    a.href = URL.createObjectURL(
      new Blob([sections.filter(Boolean).join("\n\n")], { type: "text/markdown" }),
    );
    a.download = "Sifris-question-" + p.id + ".md";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  async function suggest() {
    const { p, log, room } = active();
    const question = (
      "Propose two concrete competing solutions, including assumptions, requirements, costs, trade-offs and a separate test for each. Identify missing evidence. Question " +
      log.question +
      " Objective " +
      p.goal +
      " Limits " +
      p.limits +
      " Success " +
      p.success +
      " Missing " +
      p.missing
    ).slice(0, 2900);
    if (hosted && R.mode!=="Evidence") {
      return hosted.ask(question,p.evidence.slice(-8),answer=>{
        if(context?.p!==p || room!==R) return;
        p.suggestion=answer;
        history(p,"Generated alternatives. Check the predictions independently.");
        home();
      });
    }
    const engine = localEngine(question);
    assert(
      engine && R.mode !== "Node",
      "Choose a local AI model to generate tailored options. You can also enter options directly.",
    );
    const l = { question, parts: [], refs: p.evidence.slice(-8) };
    const controller = new AbortController();
    assert(!currentTask, "Finish the current answer first.");
    currentTask = controller;
    panel(
      "Considering alternatives",
      msg("Checking the saved objective and evidence with local AI…") + action("cancel", "Cancel"),
    );
    try {
      await generateLocal(engine, l, controller.signal, [], SiriAnalysis.contextFor(l.refs));
      if (controller.signal.aborted || context?.p !== p || R !== room) return;
      p.suggestion = l.parts[0]?.text;
      history(p, "Generated possible solutions. Verify each prediction before adopting it.");
      update();
      if (modal.open && modal.querySelector('[data-do="follow:cancel"]')) home();
    } finally {
      if (currentTask === controller) currentTask = null;
    }
  }
  async function act(op, id) {
    if (op === "all") return all();
    if (op === "research") return research(false, id);
    if (op === "remember") {
      const log = R.logs[id];
      assert(log && !log.pending && !privateReply(log));
      context = { room: R, log, j: +id, p: log.plan || log.notes || { learning: [] } };
      return learn();
    }
    if (op === "open") return open(+id);
    if (op === "library") return library();
    if (["forget", "edit", "visit"].includes(op)) {
      const x =
        op === "visit" ? list().find((x) => x.p.id === id) : lessons().find((x) => x.lesson.id === id);
      assert(x, "That item is no longer available.");
      if (op === "forget") {
        propagate(x.lesson, true);
        x.p.learning = x.p.learning.filter((a) => a !== x.lesson);
        update();
        return library();
      }
      if (R !== x.room) {
        if (S() || currentTask) return confirmLeaving("follow:" + op + ":" + id);
        switchRoom(x.room);
      }
      context = x;
      return op === "edit" ? learn(id) : home();
    }
    const { p } = active();
    switch (op) {
      case "home":
        return home();
      case "replay": {
        const { log } = active(),
          prior = log.disagreement;
        const file = R.files.find((f) => f.digest === prior.digest);
        assert(file, "Reattach the original unmodified record.");
        const rerun = Inquiry.checkedAnswer(prior.original, SiriAnalysis.passages(file, log.question).refs);
        const score = qualify();
        const reproduced =
          rerun && rerun.total === prior.total && rerun.lines.join() === prior.lines.join();
        if (!reproduced || !score.pass)
          invalidate(p, "The check changed or a regression was found. Inspect the original rows.");
        (p.replays ??= []).push({ at: Date.now(), rerun, score });
        return savePlan(
          (reproduced ? "Reproduced · " + rerun.answer : "Could not reproduce the earlier calculation") +
            " · " +
            score.fixed +
            " fresh errors corrected · " +
            score.lost +
            " regressions · " +
            score.missed +
            " still wrong.",
        );
      }
      case "setup":
        return setup();
      case "attach":
        return act("add");
      case "search":
        return research(true);
      case "learn":
        return learn();
      case "state":
        return state();
      case "review":
        return review();
      case "export":
        return exportPlan();
      case "step":
        return step();
      case "test":
        return trial(+id);
      case "suggest":
        return suggest();
      case "cancel":
        currentTask?.abort();
        return home();
      case "done":
        p.steps[id].done = Date.now();
        return savePlan("Completed " + p.steps[id].what);
      case "choose": {
        const o = rank(p).find((x) => x.index === +id);
        assert(o?.fits && o.test?.verdict !== "Refuted", "Check the option against the requirements.");
        if (p.selected != null && p.selected !== +id) {
          p.archived.push(...p.steps);
          p.steps = [];
        }
        p.selected = +id;
        history(
          p,
          "Selected " +
            o.name +
            " for a trial. Prediction " +
            o.expected +
            " " +
            p.unit +
            " · " +
            (o.test?.verdict || "Unverified"),
        );
        update();
        return step();
      }
      case "option":
        assert(
          number(p.start) && number(p.target) && p.unit,
          "Set your baseline, target and unit under Revise or reschedule first.",
        );
        return formPage(
          "Add an alternative",
          "option",
          line("Constraints", p.limits) +
            text("Option", "name") +
            text("How could this work?", "how") +
            text("Resources, assumptions and trade-offs", "trade") +
            num("Expected result in " + esc(p.unit), "expected") +
            num("Cost", "cost") +
            files("Evidence for this option", "file") +
            check("Meets the required constraints", "meets"),
          "Compare options",
        );
      case "add":
        return formPage(
          "Link evidence",
          "add",
          files("Existing record", "file") +
            field("Or attach one file", "attachment", "", "file") +
            text("What changed or needs investigation?", "change") +
            text("Original source or URL, if known", "origin", "", false) +
            field("Publication date if known", "published", "", "date"),
          "Link to question",
        );
    }
  }

  async function submit(f) {
    const d = Object.fromEntries(new FormData(f));
    assert(f.isConnected, "Reopen the question.");
    for (const [k, v] of Object.entries(d))
      if (typeof v === "string") {
        d[k] = v.trim();
        if (f.elements.namedItem(k)?.required) assert(d[k], "Fill the required fields.");
      }
    const room = R,
      at = Date.now();
    if (f.id === "follow-search") {
      assert(canResearch(), "Authorize the query with an unlocked verified node and both permissions.");
      const kind = ["wiby", "web", "url", "papers", "food", "crossref", "wiki", "brave"][
        f.elements.kind.selectedIndex
      ];
      const reply = hosted ? await hosted.search(kind,d.query) : await call("investigate", { kind, query: d.query });
      if (room !== R || !f.isConnected) return;
      const rows = reply.results.map((r) => ({ ...r, retrieved: reply.retrieved, kind, query: d.query }));
      compareSources(rows);
      results.set($("follow-sources"), rows);
      return;
    }
    if (f.id === "follow-sources") {
      const rows = results.get(f).filter((s, j) => d["result" + j]);
      assert(rows.length, "Choose at least one source.");
      const report = rows
        .map((s, n) =>
          [
            "Source " + (n + 1),
            s.title,
            s.url,
            ...(s.kind === "wiby" ? ["Search by [wiby.me](https://wiby.me/)"] : []),
            s.original,
            "Published · " + (s.published || "unknown"),
            "Retrieved · " + s.retrieved,
            s.text,
          ].join("\n"),
        )
        .concat(Inquiry.compare(rows))
        .join("\n\n");
      const blob = new File([report], "Research-" + Date.now() + ".md");
      await attach([blob]);
      if (R !== room || !f.isConnected) return;
      if (!context) return dismiss();
      const { p } = active();
      p.sources.push(...rows);
      const newDigest = await signer.digest(await blob.arrayBuffer());
      if (room !== R || !f.isConnected || context?.p !== p) return;
      const source = keep(newDigest);
      if (source) p.evidence.push(record(source));
      invalidate(p, "New external sources. Recheck the basis for the recommendation.");
      return savePlan("Research · " + rows[0].query);
    }
    const { log, p: prior } = active();
    if (f.id === "follow-setup") {
      const horizon = d.horizon ? Date.parse(d.horizon) : null,
        next = Date.parse(d.next);
      assert((!d.horizon || horizon) && next && +d.budget >= 0, "Check the dates and cost limit.");
      assert(
        (!d.start && !d.target) || (number(d.start) && number(d.target) && d.unit && d.metric),
        "Supply both values, the metric and its unit.",
      );
      if (d.notify)
        assert(
          window.Notification && (await Notification.requestPermission()) === "granted",
          "Browser notifications unavailable. Use the in-app reminder.",
        );
      if (R !== room || !f.isConnected) return;
      const p = prior || {
        id: random(12),
        state: "Active",
        steps: [],
        archived: [],
        evidence: log.refs.map((r) => ({ ...r })),
        history: [],
        sources: [],
        options: [],
        reviews: [],
        checked: at,
        seen: R.files.map((f) => f.digest),
      };
      if (prior) {
        history(
          p,
          "Previous objective · " +
            p.goal +
            " · " +
            p.start +
            " → " +
            p.target +
            " " +
            p.unit +
            " · " +
            p.limits +
            " · next review " +
            stamp(p.next),
        );
        if (
          ["goal", "limits", "unit", "metric", "success", "target", "start", "budget"].some(
            (k) => p[k] !== d[k],
          )
        ) {
          invalidate(p, "Requirements changed. Reassess all predictions.");
          p.archived.push(...p.steps, ...p.options);
          p.steps = [];
          p.options = [];
          p.selected = null;
        }
      }
      Object.assign(p, d, {
        horizon,
        next,
        watch: !!d.watch,
        notify: !!d.notify,
        binding: d.binding || "",
      });
      if (log.notes) {
        p.learning = log.notes.learning;
        delete log.notes;
      }
      log.plan = context.p = p;
      return savePlan((prior ? "Revised" : "Opened") + " · " + p.goal + " · next review " + stamp(next));
    }
    const p = prior;
    assert(p, "Open a saved question first.");
    if (f.id === "follow-success") {
      assert(p.state === "Active" && !p.success);
      p.success = d.success;
      if (p.options.length) invalidate(p, "Recheck predictions against the new success criteria.");
      return savePlan("Defined success · " + p.success);
    }
    if (f.id === "follow-state") {
      p.state = d.state;
      p.reason = d.reason;
      p.next = Date.parse(d.next);
      return savePlan(d.state + " · " + d.reason);
    }
    if (f.id === "follow-learn") return learnFrom(d);
    assert(p.state === "Active", "Resume this question before making changes.");
    switch (f.id) {
      case "follow-add": {
        let digest = d.file;
        if (d.attachment.size) {
          await attach([d.attachment]);
          digest = await signer.digest(await d.attachment.arrayBuffer());
        }
        if (R !== room || !f.isConnected) return;
        const source = keep(digest);
        assert(source, "Choose a record or attachment.");
        p.evidence.push(record(source));
        if (d.origin)
          p.sources.push({
            title: source.name,
            url: d.origin,
            original: d.origin,
            published: d.published,
            text: source.text.slice(0, 12000),
            retrieved: stamp(at),
          });
        invalidate(p, "New evidence · " + source.name + " · " + d.change);
        return savePlan();
      }
      case "follow-option": {
        assert(+d.cost >= 0, "Enter a non-negative cost.");
        const basis = keep(d.file);
        p.options.push({
          ...d,
          cost: +d.cost,
          expected: +d.expected,
          meets: !!d.meets,
          basis: basis ? record(basis) : null,
          at,
        });
        return savePlan("Added " + d.name + " · " + d.how);
      }
      case "follow-test": {
        const o = p.options[d.idx],
          file = keep(d.file);
        assert(
          file && file.digest !== o.basis?.digest && d.independent,
          "Use a separate test under comparable conditions.",
        );
        assert(
          !o.basis || normalized(o.basis.quote) !== normalized(file.text.slice(0, 360)),
          "A copy of the original cannot independently validate it.",
        );
        const source = recalc(file, d.column);
        const verdict = validate(source?.total, o.expected, p.unit, source);
        o.test = {
          at,
          verdict,
          digest: file.digest,
          reason:
            d.method +
            " · " +
            file.name +
            " · " +
            (source?.quote || "No comparable subtotal. Check rows and units."),
        };
        return savePlan(o.name + " · " + verdict + " · " + o.test.reason);
      }
      case "follow-step":
        p.steps.push({ ...d, by: Date.parse(d.by), option: p.selected });
        return savePlan("Assigned " + d.what + " to " + d.who + " · " + stamp(Date.parse(d.by)));
      case "follow-review": {
        const file = keep(d.file),
          source = recalc(file, d.column),
          observed = Date.parse(d.observed);
        assert(observed <= at + 60000, "Only record observations already made.");
        const sensor = R.sensors.find(
          (s) => s.id === p.binding && !s.closed && s.retain !== "Erase on stop",
        );
        const sample = sensor?.samples.at(-1);
        const fresh =
          sample &&
          sample.at > p.checked &&
          sample.unit !== null &&
          sensor.unit === p.unit &&
          number(d.value) &&
          +sample.value === +d.value &&
          Math.abs(sample.at - observed) < 60000;
        const measured = number(p.target);
        if (source && measured)
          assert(
            source.unit === p.unit && number(d.value) && +d.value === source.total,
            "Result or units disagree with the recalculated record.",
          );
        const verified = !!(d.verified && (file || fresh) && (!measured || number(d.value)));
        if (p.purpose === "Improve an outcome" && d.decision === "Resolve")
          assert(measured, "Set a measurable target before resolving an improvement.");
        const checked = !!(
          verified &&
          (fresh || (file && source && source.unit === p.unit && source.total === +d.value))
        );
        const verification = checked
          ? "Recomputed or captured"
          : verified
            ? "Checked by user"
            : "Unverified";
        const summary = measured ? progress(p, d.value) : d.result;
        const met = verified && (!measured || summary.endsWith("target reached"));
        const resolve = d.decision === "Resolve";
        assert(!resolve || met, "Confirm supporting evidence and meet the target before resolving.");
        const next = Date.parse(d.next);
        assert(resolve || (next && d.missing), "Choose a next check for ongoing work.");
        const o = p.options[p.selected];
        const prediction =
          o &&
          checked &&
          p.horizon != null &&
          observed >= p.horizon &&
          observed >= Math.floor(o.at / 60000) * 60000
            ? "Expected " +
              o.expected +
              " · observed " +
              d.value +
              " · error " +
              Inquiry.round(+d.value - o.expected) +
              " " +
              p.unit +
              ". Investigate coverage and competing explanations before attributing a cause."
            : "";
        p.reviews.push({
          ...d,
          observed,
          at,
          source,
          verified,
          verification,
          summary,
          prediction,
          basis: file ? record(file) : fresh ? { binding: sensor.id, at: sample.at } : null,
        });
        if (file) p.evidence.push(record(file, source?.quote));
        if (prediction && o.expected !== +d.value) {
          p.investigations ??= [];
          p.investigations.push({ at, option: o.name, prediction, obstacles: d.obstacles, source });
          history(
            p,
            "Prediction missed. Check comparison periods and trial conditions. " +
              (d.obstacles || "No explanation supplied."),
          );
        }
        p.missing = d.missing;
        p.checked = at;
        p.seen = R.files.map((f) => f.digest);
        p.flag = verified ? "" : "Evidence missing · review still pending";
        p.next = next;
        if (resolve) {
          p.state = "Resolved";
          p.reason = d.result;
        }
        if (d.decision === "Investigate alternatives") {
          p.selected = null;
          p.archived.push(...p.steps);
          p.steps = [];
        }
        savePlan(
          [
            d.decision,
            summary,
            verified ? verification + " · " + (file?.name || sensor.name) : "Unverified",
            d.result,
            d.obstacles,
            prediction,
            resolve ? "Closed" : "Next · " + d.missing + " · " + stamp(next),
          ]
            .filter(Boolean)
            .join(" · "),
        );
        if (d.decision === "Revise") setup();
        return;
      }
    }
  }
  return { act, submit, upcoming, refresh, audit, recall, clear };
})();
