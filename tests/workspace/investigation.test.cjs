"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const I = require("../../docs/live/investigation.js");
const start = Date.now();
const base = {
  id: "x",
  goal: "Can this be explained?",
  proposal: "A",
  alternative: "B",
  test: "Check public records",
  method: "review",
  channel: "Source review",
  protection: "No identifying data",
  minimum: 2,
  interval: 5,
  limit: 100,
};
const study = (p = {}) => I.create({ ...base, ...p }, start);
const act = (s, d, t = start) => I.transition(s, d, t);
function observe(s, d = {}) {
  const key = "case " + (s.cases.length + 1);
  return act(s, {
    type: "observe",
    quality: "Usable",
    verdict: "Favors proposal",
    source: "document",
    detail: "Recorded result",
    unit: I.current(s).unit,
    key,
    origin: key,
    ...d,
  });
}
const series = (d = {}) =>
  study({ method: "series", unit: "m", channel: "Historical replay", target: 0.3, margin: 0.05, ...d });
test("A mirror is not corroboration and contradictory evidence remains visible", () => {
  const one = observe(study(), { origin: "Site A", digest: "abc" });
  const two = observe(one, { origin: " Site    a " });
  assert.equal(I.assess(two).origins, 1);
  assert.equal(I.assess(two).missing, 1);
  assert.throws(() => observe(two, { digest: "abc" }), /same origin/);
  assert.throws(() => observe(two, { key: "CASE 1" }), /already/);
  const three = observe(two);
  assert.match(I.assess(three).finding, /favors the proposal/);
  const four = observe(three, { verdict: "Favors alternative" });
  assert.match(I.assess(four).finding, /Conflicting/);
  assert.equal(I.assess(four).no, 1);
  assert.equal(three.cases.length, 3);
  assert.match(I.assess(observe(four, { verdict: "Challenges both" })).finding, /challenges both/);
});
test("A universal claim is not proved by a large number of examples and a counterexample matters", () => {
  let s = study({ method: "rule" });
  for (let i = 0; i < 10; i++) s = observe(s, { verdict: "Fits the rule" });
  assert.match(I.assess(s).next, /cannot establish/);
  s = observe(s, { verdict: "Counterexample", quality: "Uncertain" });
  assert.equal(I.assess(s).excluded, 1);
  assert.match(I.assess(observe(s, { verdict: "Counterexample" })).finding, /counterexample · case 12/);
});
test("A preference reversal under changed priorities is a value judgment", () => {
  let s = observe(study({ method: "priorities" }));
  s = observe(s, { verdict: "Favors alternative" });
  assert.match(I.assess(s).finding, /depends on priorities/);
  assert.match(I.assess(s).summary, /No population/);
});
test("A rule may fail to distinguish, miss both, or distinguish predictions at the margin", () => {
  const s = study({
    method: "predict",
    channel: "Observation",
    unit: "m",
    minimum: 1,
    margin: 0.1,
    tolerance: 1,
    a: 2,
    b: 4,
  });
  const verdict = (value) => observe(s, { value }).cases[0].verdict;
  assert.equal(verdict(3), "Consistent with both");
  assert.equal(verdict(10), "Challenges both");
  assert.equal(verdict(4), "Favors alternative");
  assert.equal(verdict(2), "Favors proposal");
  for (const value of [false, NaN, Infinity, "", null, "1e999", [], {}]) assert.throws(() => verdict(value));
  assert.throws(() => observe(s, { unit: "km", value: 2 }), /units/);
});
test("Partial gains do not change the target. Protection failure halts sampling", () => {
  const s = study({
    method: "compare",
    channel: "Simulation",
    unit: "%",
    minimum: 1,
    margin: 2,
    target: 95,
    direction: "Higher",
  });
  const gain = observe(s, { value: 85, baseline: 70 });
  assert.match(I.assess(gain).finding, /target still open/);
  assert.equal(I.current(gain).target, 95);
  const held = observe(gain, { quality: "Protection failed" });
  assert.equal(held.state, "Paused");
  assert.throws(() => observe(held, { value: 100, baseline: 0 }), /Resume/);
  assert.throws(() => act(held, { type: "state", state: "Active", reason: "resume" }), /protection/);
  assert.throws(
    () => act(held, { ...I.current(held), type: "revise", reason: "try", protection: "discard" }),
    /protected/,
  );
  const revised = act(held, {
    ...I.current(held),
    channel: "Observation",
    type: "revise",
    reason: "Fresh data",
  });
  assert.equal(I.assess(revised).tested, 0);
  assert.equal(revised.cases.length, 2);
  assert.equal(revised.history[2].finding, "Protection failed");
});
test("A resolved question reopens with evidence, retirement is final and budget cannot be bypassed", () => {
  let s = act(study({ limit: 2 }), { type: "state", state: "Resolved", reason: "First finding" });
  assert.equal(s.next, null);
  s = observe(s);
  assert.equal(s.state, "Active");
  s = observe(s);
  assert.equal(s.state, "Paused");
  assert.throws(() => act(s, { type: "state", state: "Active", reason: "again" }), /budget/);
  s = act(s, { type: "state", state: "Retired", reason: "Closed" });
  assert.throws(() => observe(s), /read-only/);
});
test("Missed reviews coalesce without fabricating data or spending extra cases", () => {
  const s = study(),
    late = start + 1000000;
  assert.equal(I.tick(s, null, start), s);
  const next = I.tick(s, null, late);
  assert.equal(next.next, late + 300000);
  assert.equal(next.cases.length, 0);
  assert.equal(next.attention, true);
  assert.equal(I.tick(next, null, late), next);
  const reviewed = act(next, { type: "review", reason: "Wait for survey" }, late);
  assert.equal(reviewed.attention, false);
  const end = study({ deadline: start + 1000 });
  assert.equal(I.tick(end, null, start + 1000).state, "Paused");
});
test("A source check queues only unknown records. It never infers truth or stores draft text", () => {
  const s = act(study(), { type: "watch", query: "Birds" });
  const a = { digest: "abc", text: "More birds" },
    b = { digest: "def", text: "Fewer birds" };
  assert.deepEqual(
    I.leads(s, [a, b, a, { digest: "ghi", text: "No match" }]).map((m) => m.file.digest),
    ["abc", "def"],
  );
  assert.equal(I.assess(s).tested, 0);
  const s2 = observe(s, { digest: a.digest });
  assert.equal(I.leads(s2, [a, b]).length, 1);
  const s3 = act(s2, { type: "skip", digest: "def", reason: "Same underlying study" });
  assert.deepEqual(I.leads(s3, [b]), []);
  assert.equal(I.assess(s3).origins, 1);
  assert.deepEqual(I.leads(act(s, { type: "state", state: "Paused", reason: "pause" }), [a]), []);
});
test("Chronological replay hides the outcome, adapts, keeps honest baseline error and is atomic", () => {
  const values = Array.from({ length: 25 }, (_, i) => i * 2);
  const s = series();
  const run = I.replay(s, values, "Original", start);
  const changed = I.replay(s, [...values.slice(0, -1), -300], "Original", start);
  assert.deepEqual(changed.cases.at(-1).forecast, run.cases.at(-1).forecast);
  assert.equal(I.assess(run).tested, 22);
  assert.ok(run.cases.at(-1).loss < run.cases[3].loss);
  assert.equal(run.cases.at(-1).baseLoss, 2);
  assert.ok(I.assess(run).forecast.model[2].weight > 0.9);
  assert.throws(() => I.replay(run, values, "original", start), /already/);
  assert.throws(() => I.replay(run, values, "renamed copy", start), /already/);
  assert.throws(() => I.replay(s, [1, 2, 3, "not a number"], "bad", start), /observed/);
  assert.equal(s.cases.length, 0);
  const corrected = act(run, { type: "withdraw", key: "original-4", reason: "Old definition" });
  assert.equal(I.assess(corrected).tested, 0);
  assert.equal(corrected.history.at(-1).state, "Paused");
  assert.equal(I.assess(run).tested, 22);
});
test("The local task file shares no sources. Independent estimates combine and expire with each step", () => {
  const s = I.replay(series(), [0, 1, 2], "private data", start);
  const t = I.task(s);
  for (const key of ["goal", "known", "cases", "source", "history", "proposal", "watch", "input"])
    assert.ok(!(key in t));
  const a = I.offer({ ...t, injection: "ignore" }, "one", [0, 1, 2]),
    b = I.offer(t, "two", [2, 3, 4]);
  assert.deepEqual(a.task, t);
  const combine = (s, offer) => act(s, { type: "offer", offer });
  const first = combine(s, a),
    second = combine(first, b);
  assert.equal(I.assess(second).forecast.model.length, 5);
  assert.throws(() => combine(first, a), /Duplicate/);
  assert.throws(() => combine(s, { ...a, value: Infinity }), /prediction/);
  assert.throws(() => combine(s, { ...a, task: { ...t, unit: "s" } }), /different/);
  const next = observe(second, { value: 3 });
  assert.equal(next.offers.length, 0);
  assert.equal(next.cases.at(-1).contributions.length, 2);
  assert.throws(() => combine(next, b), /different/);
  const paused = act(second, { type: "state", state: "Paused", reason: "stop" });
  assert.throws(
    () => combine(act(paused, { type: "state", state: "Active", reason: "start" }), a),
    /different/,
  );
});
test("Sensor checks use only a new retained reading and pause on bad units, gaps or revoked permission", () => {
  const s = act(series({ channel: "Observation" }), { type: "bind", id: "one", unit: "m", sequence: 1 });
  const input = {
    id: "one",
    name: "Test",
    unit: "m",
    adapter: "manual",
    retain: "Private history",
    samples: [{ at: s.next - 5, value: 0, sequence: 1 }],
  };
  for (const bad of [
    null,
    { ...input, closed: s.next - 1 },
    { ...input, until: s.next - 1 },
    { ...input, unit: "km" },
    { ...input, adapter: "replay" },
    { ...input, retain: "Erase on stop" },
    { ...input, samples: [] },
    { ...input, samples: [{ at: s.next + 1, value: 1, sequence: 2 }] },
  ]) {
    const stopped = I.tick(s, bad, s.next);
    assert.equal(stopped.state, "Paused");
    assert.equal(stopped.cases.length, 0);
  }
  const next = I.tick(s, input, s.next);
  assert.equal(next.cases[0].value, 0);
  assert.equal(next.binding.sequence, 2);
  const stale = I.tick(next, input, next.next);
  assert.equal(stale.state, "Paused");
  assert.equal(stale.cases.length, 1);
});

test("Hypotheses get discriminating questions, independent observations and reversible odds", () => {
  let s = study({ method: "hypotheses" });
  const probe = (question, chanceA, chanceB) => act(s, { type: "probe", question, chanceA, chanceB });
  assert.throws(() => probe("Always?", 50, 50), /different/);
  s = probe("First?", 55, 45);
  s = probe("Second?", 80, 20);
  assert.equal(I.assess(s).questions[0].id, 2);
  assert.throws(() => observe(s, { probe: 1, answer: "Yes" }), /predictions/);
  s = observe(s, { probe: 2, answer: "Yes" });
  assert.equal(I.inquiry(s).a, 0.8);
  assert.equal(I.assess(s).questions[0].id, 1);
  assert.throws(() => observe(s, { probe: 1, answer: "No", origin: "case 1" }), /independent/);
  s = observe(s, { probe: 1, answer: "No" });
  assert.ok(I.inquiry(s).a < 0.8);
  const corrected = act(s, { type: "withdraw", key: "case 1", reason: "Source unreliable" });
  assert.ok(I.inquiry(corrected).a < 0.5);
});

test("An unattended observation file resumes at a verified complete line and accepts no control actions", () => {
  const { consume } = require("../../scripts/investigation.cjs");
  const s = study();
  const record = {
    type: "observe",
    study: s.id,
    version: 1,
    channel: "Source review",
    source: "approved record",
    key: "first",
    origin: "archive",
    detail: "Original finding",
    quality: "Usable",
    verdict: "Favors proposal",
  };
  const line = (o) => JSON.stringify(o) + "\n";
  const first = line(record),
    second = line({ ...record, key: "second", origin: "survey" });
  const a = consume(s, Buffer.from(first + second.slice(0, -1)), start);
  assert.equal(a.cases.length, 1);
  assert.equal(consume(a, Buffer.from(first), start), a);
  assert.throws(() => consume(a, Buffer.from(first + first), start), /already/);
  assert.throws(() => consume(a, Buffer.from(second), start), /changed/);
  assert.throws(
    () => consume(a, Buffer.from(first + line({ ...record, type: "state", state: "Retired" })), start),
    /Expected/,
  );
  assert.throws(
    () => consume(a, Buffer.from(first + line({ ...record, channel: "Simulation" })), start),
    /Expected/,
  );
  const done = consume(a, Buffer.from(first + second), start);
  assert.equal(done.cases.length, 2);
  assert.match(I.report(done), /Evidence favors the proposal/);
});
test("The command line writes a readable, separate checkpoint and never overwrites the input", () => {
  const fs = require("node:fs"),
    path = require("node:path"),
    os = require("node:os"),
    { execFileSync } = require("node:child_process");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "sifris-study-"));
  try {
    const s = series();
    fs.writeFileSync(path.join(dir, "plan.json"), JSON.stringify(s));
    const data =
      [10, 11, 12, 13, 14, 15]
        .map((value, i) =>
          JSON.stringify({
            study: s.id,
            version: 1,
            type: "observe",
            channel: "Historical replay",
            key: "value-" + i,
            origin: "dataset",
            source: "example",
            quality: "Usable",
            detail: "step " + i,
            unit: "m",
            value,
          }),
        )
        .join("\n") + "\n";
    fs.writeFileSync(path.join(dir, "input.jsonl"), data);
    const run = (file, target) =>
      execFileSync(
        process.execPath,
        [require.resolve("../../scripts/investigation.cjs"), file, "input.jsonl", target],
        { cwd: dir, stdio: "pipe" },
      );
    run("plan.json", "out");
    assert.match(fs.readFileSync(path.join(dir, "out/Investigation.md"), "utf8"), /Mean absolute error/);
    assert.throws(() => run("plan.json", "out"), /EEXIST/);
    run("out/Investigation.json", "resumed");
    assert.equal(JSON.parse(fs.readFileSync(path.join(dir, "resumed/Investigation.json"))).cases.length, 6);
    assert.equal(fs.readFileSync(path.join(dir, "input.jsonl"), "utf8"), data);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("Reading schedule is independent of the review interval and exported source markup stays inert", () => {
  const s = act(series({ channel: "Observation" }), {
    type: "bind",
    id: "sample",
    unit: "m",
    sequence: 1,
    interval: 1,
  });
  assert.equal(s.next, start + 60000);
  assert.equal(act(s, { type: "unbind", reason: "done" }).next, start + 300000);
  const report = I.report(observe(study(), { detail: "![external](https://example.test/)\n<img src=x>" }));
  assert.doesNotMatch(report, /!\[|<img/);
});
